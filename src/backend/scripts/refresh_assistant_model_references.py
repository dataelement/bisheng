#!/usr/bin/env python3
"""Refresh only assistant_llm reverse hints after retiring its inference list.

Run from src/backend with the service's config environment:
    python scripts/refresh_assistant_model_references.py --tenant-id 2
    python scripts/refresh_assistant_model_references.py --tenant-id 2 --apply

The default is read-only. Apply recomputes only this tenant's assistant_llm
projection from actual configuration; it never changes raw configuration or
another default source. Re-running has the same semantic reference set.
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
        return await refresh_assistant_default(tenant_id=args.tenant_id, apply=args.apply)
    finally:
        await database.async_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.tenant_id <= 0:
        parser.error("--tenant-id must be positive")
    print(json.dumps(asyncio.run(run(args)), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
