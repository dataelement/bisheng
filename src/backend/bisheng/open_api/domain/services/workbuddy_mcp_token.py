"""Validate the employee identity returned by WorkBuddy token introspection."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any


class WorkBuddyIntrospectionUnavailable(Exception):
    """The identity provider did not give a usable introspection result."""


@dataclass(frozen=True, slots=True)
class WorkBuddyEmployeeIdentity:
    enterprise_id: str
    subject: str


@dataclass(frozen=True, slots=True)
class WorkBuddyEmployeeBinding:
    identity: WorkBuddyEmployeeIdentity
    tenant_id: int
    user_id: int


def find_employee_binding(
    identity: WorkBuddyEmployeeIdentity, bindings: Iterable[WorkBuddyEmployeeBinding]
) -> WorkBuddyEmployeeBinding | None:
    matches = [binding for binding in bindings if binding.identity == identity]
    return matches[0] if len(matches) == 1 else None


async def introspect_employee(
    post_form: Callable[[str, dict[str, str]], Awaitable[Any]],
    *,
    token: str,
    issuer: str,
    enterprise_id: str,
    client_id: str,
    client_secret: str,
    now: int,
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
    if claims["active"] is not True:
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
        or claims.get("client_id") != client_id
        or not isinstance(audience, list)
        or client_id not in audience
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
