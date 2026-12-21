"""Plan or detach model-release links belonging to retired F048 Catalogs."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bisheng.common.services.config_service import settings
from bisheng.core.context.manager import app_context
from bisheng.core.database.manager import DatabaseManager
from bisheng.core.openfga.client import FGAClient
from bisheng.core.openfga.discovery import discover_openfga_runtime
from bisheng.permission.application.catalog_api import OpenFGACatalogProjector
from bisheng.permission.application.sql_runtime import RedisConsistencyMarker


async def _main(args: argparse.Namespace) -> None:
    database = DatabaseManager(
        database_url=settings.database_url, engine_config=settings.database_pool.as_engine_kwargs()
    )
    app_context.register_context(database)
    try:
        pin = await discover_openfga_runtime(settings.openfga, expected_model=None, allow_bootstrap=False)
        client = FGAClient(
            api_url=settings.openfga.api_url,
            store_id=pin.store_id,
            model_id=pin.model_id,
            timeout=settings.openfga.timeout,
        )
        try:
            projector = OpenFGACatalogProjector(client=client, marker=RedisConsistencyMarker())
            current, links = await projector.plan_retired_model_links()
            if args.apply and current != args.confirm_current:
                raise RuntimeError("The current Catalog differs from --confirm-current")
            summary = {
                "store_id": pin.store_id,
                "authorization_model_id": pin.model_id,
                "current_release": current,
                "retired_releases": len(links),
                "planned_deletes": sum(map(len, links.values())),
            }
            plan = {**summary, "links": {str(release_id): rows for release_id, rows in links.items()}}
            if args.apply and json.loads(args.confirm_plan.read_text(encoding="utf-8")) != plan:
                raise RuntimeError("The Store or retired links changed since the confirmed dry-run")
            if args.plan_file:
                fd = os.open(args.plan_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as out:
                    json.dump(plan, out, ensure_ascii=False, indent=2)
                    out.flush()
                    os.fsync(out.fileno())
            print(json.dumps(summary), flush=True)
            if args.apply:
                await projector.queue_historical_model_link_deletes(current, links)
                await projector.finish_retired_model_links()
                verified_current, remaining = await projector.plan_retired_model_links()
                if verified_current != current or remaining:
                    raise RuntimeError("Post-cleanup verification found changed or remaining retired links")
                print(json.dumps({"verified_current": current, "remaining_retired_links": 0}), flush=True)
        finally:
            await client.close()
    finally:
        await database.async_close()
        app_context.unregister_context(DatabaseManager.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the cleanup ledger and detach retired links")
    parser.add_argument("--confirm-current", help="CURRENT Catalog release key from the dry-run")
    parser.add_argument("--confirm-plan", type=Path, help="use the exact plan saved by the dry-run")
    parser.add_argument("--plan-file", type=Path, help="write the exact link list to a new private file")
    arguments = parser.parse_args()
    if arguments.apply and not (arguments.confirm_current and arguments.confirm_plan and arguments.plan_file):
        parser.error("--apply requires --confirm-current, --confirm-plan, and --plan-file")
    asyncio.run(_main(arguments))
