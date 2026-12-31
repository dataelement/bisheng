# Define a custom middleware class
import re
from collections.abc import Iterable
from time import time

from fastapi import Request
from fastapi.responses import JSONResponse
from loguru import logger
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import HTTPConnection

from bisheng.core.context.tenant import DEFAULT_TENANT_ID, set_current_tenant_id
from bisheng.core.logger import client_ip_var, trace_id_generator, trace_id_var
from bisheng.utils import get_request_ip

# Paths exempt from tenant context checks (login, env, health, docs, static)
TENANT_CHECK_EXEMPT_PATHS = (
    "/api/v1/auth/",
    "/api/v1/user/login",
    "/api/v1/user/regist",
    "/api/v1/user/sso",
    "/api/v1/user/ldap",
    "/api/v1/user/public_key",
    # A stale login token must not block the captcha request with 19103.
    "/api/v1/user/get_captcha",
    # Kicked-off sessions still need logout to unset the HttpOnly cookie;
    # otherwise the login page's /user/info keeps 10604-looping the dialog.
    "/api/v1/user/logout",
    "/api/v1/user/switch-tenant",
    "/api/v1/user/tenants",
    "/api/v1/env",
    "/api/v1/storage/browser-bucket",
    "/api/v1/open-api/skill-packs/",
    # v2.5.1 F014: HMAC-authenticated Gateway callbacks. No JWT → no
    # tenant context from cookies; the service layer installs
    # ROOT_TENANT_ID + bypass_tenant_filter explicitly.
    "/api/v1/internal/sso/login-sync",
    "/api/v1/internal/sso/gateway-wecom-org-sync",
    "/api/v1/departments/sync",
    # v2.5.1 F015: HMAC-signed relink + resolve-conflict endpoints.
    "/api/v1/internal/departments/relink",
    "/api/v1/internal/departments/relink/resolve-conflict",
    # v3.0.0 F054: app-proxy's HMAC-signed entry authorization. No JWT rides on
    # this request — the visitor's session token is *data in the body* to be
    # judged — so there is no tenant context and the handler runs under bypass.
    # The match is a prefix, so F055's ``…/authorize-preview`` (the entry verdict
    # for an approval-time preview instance) is covered by this same entry — it
    # is the same kind of request for the same reason.
    "/api/v1/internal/app-proxy/authorize",
    "/api/v1/internal/app-runtime/v2/",
    # Workload Ed25519 authorization establishes its own verified tenant scope.
    "/internal/app-runtime/v2/material-access/",
    # The nginx error_page fallback: a static page served when app-proxy is down.
    # Reached by an anonymous browser, so it must not require a session.
    "/api/v1/apps/_unavailable",
    # Share-link reads are anonymous by design (recipients open the URL
    # without logging in). The token itself authorizes access; downstream
    # DAOs must run under bypass since the recipient has no tenant context.
    "/api/v1/share-link",
    # v3.0.0 F053: the CLI installer + version endpoints are anonymous by design
    # (an administrator forwards the link; the developer installs before holding
    # a key). No JWT means no tenant context under multi-tenancy — the fallback
    # in ``_set_tenant_context`` only fires when multi_tenant is *off* — so the
    # first tenant-aware SELECT anywhere in the call tree would raise
    # NoTenantContextError. ⚠️ The flip side: everything reachable under this
    # prefix runs with the tenant filter bypassed, so nothing tenant-scoped may
    # ever be served here. Today it is disk-only (a wheel + its manifest, both
    # properties of the build, not of any tenant); anything per-tenant belongs
    # behind a credential on a different path.
    "/api/v1/dev-toolkit",
    "/.well-known/oauth-authorization-server",
    "/.well-known/openid-configuration",
    "/api/v1/oauth2/openid-metadata",
    "/api/v1/oauth2/jwks",
    "/api/v1/oauth2/authorize",
    "/api/v1/oauth2/token",
    "/api/v1/oauth2/userinfo",
    "/api/v1/oauth2/revoke",
    "/health",
    "/docs",
    "/openapi.json",
    "/redoc",
)

