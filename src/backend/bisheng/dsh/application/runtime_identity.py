"""Recheck a persisted desktop (natural-person) publish reference before queued runtime effects.

v3.1.0 F005 (cloud workbench plan v1.4 §4.3): the approval of a Desktop submission
may land hours later, after the employee signed out of the client, so the person
is rechecked -- still a member, still in that tenant -- rather than the client
session that submitted. The restored identity carries the same credential
reference the submission recorded, which is what the saved authorization
context is compared against before the release goes online.
"""

from copy import deepcopy

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.dsh.domain.services.access import DshPrincipal
from bisheng.user.domain.repositories.runtime_identity import current_runtime_person


async def resolve_desktop_runtime_identity(reference):
    try:
        if reference["kind"] != "dsh_session":
            raise ValueError("unsupported reference")
        principal = DshPrincipal.model_validate(reference["principal"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PermissionDeniedError(reason="runtime_desktop_identity_invalid") from exc
    result = await current_runtime_person(int(principal.user_id))
    if result is None:
        raise PermissionDeniedError(reason="runtime_desktop_person_unavailable")
    user, tenant = result
    if int(tenant) != int(principal.tenant_id):
        raise PermissionDeniedError(reason="runtime_desktop_identity_changed")
    identity = await UserPayload.init_login_user(
        user_id=user.user_id, user_name=user.user_name, tenant_id=int(tenant), token_version=user.token_version
    )
    identity._runtime_credential_reference = deepcopy(reference)
    return identity
