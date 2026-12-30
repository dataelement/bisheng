"""Browser credential selection and CSRF; native JSON credentials stay explicit."""

import hmac
import re

import jwt

from bisheng.common.errcode.platform_auth import PlatformAuthError
from bisheng.user.domain.services.platform_origin import browser_origin_allowed, public_origin


def selected_sid(connection):
    selector = connection.headers.get("x-platform-session")
    if selector and connection.url.path in {"/api/v1/auth/logout", "/api/v1/auth/logout-all", "/api/v1/auth/csrf"}:
        if not re.fullmatch(r"[a-f0-9]{32}", selector):
            raise PlatformAuthError("invalid_auth_request")
        return selector
    sid = connection.cookies.get("platform_session_hint", "")
    return sid if re.fullmatch(r"[a-f0-9]{32}", sid) else None


def bearer_credential(connection):
    values = connection.headers.getlist("authorization")
    if len(values) > 1:
        raise PlatformAuthError("credential_conflict")
    if values and values[0].lower().startswith("bearer "):
        return values[0][7:].strip() or None
    return None


def verified_access_cache(connection):
    """Only HTTP shares signature checks between middleware and route admission."""
    if connection.scope["type"] == "http":
        return connection.scope.setdefault("bisheng.verified_access", {})
    return None


def access_credential(connection, *, gateway=False, allow_refresh=False):
    sid = selected_sid(connection)
    cookie = connection.cookies.get(f"platform_access_{sid}") if sid else None
    bearer = bearer_credential(connection)
    if cookie and bearer and not hmac.compare_digest(cookie, bearer):
        raise PlatformAuthError("credential_conflict")
    selected = cookie or bearer
    if selected and connection.scope["type"] == "websocket":
        # Admission caches the user before FastAPI resolves the WebSocket dependency.
        if any(t and t != selected for t in connection.query_params.getlist("t")):
            raise PlatformAuthError("credential_conflict")
    if cookie:
        from bisheng.user.platform_auth_runtime import get_platform_auth

        # An expired Access may accompany a live Refresh. Its label must still match.
        claims = get_platform_auth(connection).decode(cookie, check_exp=False, cache=verified_access_cache(connection))
        if claims.get("session_id") != sid:
            raise PlatformAuthError()
    if not selected and allow_refresh and refresh_credential(connection):
        # The owning endpoint verifies the selected Refresh and its CSRF proof.
        return None
    fixed = connection.cookies.get("access_token_cookie")
    missing_selection = not cookie and not bearer and "platform_session_hint" in connection.cookies
    if fixed and (gateway or missing_selection):
        try:
            payload = jwt.decode(fixed, options={"verify_signature": False})
            if payload.get("bootstrap_only"):
                if cookie and payload.get("session_id") == sid:
                    return cookie or bearer
                return fixed
        except jwt.PyJWTError:
            # A malformed old cookie must not hide an explicit valid session.
            pass
        if missing_selection:
            raise PlatformAuthError()
    return selected


def refresh_credential(connection):
    sid = selected_sid(connection)
    return connection.cookies.get(f"platform_refresh_{sid}") if sid else None


def require_origin(request):
    if not browser_origin_allowed(request) or request.headers.get("sec-fetch-site") not in {
        None,
        "same-origin",
        "none",
    }:
        raise PlatformAuthError("csrf_rejected")


def require_csrf(request, metadata):
    require_origin(request)
    supplied = request.headers.get("x-csrf-token", "")
    if not hmac.compare_digest(supplied, metadata["csrf_token"]):
        raise PlatformAuthError("csrf_rejected")


def deliver(response, request, data, *, native=False):
    response.headers["Cache-Control"] = "no-store"
    public = dict(data)
    if native:
        return public
    sid = data["session_id"]
    options = {"httponly": True, "secure": public_origin(request).startswith("https://"), "samesite": "lax"}
    response.set_cookie(f"platform_access_{sid}", data["access_token"], max_age=data["expires_in"], path="/", **options)
    if "refresh_token" in data:
        response.set_cookie(
            f"platform_refresh_{sid}",
            data["refresh_token"],
            max_age=data["cookie_retention_seconds"],
            path="/api/v1/auth",
            **options,
        )
    public.pop("refresh_token", None)
    public.pop("access_token", None)
    return public