# v2.5.1 F012: Redis TTL for cached is_global_super FGA check.
_IS_SUPER_CACHE_TTL_SECONDS = 300

# These exact method/path pairs own their credential checks. This is not a tenant bypass list.
DSH_CREDENTIAL_ROUTES = frozenset(
    {
        ("POST", "/api/v1/dsh/authorizations"),
        ("POST", "/api/v1/dsh/token"),
        ("POST", "/api/v1/dsh/logout"),
        ("POST", "/api/v1/dsh/mobile/session/refresh"),
        ("DELETE", "/api/v1/dsh/mobile/session"),
        ("POST", "/api/dsh/authorizations"),
        ("POST", "/api/dsh/token"),
        ("POST", "/api/dsh/logout"),
        ("GET", "/api/v1/dsh/profile"),
        ("GET", "/api/v1/dsh/config"),
        ("GET", "/api/v1/dsh/browser-config"),
        ("GET", "/api/v1/dsh/update-settings"),
        ("GET", "/api/v1/dsh/models"),
        ("GET", "/api/v1/dsh/usage"),
        ("GET", "/api/v1/dsh/market/capabilities"),
        ("GET", "/api/v1/dsh/market/catalog"),
        ("GET", "/api/v1/dsh/market/workbenches"),
        ("POST", "/api/v1/dsh/market/sync"),
        ("POST", "/api/v1/dsh/market/workbenches/access"),
        ("POST", "/api/v1/dsh/chat/completions"),
        ("POST", "/api/v1/dsh/responses"),
        ("POST", "/api/v1/dsh/telemetry/events"),
        ("POST", "/api/v1/dsh/web-session"),
        ("GET", "/api/v1/dsh/me/default-model"),
        ("PUT", "/api/v1/dsh/me/default-model"),
        ("POST", "/api/v1/internal/dsh/content-safety-events"),
    }
)


DSH_DEFAULT_MODEL_PATH = "/api/v1/dsh/me/default-model"


def owns_dsh_credential(method: str, path: str) -> bool:
    return (
        (method, path) in DSH_CREDENTIAL_ROUTES
        or (method == "POST" and re.fullmatch(r"/api/v1/dsh/tools/[A-Za-z0-9_-]{1,125}/invoke", path) is not None)
        or (
            method == "GET"
            and (
                re.fullmatch(
                    r"/api/v1/dsh/updates/feed/[^/]+/[^/]+/(?:latest/[^/]+|versions\.json|archive/[^/]+/[^/]+)", path
                )
                or re.fullmatch(r"/api/v1/dsh/market/plugins/[a-f0-9]{32}/versions/[a-f0-9]{32}/artifact", path)
                or re.fullmatch(r"/api/v1/dsh/market/workbenches/[a-f0-9]{32}", path)
                or re.fullmatch(r"/api/v1/dsh/market/workbenches/[a-f0-9]{32}/versions/[a-f0-9]{32}/artifact", path)
                or re.fullmatch(
                    r"/api/v1/dsh/market/workbenches/[a-f0-9]{32}/versions/[a-f0-9]{32}/screenshots/[a-f0-9]{64}", path
                )
            )
            is not None
        )
    )


def _uses_browser_identity(path: str) -> bool:
    """v2 credentials and v3 default operators resolve identity at their endpoints."""
    return path not in {"/api/v2", "/api/v3"} and not path.startswith(
        ("/api/v2/", "/api/v3/", "/internal/app-runtime/v2/material-access/")
    )


def _decode_jwt_subject(token: str) -> dict | None:
    """Decode a JWT token and return the decoded subject dict, or None on failure."""
    try:
        from bisheng.user.domain.services.auth import AuthJwt

        return AuthJwt().decode_jwt_token(token)
    except Exception:
        return None


