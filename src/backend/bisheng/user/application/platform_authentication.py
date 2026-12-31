"""Shared platform credential verification, references and authenticated activity."""

from dataclasses import dataclass

import jwt

from bisheng.common.errcode.platform_auth import PlatformAuthError
from bisheng.core.session_activity import AuthenticatedActivity
from bisheng.user.domain.services.platform_transport import verified_access_cache


@dataclass(frozen=True)
class VerifiedPlatformAuthentication:
    claims: dict
    metadata: dict
    reference: dict


async def authenticate_platform_token(service, token, *, client_id=None, inspect_token=None, cache=None):
    """Verify exactly one platform authority and expose a credential-free reference."""
    if inspect_token is None:
        if cache is None:
            cache = {}
        metadata = await service.inspect(token, cache=cache)
    else:
        metadata = await inspect_token(token)
    claims = service.decode(token, cache=cache)
    if client_id is not None and claims["client_id"] != client_id:
        raise PlatformAuthError("invalid_access_token")
    reference = {
        "kind": "platform_session",
        "session_id": claims["session_id"],
        "session_version": claims["session_version"],
        "user_id": int(claims["sub"]),
        "tenant_id": int(claims["tenant_id"]),
        "token_version": claims["token_version"],
        "expires_at": metadata["access_expires_at"],
    }
    return VerifiedPlatformAuthentication(claims, metadata, reference)


class PlatformActivity(AuthenticatedActivity):
    def __init__(self, service, token, *, error_mapper=None, cache=None):
        self.service = service
        self.token = token
        self.error_mapper = error_mapper
        self.cache = cache

    async def record(self):
        try:
            await self.service.activity(self.token, cache=self.cache)
        except PlatformAuthError as exc:
            if self.error_mapper is None:
                raise
            raise self.error_mapper(exc) from exc

    def policy_for(self, endpoint):
        return getattr(endpoint, "__platform_session_activity_policy__", None) or super().policy_for(endpoint)


def bind_platform_activity(connection, service, token, *, error_mapper=None):
    connection.state.authenticated_activity = PlatformActivity(
        service, token, error_mapper=error_mapper, cache=verified_access_cache(connection)
    )


def is_platform_token(token):
    """Select the platform validator by ownership markers; never authenticate here."""
    try:
        header = jwt.get_unverified_header(token)
        return header.get("typ") == "bisheng-platform-access+jwt" or header.get("kid") == "platform-access-v1"
    except (jwt.PyJWTError, TypeError):
        return False
