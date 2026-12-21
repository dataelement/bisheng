#!/usr/bin/env python3
"""Refresh only assistant_llm reverse hints after retiring its inference list.

Run from src/backend with the service's config environment:
    python scripts/refresh_assistant_model_references.py --tenant-id 2
    python scripts/refresh_assistant_model_references.py --tenant-id 2 --apply

The default is read-only. Apply recomputes only this tenant's assistant_llm
projection from actual configuration; it never changes raw configuration or
another default source. Re-running has the same semantic reference set.

To recover explicitly identified pre-upgrade assistants with an empty model:
    python scripts/refresh_assistant_model_references.py --tenant-id 2 \
        --restore-assistant-id UUID --created-before 2026-12-14T10:00:00
Repeat with --apply --expected-default-sha DIGEST_FROM_PREVIEW. The cutoff is
the actual upgrade time in the database's local time. This mode binds only the
original default retained in assistant_llm.llm_list; it never picks another model.
"""

import argparse
import asyncio
import json
import os
import sys

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)


async def run(args):
    from bisheng.common.services.config_service import settings
    from bisheng.core.context.manager import app_context
    from bisheng.core.database.manager import DatabaseManager
    from bisheng.llm.application.assistant_reference_upgrade import refresh_assistant_default

    database = DatabaseManager(
        database_url=settings.database_url, engine_config=settings.database_pool.as_engine_kwargs()
    )
    try:
        app_context.register_context(database)
        await app_context.async_get_instance(DatabaseManager.name)
        if getattr(args, "restore_assistant_id", None):
            from bisheng.assistant.application.legacy_default_upgrade import restore_legacy_assistant_defaults

            return await restore_legacy_assistant_defaults(
                tenant_id=args.tenant_id,
                assistant_ids=args.restore_assistant_id,
                created_before=args.created_before,
                apply=args.apply,
                expected_default_sha=args.expected_default_sha,
            )
        return await refresh_assistant_default(tenant_id=args.tenant_id, apply=args.apply)
    finally:
        await database.async_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--restore-assistant-id", action="append")
    from datetime import datetime

    parser.add_argument("--created-before", type=datetime.fromisoformat)
    parser.add_argument("--expected-default-sha")
    args = parser.parse_args()
    if args.tenant_id <= 0:
        parser.error("--tenant-id must be positive")
    if args.restore_assistant_id and (
        args.created_before is None
        or args.created_before.tzinfo is not None
        or (args.apply and not args.expected_default_sha)
    ):
        parser.error("recovery requires --created-before in database-local time and --expected-default-sha for apply")
    print(json.dumps(asyncio.run(run(args)), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