def _extract_http_access_token(request: HTTPConnection) -> str | None:
    """Resolve JWT: HttpOnly cookie (e.g. server-rendered) or ``Authorization: Bearer`` (platform SPA).

    Platform axios stores the token in ``localStorage`` and sends Bearer headers;
    skipping Bearer caused ``token_version`` invalidation (account disable) to never
    run for logged-in SPA sessions.
    """
    from bisheng.user.domain.services.platform_transport import access_credential

    platform = access_credential(request)
    if platform:
        return platform
    token = request.cookies.get("access_token_cookie")
    if token:
        return token
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


def _extract_tenant_id_from_token(token: str) -> int:
    """Decode JWT token and extract tenant_id. Returns DEFAULT_TENANT_ID on failure."""
    return _tenant_id_from_subject(_decode_jwt_subject(token))


def _tenant_id_from_subject(subject: dict | None) -> int:
    if subject is None:
        return DEFAULT_TENANT_ID
    return subject.get("tenant_id", DEFAULT_TENANT_ID)


def _set_tenant_context(
    token: str | None = None,
    *,
    decoded_subject: dict | None = None,
) -> int:
    """Set tenant context from JWT cookie token. Returns extracted tenant_id.

    Shared by HTTP and WS middleware. ``decoded_subject`` lets the HTTP
    middleware reuse a JWT decoded earlier in the same request, avoiding a
    second decode on the hot path.
    """
    try:
        if token:
            tid = (
                _tenant_id_from_subject(decoded_subject)
                if decoded_subject is not None
                else _extract_tenant_id_from_token(token)
            )
            set_current_tenant_id(tid)
            return tid
        else:
            from bisheng.common.services.config_service import settings

            if not settings.multi_tenant.enabled:
                set_current_tenant_id(DEFAULT_TENANT_ID)
            return DEFAULT_TENANT_ID
    except Exception:
        try:
            from bisheng.common.services.config_service import settings

            if not settings.multi_tenant.enabled:
                set_current_tenant_id(DEFAULT_TENANT_ID)
        except Exception:
            pass
        return DEFAULT_TENANT_ID


async def _validate_token_version(
    user_id: int,
    payload_token_version: int,
) -> bool:
    """Return True when the JWT ``token_version`` matches the DB value.

    Redis-cached with a 5min TTL (populated lazily by the DAO on miss). On
    any infra failure we **fail-open** — block only on a confirmed mismatch.
    """
    if not user_id:
        return True  # No user claim → let downstream auth handle.
    try:
        from bisheng.user.domain.models.user import UserDao

        current = await UserDao.aget_token_version(user_id)
    except Exception as exc:
        logger.debug("Token version lookup failed user_id={} error_type={}", user_id, type(exc).__name__)
        return True  # fail-open — don't lock users out on cache/DB hiccup
    return int(current) == int(payload_token_version)


async def _validate_current_session_token(user_id: int, token: str) -> bool:
    """Return True when this JWT is the user's current Redis session.

    ``allow_multi_login=true`` skips the check (every issued JWT stays valid).
    On config/Redis failure, or when Redis has no session key, we **fail-open**
    — block only on a confirmed mismatch with a stored token.
    """
    if not user_id or not token:
        return True
    try:
        from bisheng.common.services.config_service import settings

        login_method = await settings.aget_system_login_method()
        if login_method.allow_multi_login:
            return True
    except Exception as exc:
        # Config lookup is best-effort: a miss must not lock users out.
        logger.debug("allow_multi_login lookup failed for user {}: {}", user_id, exc)
        return True

    try:
        from bisheng.core.cache.redis_manager import get_redis_client
        from bisheng.user.domain.const import USER_CURRENT_SESSION

        redis_client = await get_redis_client()
        current_token = await redis_client.aget(USER_CURRENT_SESSION.format(user_id))
    except Exception as exc:
        # Redis hiccup is best-effort: a miss must not lock users out.
        logger.debug("current session lookup failed for user {}: {}", user_id, exc)
        return True

    if not current_token:
        return True
    return str(current_token) == token


