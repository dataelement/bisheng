#!/usr/bin/env python3
"""F006 upgrade backfill: tool and skill usage modes (preview by default).

Moves each tenant's tool usage modes from the workbench "available tools" list onto
the tool groups, clears skills' unused default-checked flag, and writes the personal
switches that keep every existing user's composer as it was before the upgrade. The
API runs the same code in the background at startup; use this CLI for an offline
upgrade (stop the service first), a preview, a manual resume, or a final check.
Re-running is safe: a tenant whose marker ``capability-usage-modes:{id}`` reads
``done`` is not touched.

Run from ``src/backend/`` with the config the service uses:

    export config=config.yaml
    export PYTHONPATH="./"
    python scripts/backfill_capability_usage_modes.py                    # preview, writes nothing
    python scripts/backfill_capability_usage_modes.py --apply            # migrate every tenant
    python scripts/backfill_capability_usage_modes.py --apply --tenant-id 2
    python scripts/backfill_capability_usage_modes.py --verify           # every tenant done?

Exit codes: 0 = done (or preview printed); 2 = some tenant is not done;
3 = the permission runtime is not ready (finish the F048 upgrade, then re-run).
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import os
import sys

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from bisheng.workstation.domain.services import capability_usage_mode_backfill as backfill  # noqa: E402

EXIT_PENDING = 2
EXIT_PERMISSION_NOT_READY = 3


async def run(args: argparse.Namespace) -> int:
    if args.verify:
        result = await backfill.averify(args.tenant_id)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return EXIT_PENDING if result["pending"] else 0
    result = await backfill.abackfill(apply=args.apply, tenant_id=args.tenant_id)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    if not args.apply:
        return 0
    if any(row["state"] == "permission_not_ready" for row in result["rows"]):
        return EXIT_PERMISSION_NOT_READY
    return EXIT_PENDING if result["pending"] else 0


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Write changes. Omit for a preview.")
    mode.add_argument("--verify", action="store_true", help="Check that every tenant's marker is done.")
    parser.add_argument("--tenant-id", type=int, help="Only this tenant.")
    return parser.parse_args(argv)


async def _main(args: argparse.Namespace) -> int:
    from bisheng.api.services.f048_permission_runtime import initialize_f048_worker_runtime
    from bisheng.common.services.config_service import settings
    from bisheng.core.context.manager import close_app_context, initialize_app_context
    from bisheng.permission.application.process_runtime import register_f048_permission_runtime_context

    try:
        # DB, Redis (locks) and the F048 permission runtime (BatchCheck) are all needed.
        await initialize_app_context(settings, instance_role="script")
        register_f048_permission_runtime_context(initialize_f048_worker_runtime)
        return await run(args)
    finally:
        await close_app_context()
        gc.collect()
        await asyncio.sleep(0)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main(parse_args())))
