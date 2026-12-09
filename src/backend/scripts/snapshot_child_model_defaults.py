"""F005 upgrade step: give every child tenant its own system model settings.

From 3.1.0 a child tenant no longer reads Root's system model settings. Before
the new version starts, this script copies Root's settings into each child
that is not archived (active or disabled: a disabled child is enabled again
later with the settings it has then) for every settings key the child has not configured itself, with the same
rules as a new mount: keep the models the child can use, fill empty slots from
those models, leave the rest empty. Keys a child already configured are not
changed.

It also copies Root's price of each Root model shared with a child tenant
(active or disabled) that has no price of its own yet. Models whose Root price is
missing are listed under ``root_price_missing``: a child administrator, or Root,
must fill them in.

Run from src/backend with the live service config, after alembic and before the
new services start:

  python scripts/snapshot_child_model_defaults.py --operator-user-id 1
  python scripts/snapshot_child_model_defaults.py --operator-user-id 1 --apply

Preview is the default and writes nothing. Both modes print, per tenant, the
keys that are copied and the slots that stay empty; send that list to each
tenant's administrator. Running ``--apply`` again writes nothing new.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from bisheng.common.services.config_service import settings
from bisheng.core.context import close_app_context, initialize_app_context
from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    management_tenant_scope,
    set_current_tenant_id,
)
from bisheng.database.models.tenant import ROOT_TENANT_ID, TenantDao

EXIT_FAILED_TENANTS = 2


async def _child_ids():
    """Root's children that are not archived; disabled children are included."""
    from sqlmodel import select

    from bisheng.core.database import get_async_db_session
    from bisheng.database.models.tenant import Tenant

    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            return sorted(
                (
                    await session.exec(
                        select(Tenant.id).where(Tenant.parent_tenant_id == ROOT_TENANT_ID, Tenant.status != "archived")
                    )
                ).all()
            )


def _require_root_super(identity):
    if not getattr(identity, "is_global_super", False) or getattr(identity, "tenant_id", None) != ROOT_TENANT_ID:
        raise ValueError("An active Root global-super operator is required")


async def snapshot_all(*, identity, apply):
    """Copy missing settings keys for every non-archived child; return the report and the exit code."""
    import bisheng.llm.domain.services.llm  # noqa: F401  (import order: breaks a known cycle)
    from bisheng.llm.application.child_model_snapshot import (
        amissing_model_keys,
        apending_model_slots,
        asnapshot_child_model_defaults,
    )
    from bisheng.llm.domain.services.default_reference_extractor import MODEL_DEFAULT_SCHEMAS

    KEY_ORDER = list(MODEL_DEFAULT_SCHEMAS)
    _require_root_super(identity)
    child_ids = await _child_ids()
    with bypass_tenant_filter():
        names = (
            {tenant.id: tenant.tenant_name for tenant in await TenantDao.aget_by_ids(child_ids)} if child_ids else {}
        )
    tenants = []
    for child_id in child_ids:
        row = {"tenant_id": child_id, "tenant_name": names.get(child_id)}
        try:
            row["copied_keys"] = await amissing_model_keys(child_id)
            # Copied keys report the snapshot result. Keys the child already has
            # are read as stored, so every run lists all slots that are empty.
            copied = (
                await asnapshot_child_model_defaults(child_id, login_user=identity, dry_run=not apply)
                if row["copied_keys"]
                else []
            )
            stored = [item for item in await apending_model_slots(child_id) if item.key not in row["copied_keys"]]
            pending = sorted([*copied, *stored], key=lambda item: KEY_ORDER.index(item.key))
            row["pending"] = [{"key": item.key, "slots": list(item.slot_ids)} for item in pending]
        except Exception as error:
            logger.exception("Snapshot of system model settings failed for tenant {}", child_id)
            row["error"] = type(error).__name__
        tenants.append(row)
    prices = await backfill_prices(identity=identity, apply=apply)
    report = {"applied": apply, "tenants": tenants, "prices": prices}
    failed = any("error" in row for row in [*tenants, *prices])
    return report, EXIT_FAILED_TENANTS if failed else 0


async def backfill_prices(*, identity, apply):
    """Copy missing price copies for every non-archived child (F005 AC-30)."""
    from bisheng.llm.domain.pricing.tenant_pricing import abackfill_child_pricing

    child_ids = await _child_ids()
    rows = []
    for child_id in child_ids:
        row = {"tenant_id": child_id}
        try:
            row.update(await abackfill_child_pricing(child_id, actor_user_id=identity.user_id, dry_run=not apply))
        except Exception as error:
            logger.exception("Price copy failed for tenant {}", child_id)
            row["error"] = type(error).__name__
        if row.get("copied") or row.get("root_price_missing") or "error" in row:
            rows.append(row)
    return rows


async def run(args):
    from scripts.repair_model_sharing import operator_identity, prepare_runtime

    set_current_tenant_id(ROOT_TENANT_ID)
    await initialize_app_context(config=settings, instance_role="script")
    try:
        await prepare_runtime()
        with management_tenant_scope(ROOT_TENANT_ID):
            identity = await operator_identity(args.operator_user_id)
            return await snapshot_all(identity=identity, apply=args.apply)
    finally:
        await close_app_context()


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--operator-user-id", type=int, required=True, help="A Root global super admin")
    parser.add_argument("--apply", action="store_true", help="Write the settings; without it only preview")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.operator_user_id <= 0:
        parser.error("operator user ID must be positive")
    report, code = asyncio.run(run(args))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
