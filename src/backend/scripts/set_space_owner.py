#!/usr/bin/env python3
"""Hand over a single knowledge space or folder when the owner changes.

Run from src/backend with the API's config. Preview by default, --apply writes.
Use the numeric resource ID and employee number (external_id, including leading zeros). No descendants or unrelated grants are rewritten.

    bash scripts/set_space_owner.sh space 123 00007
    bash scripts/set_space_owner.sh folder 456 00007 --apply

Exit 1 indicates an invalid target, 2 a runtime or partial-write failure.
After correcting a failure, retry the same transfer to finish reconciliation.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import replace

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from loguru import logger  # noqa: E402
from sqlmodel import select  # noqa: E402

from bisheng.common.models.space_channel_member import (  # noqa: E402
    BusinessTypeEnum,
    MembershipStatusEnum,
    SpaceChannelMember,
    UserRoleEnum,
)
from bisheng.core.context.tenant import bypass_tenant_filter, exact_tenant_filter  # noqa: E402
from bisheng.core.database import get_async_db_session  # noqa: E402
from bisheng.database.models.tenant import UserTenant  # noqa: E402
from bisheng.knowledge.domain.models.department_knowledge_space import DepartmentKnowledgeSpaceDao  # noqa: E402
from bisheng.knowledge.domain.models.folder_deletion import FolderStatus  # noqa: E402
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum  # noqa: E402
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile  # noqa: E402
from bisheng.permission.application.access import get_f048_resource_adapter, get_f048_runtime  # noqa: E402
from bisheng.permission.application.runtime import _idempotency_key, stable_assignee_id  # noqa: E402
from bisheng.permission.domain.services.permission_action_service import PermissionActor  # noqa: E402
from bisheng.user.domain.models.user import User  # noqa: E402
from scripts.set_admin import maintenance_runtime  # noqa: E402


class InvalidTarget(Exception):
    """No change should be attempted."""


async def _context(kind, row, user_id):
    actor = PermissionActor(user_id=user_id, current_tenant_id=row.tenant_id)
    adapter = await get_f048_resource_adapter(kind)
    target = await adapter.resolve_permission_target(
        resource_type=kind,
        resource_id=str(row.id),
        actor=actor,
        action="manage_permission",
    )
    runtime = await get_f048_runtime()
    context = await runtime.build_grant_context(actor=actor, target=target)
    # Maintenance authority belongs to this operation, never to the recipient.
    return runtime, replace(context, system_authorized=True, capabilities=())


def _creator(context):
    owners = [grant for grant in context.grants if grant.model.model_key == "owner" and grant.model.active]
    sources = [(grant, source) for grant in owners for source in grant.sources if source.active and source.protected]
    if len(sources) != 1 or sources[0][1].source_type != "CREATOR" or sources[0][1].subject_type != "user":
        raise InvalidTarget("Expected exactly one protected creator. Inspect existing permissions first.")
    return sources[0]


async def _project(runtime, context, user_id):
    grant, old = _creator(context)
    if old.subject_id == str(user_id):
        return
    target = context.target
    provisional = runtime._sources.canonicalize_source(
        source_id=1,
        subject_type="user",
        subject_id=str(user_id),
        source_type="CREATOR",
        # The source fingerprint is based on the reference alone. Include
        # the recipient so a handover cannot collide with the old identity.
        source_ref=f"{target.resource_type}:{target.resource_id}:user:{user_id}",
        protected=True,
    )
    new = replace(
        provisional,
        source_id=stable_assignee_id(
            grant_key=f"{grant.grant_id}:at:{target.resource_version}",
            source_fingerprint=provisional.source_fingerprint,
        ),
    )
    # Keep the owner grant alive throughout and project both deltas in one version.
    added = runtime._sources.add_source(grant, new)
    removed = runtime._sources.remove_source(added.grant, source_id=old.source_id)
    await runtime._grants._project_changes(
        context,
        tuple(removed.grant if g is grant else g for g in context.grants),
        added.deltas + removed.deltas,
        2,
        _idempotency_key(
            "owner-handover",
            target.tenant_id,
            target.resource_type,
            target.resource_id,
            target.resource_version,
            user_id,
        ),
    )


async def _members(session, space_id, previous_id, user_id):
    members = (
        await session.exec(
            select(SpaceChannelMember)
            .where(
                SpaceChannelMember.business_type == BusinessTypeEnum.SPACE,
                SpaceChannelMember.business_id == str(space_id),
                (SpaceChannelMember.user_role == UserRoleEnum.CREATOR) | (SpaceChannelMember.user_id == user_id),
            )
            .with_for_update()
        )
    ).all()
    candidate = None
    for member in members:
        if member.user_id == user_id:
            candidate = member
        elif member.user_id == previous_id:
            await session.delete(member)
        else:
            raise InvalidTarget("Unexpected creator membership. Inspect before transferring.")
    if candidate is None:
        candidate = SpaceChannelMember(business_type=BusinessTypeEnum.SPACE, business_id=str(space_id), user_id=user_id)
    candidate.user_role = UserRoleEnum.CREATOR
    candidate.status = MembershipStatusEnum.ACTIVE
    session.add(candidate)


async def _department(binding, user_id):
    from bisheng.knowledge.domain.services.department_knowledge_space_service import DepartmentKnowledgeSpaceService

    if binding.admin_user_id != user_id and not await DepartmentKnowledgeSpaceDao.areplace_admin(
        row_id=binding.id,
        expected_admin_user_id=binding.admin_user_id,
        new_admin_user_id=user_id,
    ):
        raise RuntimeError("Concurrent department owner change. Preview again.")
    await DepartmentKnowledgeSpaceService._materialize_space_admin(space_id=binding.space_id, user_id=user_id)
    await DepartmentKnowledgeSpaceService._cleanup_replaced_space_admins(space_id=binding.space_id)


async def transfer(kind: str, resource_id: int, employee_no: str, *, apply: bool) -> None:
    model = Knowledge if kind == "knowledge_space" else KnowledgeFile
    async with get_async_db_session() as session:
        with bypass_tenant_filter():
            query = select(model).where(model.id == resource_id)
            row = (await session.exec(query.with_for_update() if apply else query)).one_or_none()
        if row is None or not row.tenant_id:
            raise InvalidTarget("Resource missing or tenant unknown")
        with exact_tenant_filter(row.tenant_id):
            if model is KnowledgeFile:
                if row.file_type != FileType.DIR.value or row.status == FolderStatus.DELETING:
                    raise InvalidTarget("Expected a live folder")
                space = (await session.exec(select(Knowledge).where(Knowledge.id == row.knowledge_id))).one_or_none()
            else:
                space = row
            if not space or space.tenant_id != row.tenant_id or space.type != KnowledgeTypeEnum.SPACE.value:
                raise InvalidTarget("Expected a knowledge space in the same tenant")
            users = (
                await session.exec(
                    select(User)
                    .join(UserTenant, UserTenant.user_id == User.user_id)
                    .where(
                        User.external_id == employee_no,
                        User.delete == 0,
                        UserTenant.tenant_id == row.tenant_id,
                        UserTenant.status == "active",
                        UserTenant.is_active == 1,
                    )
                    .limit(2)
                )
            ).all()
            if len(users) != 1 or users[0].external_id != employee_no:
                raise InvalidTarget("Employee number must match exactly one active user in this tenant")
            user = users[0]
            user_id = user.user_id
            binding = await DepartmentKnowledgeSpaceDao.aget_by_space_id(space.id) if model is Knowledge else None
            runtime, context = await _context(kind, row, user_id)
            if binding:
                previous = binding.admin_user_id
            else:
                previous = int(_creator(context)[1].subject_id)
                if previous not in (row.user_id, user_id):
                    raise InvalidTarget("Business and permission owners disagree. Inspect before transferring.")
            label = "department_space" if binding else kind
            name = row.name if model is Knowledge else row.file_name
            print(
                f"{label} {resource_id} {name!r} tenant={row.tenant_id} owner={previous} -> {user_id} ({user.user_name}, employee_no={employee_no})"
            )
            if not apply:
                print("Preview only. Add --apply to write.")
                return
            if binding:
                await session.rollback()
                await _department(binding, user_id)
            else:
                if model is Knowledge:
                    await _members(session, resource_id, row.user_id, user_id)
                else:
                    row.user_name = user.user_name
                row.user_id = user_id
                await session.flush()
                await _project(runtime, context, user_id)
                await session.commit()
            print("Owner transfer completed.")


async def _run(args) -> int:
    try:
        async with maintenance_runtime(with_resource_adapters=True):
            await transfer(
                "knowledge_space" if args.kind == "space" else "folder",
                args.resource_id,
                args.employee_no,
                apply=args.apply,
            )
        return 0
    except InvalidTarget as exc:
        print(exc, file=sys.stderr)
        return 1
    except Exception:
        logger.exception("Owner handover failed. Check current state and retry the same target after recovery.")
        return 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=("space", "folder"))
    parser.add_argument("resource_id", type=int)
    parser.add_argument("employee_no", type=str.strip, help="Personnel ID shown in the member list")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", dest="apply", action="store_false")
    args = parser.parse_args()
    if args.resource_id <= 0 or not args.employee_no:
        parser.error("Provide a positive resource ID and a non-empty employee number")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
