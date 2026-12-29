"""Short-lived browser sessions bound to the active Desktop grant in Redis."""

import secrets
import time

import jwt

from bisheng.common.errcode.dsh import DshInvalidAccessTokenError
from bisheng.dsh.domain.services.access import principal_scope
from bisheng.user.application.platform_authentication import bind_platform_activity

PREFIX = "dsh:web-session:"
DEFAULT_WEB_SESSION_TTL = 300
MAX_WEB_SESSION_TTL = 86400


def requested_web_session_ttl(max_age) -> int:
    """Installed clients omit max_age and keep the 300 second lifetime.

    A new client asks for up to one day. Anything else, including a bool, is
    treated as omitted so a bad field cannot stretch or shrink the cookie.
    """
    if type(max_age) is not int or max_age < 30:
        return DEFAULT_WEB_SESSION_TTL
    return min(max_age, MAX_WEB_SESSION_TTL)


async def session_store():
    from bisheng.core.cache.redis_manager import get_redis_client

    return (await get_redis_client()).async_connection


async def create_web_session(runtime, authorization: str, max_age=None) -> dict:
    from bisheng.user.domain.models.user import UserDao
    from bisheng.user.domain.services.auth import AuthJwt

    # Keep the wire contract for installed clients; platform credentials still
    # undergo the same auth verification as the new bridge, without fallback.
    principal = await runtime.access.authenticate(authorization)
    # authenticate verified this exact JWT, including its expiration and grant.
    claims = jwt.decode(authorization[7:], options={"verify_signature": False})
    ttl = min(requested_web_session_ttl(max_age), int(claims["exp"]) - int(time.time()))
    if ttl < 30:
        raise DshInvalidAccessTokenError()
    with principal_scope(principal):
        user = await UserDao.aget_user(int(principal.user_id))
        if user is None or int(user.delete or 0) == 1:
            raise DshInvalidAccessTokenError()
        key = secrets.token_urlsafe(32)
        subject = {
            "user_id": int(principal.user_id),
            "user_name": user.user_name,
            "tenant_id": int(principal.tenant_id),
            "token_version": int(user.token_version or 0),
            "dsh_web_session": key,
        }
        cookie = AuthJwt().create_access_token(subject, expires_in=ttl)
        redis = await session_store()
        await redis.set(PREFIX + key, authorization, ex=ttl)
    return {"cookie": cookie, "cookie_name": runtime.settings.web_session_cookie_name, "expires_in": ttl}


async def validate_web_session(connection, subject: dict) -> None:
    from bisheng.dsh.access_runtime import get_runtime, get_settings

    key = subject.get("dsh_web_session")
    if not isinstance(key, str) or len(key) != 43:
        raise DshInvalidAccessTokenError()
    redis = await session_store()
    authorization = await redis.get(PREFIX + key)
    if not authorization:
        raise DshInvalidAccessTokenError()
    if isinstance(authorization, bytes):
        authorization = authorization.decode("utf-8")
    runtime = await get_runtime(connection, get_settings())
    principal = await runtime.access.authenticate(authorization)
    if (int(principal.user_id), int(principal.tenant_id)) != (subject["user_id"], subject["tenant_id"]):
        raise DshInvalidAccessTokenError()
    # Authentication only binds the exact device. The shared entrance hook
    # records explicitly marked business requests after identity validation.
    state = getattr(connection, "state", None)
    if state is not None:
        from bisheng.dsh.application.session_activity import DshSessionActivity
        from bisheng.user.application.dsh_session import desktop_auth_error

        if principal.platform_reference is not None:
            bind_platform_activity(
                connection, runtime.platform_sessions, authorization[7:], error_mapper=desktop_auth_error
            )
        else:
            state.authenticated_activity = DshSessionActivity(runtime.sessions, principal)
