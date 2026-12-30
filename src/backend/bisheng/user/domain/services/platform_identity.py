"""Map shared verified platform authentication to the current Web identity."""

from bisheng.user.application.platform_authentication import (
    PlatformActivity,
    authenticate_platform_token,
    bind_platform_activity,
    is_platform_token,
)
from bisheng.user.domain.services.platform_transport import access_credential, verified_access_cache
from bisheng.user.platform_auth_runtime import get_platform_auth

# Preserve the legacy import path while authentication uses the shared adapter.
__all__ = ["PlatformActivity", "authenticate_platform", "inspect_platform", "is_platform_token"]


async def inspect_platform(connection, token):
    """Reuse admission only inside one HTTP request, never across WS messages."""
    service = get_platform_auth(connection)
    http = connection.scope["type"] == "http"
    admitted = getattr(connection.state, "platform_session_admission", None) if http else None
    if admitted is not None and admitted[0] is service and admitted[1] == token:
        return admitted[2]
    data = await service.inspect(token, cache=verified_access_cache(connection))
    if http:
        connection.state.platform_session_admission = (service, token, data)
    return data


async def authenticate_platform(connection, *, identity_class=None, token=None):
    from bisheng.user.domain.services.auth import LoginUser

    service = get_platform_auth(connection)
    if token is None:
        token = access_credential(connection)
    authentication = await authenticate_platform_token(
        service,
        token,
        inspect_token=lambda candidate: inspect_platform(connection, candidate),
        cache=verified_access_cache(connection),
    )
    claims = authentication.claims
    cls = identity_class or LoginUser
    user = await cls.init_login_user(
        user_id=int(claims["sub"]),
        user_name=authentication.metadata["user"]["user_name"],
        tenant_id=int(claims["tenant_id"]),
        token_version=claims["token_version"],
        **({"require_current_super": True} if getattr(connection.state, "require_current_super", False) else {}),
    )
    user._runtime_credential_reference = authentication.reference
    bind_platform_activity(connection, service, token)
    return user