async def _check_is_global_super(
    user_id: int,
    *,
    role_ids: Iterable[int] | None = None,
    force_refresh: bool = False,
) -> bool:
    """FGA check: ``user:{id} super_admin system:global`` with Redis caching.

    Used by the middleware to decide whether to inject an IN-list filter
    (non-super) or leave it open (super). Cache key:
    ``user:{id}:is_super`` (the key cleared alongside ``leaf_tenant`` in
    ``UserTenantSyncService._invalidate_redis_caches``).
    """
    if not user_id:
        return False
    from bisheng.common.request_scope import get_admitted_request_scope

    admitted = get_admitted_request_scope()
    if admitted is not None and admitted.user_id == user_id:
        # Downstream legacy helpers must not reintroduce an older positive
        # marker after the route has already established current identity.
        return admitted.is_super
    cache_key = f"user:{user_id}:is_super"
    try:
        from bisheng.core.cache.redis_manager import get_redis_client

        redis = await get_redis_client()
        if not force_refresh:
            cached = await redis.aget(cache_key)
            if cached is not None:
                return bool(int(cached))
    except Exception:
        redis = None  # Fall through to FGA; no cache writes.

    is_super = False
    qualification_error = None
    try:
        from bisheng.permission.application import (
            PermissionObject,
            PermissionSubject,
            get_permission_relation_api,
        )

        permissions = await get_permission_relation_api()
        is_super = await permissions.check(
            subject=PermissionSubject("user", str(user_id)),
            relation="super_admin",
            resource=PermissionObject("system", "global"),
        )
    except Exception as exc:
        qualification_error = exc
        logger.debug("FGA super-admin check failed for user {}: {}", user_id, exc)

    if not is_super:
        try:
            from bisheng.database.constants import AdminRole

            if role_ids is None:
                from bisheng.user.domain.models.user_role import UserRoleDao

                roles = await UserRoleDao.aget_user_roles(user_id)
                resolved_role_ids = [role.role_id for role in roles]
            else:
                resolved_role_ids = role_ids
            is_super = any(int(role_id) == AdminRole for role_id in resolved_role_ids)
        except Exception as exc:
            qualification_error = exc
            logger.debug("legacy AdminRole fallback failed for user {}: {}", user_id, exc)

    if force_refresh and not is_super and qualification_error is not None:
        from bisheng.common.errcode.admin_scope import AdminScopeUnavailableError

        raise AdminScopeUnavailableError() from qualification_error

    try:
        if redis is not None:
            await redis.aset(cache_key, int(is_super), expiration=_IS_SUPER_CACHE_TTL_SECONDS)
    except Exception:
        # Optional cache refresh never replaces the confirmed current decision.
        logger.opt(exception=True).debug("Optional super-admin cache refresh failed")
    return bool(is_super)


def _compute_visible_tenant_ids(
    tenant_id: int,
    is_global_super: bool,
) -> frozenset | None:
    """Return the IN-list frozenset for ``visible_tenant_ids`` or None.

    - Global super without an active admin-scope: ``None`` (no filter).
    - Root user (tenant_id == 1): ``{1}``.
    - Child user (tenant_id != 1 and > 0): ``{tenant_id, 1}`` (own leaf
      plus Root for shared resource visibility).
    - tenant_id == 0 (pending selection): ``frozenset()`` — no resources
      visible, the tenant-status check above will 403 non-exempt paths.
    """
    if is_global_super:
        # F019 AdminScopeMiddleware may later override; default is wide open.
        return None
    if tenant_id == 1:
        return frozenset({1})
    if tenant_id and tenant_id > 0:
        return frozenset({tenant_id, 1})
    return frozenset()


