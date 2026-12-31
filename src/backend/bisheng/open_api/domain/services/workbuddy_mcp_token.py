"""Validate the employee identity returned by WorkBuddy token introspection."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


class WorkBuddyIntrospectionUnavailable(Exception):
    """The identity provider did not give a usable introspection result."""


@dataclass(frozen=True, slots=True)
class WorkBuddyEmployeeIdentity:
    enterprise_id: str
    subject: str


async def introspect_employee(
    post_form: Callable[[str, dict[str, str]], Awaitable[Any]],
    *,
    token: str,
    issuer: str,
    enterprise_id: str,
    client_id: str,
    client_secret: str,
    now: int,
    token_client_id: str | None = None,
) -> WorkBuddyEmployeeIdentity | None:
    claims = await post_form(
        f"{issuer}/introspect",
        {
            "token": token,
            "client_id": client_id,
            "client_secret": client_secret,
        },
    )
    if not isinstance(claims, dict) or "active" not in claims:
        raise WorkBuddyIntrospectionUnavailable()
    if claims["active"] is not True or claims.get("error") or claims.get("errCode"):
        return None
    audience = claims.get("aud")
    if isinstance(audience, str):
        audience = [audience]
    subject = claims.get("sub")
    expiry = claims.get("exp")
    issued = claims.get("iat")
    not_before = claims.get("nbf")
    if (
        claims.get("iss") != issuer
        or claims.get("tid") != enterprise_id
        # The connector client and the resource application are distinct on OneID.
        or claims.get("client_id") != (token_client_id or client_id)
        or audience != [client_id]
        or not isinstance(subject, str)
        or not subject
        or subject != subject.strip()
        or type(expiry) is not int
        or type(issued) is not int
        or type(not_before) is not int
        or not max(issued, not_before) <= now < expiry
    ):
        return None
    return WorkBuddyEmployeeIdentity(enterprise_id, subject)


async def get_employee_external_id(
    get_userinfo: Callable[[str, str], Awaitable[Any]],
    *,
    issuer: str,
    token: str,
    identity: WorkBuddyEmployeeIdentity,
) -> str | None:
    profile = await get_userinfo(f"{issuer}/userinfo", token)
    if not isinstance(profile, dict):
        raise WorkBuddyIntrospectionUnavailable()
    if profile.get("error") or profile.get("errCode"):
        return None
    if profile.get("tid") != identity.enterprise_id or profile.get("sub") != identity.subject:
        return None
    alias = profile.get("alias_id")
    if isinstance(alias, str) and 0 < len(alias) <= 128 and alias == alias.strip() and alias.isprintable():
        return alias
    return None
