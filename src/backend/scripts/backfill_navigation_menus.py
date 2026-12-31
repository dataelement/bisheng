"""Upgrade existing navigation grants for one tenant. Dry-run unless --apply is supplied.

Run from src/backend with PYTHONPATH=. and the deployment's config, after schema upgrade,
while role and approval writes are paused. See scripts/README.md for recovery and revocation.
"""

import argparse
import asyncio
import json
from collections import defaultdict
from datetime import datetime

from sqlmodel import select

from bisheng.approval.domain.models.user_menu_access import UserMenuAccess, UserMenuAccessStatus
from bisheng.common.models.config import Config
from bisheng.core.context.manager import close_app_context
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.database.models.role_access import AccessType, RoleAccess
from bisheng.database.models.tenant import Tenant
from bisheng.role.domain.menu import UPLOAD, UPLOAD_OFF

SOURCE = "navigation_upgrade_v1"
WEB_MENU = AccessType.WEB_MENU.value


def additions(keys, *, role):
    if role and not keys.intersection({"workstation", "frontend"}):
        return set()
    grants = set()
    if "home" in keys:
        grants.add("capabilities")
        if role and UPLOAD_OFF not in keys:
            grants.add(UPLOAD)
    if keys.intersection({"home", "apps", "knowledge_space", "subscription"}):
        grants.add("square")
    return grants - keys


async def migrate(tenant_id, *, apply=False):
    marker = f"enterprise-navigation:v1:{tenant_id}"
    with tenant_execution_scope(tenant_id):
        async with get_async_db_session() as db:
            tenant = select(Tenant.id).where(Tenant.id == tenant_id)
            if (await db.exec(tenant.with_for_update() if apply else tenant)).first() is None:
                raise ValueError("Tenant does not exist")
            if (await db.exec(select(Config.id).where(Config.key == marker))).first() is not None:
                return {"tenant_id": tenant_id, "status": "already_completed"}
            roles = defaultdict(set)
            for rid, key in await db.exec(
                select(RoleAccess.role_id, RoleAccess.third_id).where(
                    RoleAccess.tenant_id == tenant_id, RoleAccess.type == WEB_MENU
                )
            ):
                roles[rid].add(key)
            personal = defaultdict(set)
            recorded = defaultdict(set)
            for uid, key, status in await db.exec(
                select(UserMenuAccess.user_id, UserMenuAccess.menu_key, UserMenuAccess.status).where(
                    UserMenuAccess.tenant_id == tenant_id
                )
            ):
                recorded[uid].add(key)
                if status == UserMenuAccessStatus.ACTIVE:
                    personal[uid].add(key)
            role_count = personal_count = 0
            for rid, keys in roles.items():
                for key in sorted(additions(keys, role=True)):
                    role_count += 1
                    if apply:
                        db.add(RoleAccess(tenant_id=tenant_id, role_id=rid, third_id=key, type=WEB_MENU))
            for uid, keys in personal.items():
                # Retain explicit removals. Multiple earlier grants generate one independent row.
                for key in sorted(additions(keys, role=False) - recorded[uid]):
                    personal_count += 1
                    if apply:
                        db.add(
                            UserMenuAccess(
                                tenant_id=tenant_id,
                                user_id=uid,
                                menu_key=key,
                                grant_source=SOURCE,
                                status=UserMenuAccessStatus.ACTIVE,
                            )
                        )
            counts = {"tenant_id": tenant_id, "role_grants": role_count, "personal_grants": personal_count}
            if apply:
                db.add(Config(key=marker, value=json.dumps(counts)))
                await db.commit()
            return {**counts, "status": "applied" if apply else "preview"}


async def revoke(tenant_id, user_id, menu, operator_id, *, apply=False):
    """Only retire the upgrade source. Never modify or impersonate an approval."""
    if menu not in {"capabilities", "square"} or min(user_id, operator_id) <= 0:
        raise ValueError("Invalid revocation target")
    with tenant_execution_scope(tenant_id):
        async with get_async_db_session() as db:
            stmt = select(UserMenuAccess).where(
                UserMenuAccess.tenant_id == tenant_id,
                UserMenuAccess.user_id == user_id,
                UserMenuAccess.menu_key == menu,
                UserMenuAccess.grant_source == SOURCE,
                UserMenuAccess.status == UserMenuAccessStatus.ACTIVE,
            )
            grant = (await db.exec(stmt.with_for_update() if apply else stmt)).one_or_none()
            status = "no_active_grant"
            if grant:
                status = "would_revoke"
                if apply:
                    grant.status = UserMenuAccessStatus.REVOKED
                    grant.revoked_at = datetime.now()
                    grant.revoked_by_user_id = operator_id
                    grant.revoked_reason = "Navigation upgrade grant retired"
                    await db.commit()
                    status = "revoked"
            return {"tenant_id": tenant_id, "user_id": user_id, "menu": menu, "status": status}


async def run(args):
    try:
        if args.revoke:
            return await revoke(args.tenant_id, args.user_id, args.revoke, args.operator_id, apply=args.apply)
        return await migrate(args.tenant_id, apply=args.apply)
    finally:
        await close_app_context()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--revoke", choices=("capabilities", "square"))
    parser.add_argument("--user-id", type=int)
    parser.add_argument("--operator-id", type=int)
    args = parser.parse_args()
    if args.revoke and (not args.user_id or not args.operator_id):
        parser.error("--revoke requires --user-id and --operator-id")
    if not args.revoke and (args.user_id is not None or args.operator_id is not None):
        parser.error("user and operator options are only valid with --revoke")
    print(json.dumps(asyncio.run(run(args))))