async def _apply_token_version_and_visible(
    request: Request,
    token: str,
    *,
    decoded_subject: dict | None = None,
) -> JSONResponse | None:
    """Enforce token_version + current-session + set visible_tenant_ids.

    Returns a JSONResponse (401) when the token_version mismatches or, with
    ``allow_multi_login=false``, when the JWT is not the Redis current session;
    None otherwise. ``decoded_subject`` lets the caller share a JWT decode
    across middleware steps so the same token isn't decoded twice.
    """
    from bisheng.user.domain.services.platform_identity import is_platform_token

    if is_platform_token(token):
        from bisheng.common.errcode.platform_auth import PlatformAuthError
        from bisheng.user.domain.services.platform_identity import inspect_platform

        try:
            await inspect_platform(request, token)
            return None  # Route admission owns current roles and management scope.
        except PlatformAuthError as exc:
            return JSONResponse(
                status_code=exc.http_status, content=exc.payload(), headers={"Cache-Control": "no-store"}
            )
    subject = decoded_subject if decoded_subject is not None else _decode_jwt_subject(token)
    if subject is None:
        return None  # Undecodable tokens fall through to existing logic.

    desktop_session = "dsh_web_session" in subject
    if desktop_session:
        from bisheng.common.errcode.base import BaseErrorCode
        from bisheng.dsh.domain.services.web_session import validate_web_session

        try:
            await validate_web_session(request, subject)
        except BaseErrorCode:
            return JSONResponse(
                status_code=401,
                content={"status_code": 19103, "status_message": "Enterprise session expired", "data": None},
            )
    user_id = subject.get("user_id")
    payload_tv = int(subject.get("token_version", 0) or 0)
    if user_id and not await _validate_token_version(user_id, payload_tv):
        return JSONResponse(
            status_code=401,
            content={
                "status_code": 19103,
                "status_message": "token_version mismatch — please re-login",
                "data": None,
            },
        )
    if user_id and not desktop_session and not await _validate_current_session_token(user_id, token):
        from bisheng.common.errcode.user import UserLoginOfflineError

        return JSONResponse(
            status_code=401,
            content={
                "status_code": UserLoginOfflineError.Code,
                "status_message": UserLoginOfflineError.Msg,
                "data": None,
            },
        )

    if user_id:
        try:
            from bisheng.user.domain.models.user import UserDao

            row = await UserDao.aget_user(int(user_id))
            if row is not None and int(row.delete or 0) == 1:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status_code": 19104,
                        "status_message": "account disabled — please contact administrator",
                        "data": None,
                    },
                )
        except Exception as exc:
            logger.debug("Account status check failed user_id={} error_type={}", user_id, type(exc).__name__)

    from bisheng.core.context.tenant import set_visible_tenant_ids

    try:
        tenant_id = int(subject.get("tenant_id", 0) or 0)
        is_super = await _check_is_global_super(user_id) if user_id else False
        visible = _compute_visible_tenant_ids(tenant_id, is_super)
        set_visible_tenant_ids(visible)
    except Exception as exc:
        logger.debug("Visible tenant lookup failed error_type={}", type(exc).__name__)
    return None


