#!/usr/bin/env python3
"""Audit or repair missing F048 projections for canonical system resources.

The default is dry-run. Apply creates missing preset-tool projections through
the F048 facade. Existing CURRENT resources retain their grants, including
revoked all-member access. Preset dashboards are user-owned examples and are deliberately
outside this system-resource reconciler.

``--resource-type`` selects what to reconcile (default: preset tools). F022
upgrades backfill historical system imports, including deleted records, as
system-owned and visible to all members. Employee imports and cloud workbenches
keep their own authorization. Run after the
authorization model is published and before the services start::

    PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_system_owned_resources.py \
      --resource-type dsh_market_plugin --resource-type dsh_market_workbench

Run from ``src/backend`` with the live config:

    PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_system_owned_resources.py
    PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_system_owned_resources.py \
      --apply --confirm-store-id <store-id> --operator-id <user-id>

Add ``--verify`` with the same resource types after applying. Verification is
read-only and exits with code 3 if any resource is missing or not CURRENT.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import traceback
from dataclasses import asdict

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from bisheng.api.services.f048_system_resource_bootstrap import (  # noqa: E402
    load_market_system_owned_inventory,
    load_system_owned_resource_inventory,
)
from bisheng.common.services.config_service import settings  # noqa: E402
from bisheng.core.context.manager import (  # noqa: E402
    app_context,
    close_app_context,
    initialize_app_context,
)
from bisheng.permission.application.runtime import build_f048_permission_runtime  # noqa: E402
from bisheng.permission.application.system_resource_reconcile import (  # noqa: E402
    SystemOwnedReconcileReport,
    inspect_system_owned_resources,
    reconcile_system_owned_resources,
)

RESOURCE_TYPES = ("tool", "dsh_market_plugin", "dsh_market_workbench")
EXIT_OK = 0
EXIT_BLOCKED = 3
EXIT_RUNTIME_ERROR = 4


class SystemResourceReconcileBlockedError(RuntimeError):
    """A business predicate or operator confirmation blocked reconciliation."""


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("value must be a positive integer")
    return parsed


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Apply the audited repair")
    mode.add_argument("--verify", action="store_true", help="Read-only check; fail unless every resource is CURRENT")
    parser.add_argument(
        "--confirm-store-id",
        default=None,
        help="Required with --apply and must equal the live OpenFGA Store ID",
    )
    parser.add_argument(
        "--operator-id",
        type=_positive_int,
        default=1,
        help="Positive audit operator ID recorded in projection operations (default: 1)",
    )
    parser.add_argument(
        "--resource-type",
        dest="resource_types",
        action="append",
        choices=RESOURCE_TYPES,
        help="Resource type to reconcile; repeat for several (default: tool)",
    )
    args = parser.parse_args(argv)
    args.resource_types = list(dict.fromkeys(args.resource_types or ["tool"]))
    if args.apply and not args.confirm_store_id:
        parser.error("--apply requires --confirm-store-id")
    return args


async def run(args: argparse.Namespace) -> int:
    await initialize_app_context(settings, instance_role="script")
    manager = app_context.get_context("openfga")
    client = await manager.async_get_instance()
    if args.apply and args.confirm_store_id != client.store_id:
        raise SystemResourceReconcileBlockedError(
            f"Store confirmation mismatch: live={client.store_id} provided={args.confirm_store_id}"
        )
    components = await build_f048_permission_runtime(client)
    await components.marker.wait_until_ready(
        timeout_seconds=float(settings.openfga.recent_consistency_window_seconds) + 5.0,
    )
    resources, invalid = (), ()
    if "tool" in args.resource_types:
        inventory = await load_system_owned_resource_inventory()
        resources, invalid = inventory.resources, inventory.invalid
    market_types = tuple(resource_type for resource_type in args.resource_types if resource_type != "tool")
    if market_types:
        resources = (*resources, *await load_market_system_owned_inventory(market_types))
    if invalid:
        details = ", ".join(f"{item.object_key} ({item.reason})" for item in invalid)
        if args.apply:
            raise SystemResourceReconcileBlockedError(f"Invalid system-owned resources: {details}")
    if args.verify:
        states = await inspect_system_owned_resources(resources)
        report = SystemOwnedReconcileReport("verify", states, states)
    else:
        report = await reconcile_system_owned_resources(
            components.facade,
            resources,
            apply=args.apply,
            operator_id=args.operator_id,
        )
    verified = not invalid and all(item.state == "CURRENT" for item in report.after)
    payload = {
        "mode": report.mode,
        "store_id": client.store_id,
        "model_id": client.model_id,
        "selected_resource_types": args.resource_types,
        "resource_count": len(resources),
        "missing_count": report.missing_count,
        "blocked_count": report.blocked_count,
        "current_count": report.current_count,
        "verified": verified,
        "remaining_missing_count": sum(item.state == "MISSING" for item in report.after),
        "remaining_blocked_count": sum(item.state == "NON_CURRENT" for item in report.after),
        "invalid": [asdict(item) for item in invalid],
        "before": [asdict(item) for item in report.before],
        "after": [asdict(item) for item in report.after],
    }
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return EXIT_BLOCKED if invalid or (args.verify and not verified) else EXIT_OK


async def _main(args: argparse.Namespace) -> int:
    try:
        return await run(args)
    except SystemResourceReconcileBlockedError as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
        return EXIT_BLOCKED
    except Exception as exc:
        traceback.print_exc()
        print(json.dumps({"status": "ERROR", "error": str(exc)}, ensure_ascii=False))
        return EXIT_RUNTIME_ERROR
    finally:
        await close_app_context()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main(parse_args())))