class CustomMiddleware(BaseHTTPMiddleware):
    """HTTP request middleware — trace ID + tenant context injection."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint):
        # Trace ID
        if request.headers.get("x-trace-id"):
            trace_id = request.headers.get("x-trace-id")
        else:
            trace_id = trace_id_generator()
        ip = get_request_ip(request)
        client_ip_var.set(ip)
        req_path = request.url.path
        # Public and independently credentialed entrances must not interpret
        # unrelated browser credentials before their own endpoint runs.
        is_exempt = req_path.startswith(TENANT_CHECK_EXEMPT_PATHS) or bool(
            re.fullmatch(r"/api/v1/apps/[A-Za-z0-9_-]+/storage(?:/.*)?", req_path)
        )
        dsh_owned = owns_dsh_credential(request.method, req_path)
        dsh_scope = dsh_owned
        market_browser_token = None
        # These accept either a Desktop token or the browser session.
        if dsh_owned and (req_path.startswith("/api/v1/dsh/market/") or req_path == DSH_DEFAULT_MODEL_PATH):
            authorization = request.headers.get("authorization", "")
            desktop = False
            if authorization.startswith("Bearer "):
                import jwt

                try:
                    desktop = jwt.get_unverified_header(authorization[7:]).get("typ") == "bisheng-dsh-access+jwt"
                except jwt.PyJWTError:
                    desktop = False
            if req_path == DSH_DEFAULT_MODEL_PATH:
                from bisheng.user.application.dsh_session import is_desktop_bearer

                # Desktop credentials (legacy DSH or a bisheng-desktop platform session) stay with the
                # endpoint's Desktop validator; any browser credential takes the ordinary selection
                # below (platform cookies, legacy cookie, Bearer; conflicts rejected).
                dsh_owned = is_desktop_bearer(authorization)
            else:
                if authorization.startswith("Bearer "):
                    if not desktop:
                        market_browser_token = authorization[7:]
                else:
                    market_browser_token = request.cookies.get("access_token_cookie")
                if market_browser_token:
                    dsh_owned = False
        trace_id_var.set(trace_id)

        # Tenant context injection from JWT cookie. Decode the JWT once and
        # share it with the F012 token_version + visible_tenant_ids step so
        # the same token isn't decoded twice on the hot path.
        # v2 resolves its API credential and v3 uses its default operator, and DSH
        # owns its own credential. Browser credentials must not change any of
        # those channels' identity or errors.
        try:
            selected_token = (
                _extract_http_access_token(request)
                if _uses_browser_identity(request.url.path)
                and not dsh_owned
                and not is_exempt
                and request.url.path not in {"/api/v1/auth/login", "/api/v1/user/login"}
                else None
            )
        except Exception as exc:
            from bisheng.common.errcode.platform_auth import PlatformAuthError

            if isinstance(exc, PlatformAuthError):
                return JSONResponse(
                    status_code=exc.http_status, content=exc.payload(), headers={"Cache-Control": "no-store"}
                )
            raise
        token = (
            (market_browser_token or selected_token)
            if _uses_browser_identity(request.url.path) and not dsh_owned and not is_exempt
            else None
        )
        if req_path.startswith("/api/v1/auth/"):
            token = None  # Each declared auth route owns its distinct proof.
        from bisheng.user.domain.services.platform_identity import is_platform_token

        if token and is_platform_token(token):
            from bisheng.common.errcode.platform_auth import PlatformAuthError
            from bisheng.user.domain.services.platform_transport import verified_access_cache
            from bisheng.user.platform_auth_runtime import get_platform_auth

            try:
                claims = get_platform_auth(request).decode(token, cache=verified_access_cache(request))
                decoded_subject = {
                    "user_id": int(claims["sub"]),
                    "tenant_id": int(claims["tenant_id"]),
                    "token_version": claims["token_version"],
                }
            except PlatformAuthError as exc:
                return JSONResponse(
                    status_code=exc.http_status, content=exc.payload(), headers={"Cache-Control": "no-store"}
                )
        else:
            decoded_subject = _decode_jwt_subject(token) if token else None
        dsh_scope_tokens = []
        if dsh_scope:
            from bisheng.core.context import tenant as tenant_context

            dsh_scope_tokens = [
                tenant_context.current_tenant_id.set(None),
                tenant_context.set_visible_tenant_ids(None),
                tenant_context.set_admin_scope_tenant_id(None),
                tenant_context.set_is_management_api(False),
                tenant_context._bypass_tenant_filter.set(False),
                tenant_context._strict_tenant_filter.set(False),
            ]
        tenant_id = None if dsh_owned else _set_tenant_context(token, decoded_subject=decoded_subject)

        # Exempt paths run before tenant context is established (login,
        # register, SSO/LDAP callbacks, captcha, env, internal sync hooks).
        # hotfix-3 made ~30 additional tables tenant-aware, and any DAO
        # query touching them on these paths trips NoTenantContextError.
        # Threading ``bypass_tenant_filter()`` through every handler chain
        # is brittle (撞一次修一次); flip the contextvar once here so the
        # whole exempt-path call tree runs under bypass. Non-exempt paths
        # keep strict tenant filtering.
        from bisheng.core.context.tenant import _bypass_tenant_filter

        bypass_token = _bypass_tenant_filter.set(True) if is_exempt else None

        try:
            if token and not is_exempt:
                denial = await _apply_token_version_and_visible(
                    request,
                    token,
                    decoded_subject=decoded_subject,
                )
                if denial is not None:
                    return denial

            # Tenant status checks (F010)
            if not is_exempt and token:
                # tenant_id=0 means pending tenant selection — block non-exempt paths
                if tenant_id == 0:
                    return JSONResponse(
                        status_code=403,
                        content={"status_code": 20004, "status_message": "Missing tenant context", "data": None},
                    )
                # Check if tenant is disabled via Redis blacklist
                if tenant_id and tenant_id > 0:
                    try:
                        from bisheng.core.cache.redis_manager import get_redis_client

                        redis_client = await get_redis_client()
                        from bisheng.tenant.domain.services.tenant_service import DISABLED_TENANT_KEY

                        if await redis_client.aget(DISABLED_TENANT_KEY.format(tenant_id)):
                            return JSONResponse(
                                status_code=403,
                                content={"status_code": 20001, "status_message": "Tenant is disabled", "data": None},
                            )
                    except Exception:
                        pass  # Redis unavailable — fail-open for middleware

            logger.debug("HTTP request started | {} | {} {}", ip, request.method, req_path)
            start_time = time()
            status_code = 500
            try:
                response = await call_next(request)
                if getattr(request.state, "_session_activity_recorded", False):
                    response.headers["X-Auth-Activity-Recorded"] = "1"
                status_code = response.status_code
                response.headers["X-Process-Time"] = str(round(time() - start_time, 4))
                response.headers["X-Trace-ID"] = trace_id
                return response
            finally:
                # Always log timing — even when call_next raises an unhandled
                # exception (hard 500). The exception propagates after this
                # finally so the outer ServerErrorMiddleware still builds the
                # 500 response; status_code stays 500 in that case.
                process_time = round(time() - start_time, 4)
                # HTTP_ACCESS_METRIC: stable, greppable marker for log-collection
                # pipelines (QPS + latency). Keep the token unique — do NOT reuse
                # it on any other log line.
                logger.info(
                    "HTTP_ACCESS_METRIC | {} | {} {} | status_code={} | process_time={}s",
                    ip,
                    request.method,
                    req_path,
                    status_code,
                    process_time,
                )
        finally:
            if bypass_token is not None:
                _bypass_tenant_filter.reset(bypass_token)
            for scope_token in reversed(dsh_scope_tokens):
                scope_token.var.reset(scope_token)


class WebSocketLoggingMiddleware:
    """WebSocket middleware — trace ID + tenant context injection."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            trace_id = trace_id_generator()
            trace_id_var.set(trace_id)
            client_ip_var.set(get_request_ip(HTTPConnection(scope)))

            path = scope.get("path", "")
            if _uses_browser_identity(path) and path not in {"/api/v1/dsh/mobile/attach", "/api/dsh/mobile/attach"}:
                from bisheng.common.errcode.platform_auth import PlatformAuthError
                from bisheng.user.domain.services.platform_identity import is_platform_token
                from bisheng.user.platform_auth_runtime import get_platform_auth

                connection = HTTPConnection(scope)
                try:
                    token = _extract_http_access_token(connection)
                    if is_platform_token(token):
                        # Route admission checks current session state before business
                        # code runs. Only signed claims may seed its tenant lookup.
                        claims = get_platform_auth(connection).decode(token)
                        set_current_tenant_id(int(claims["tenant_id"]))
                    else:
                        _set_tenant_context(token)
                except PlatformAuthError:
                    await send({"type": "websocket.close", "code": 1008})
                    return
            else:
                _set_tenant_context()

        await self.app(scope, receive, send)
