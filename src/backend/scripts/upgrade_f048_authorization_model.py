#!/usr/bin/env python3
"""Compatibility entry point for the complete authorization-model publisher.

Run from ``src/backend`` with the service's ``config`` value::

    python scripts/upgrade_f048_authorization_model.py plan
    python scripts/upgrade_f048_authorization_model.py apply \
      --confirm-store-id STORE --confirm-target-model-checksum CHECKSUM --operator-id USER_ID
    python scripts/upgrade_f048_authorization_model.py verify

The former in-place SQL upgrade corrupted the CURRENT Catalog checksum and
skipped model tuple publication. All writes now use the existing Catalog
publisher, including its maintenance window, confirmation and recovery checks.
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_ROOT = str(Path(__file__).resolve().parent.parent)
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from scripts import publish_authorization_model_change as publisher  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "plan" and "--apply" in argv:
        print("The plan command is read-only; use the apply subcommand explicitly.", file=sys.stderr)
        return publisher.EXIT_BLOCKED
    command = argv.pop(0) if argv and argv[0] in {"plan", "apply", "verify", "rollback"} else "plan"
    if command == "rollback" or "--allow-live" in argv:
        print(
            "Authorization upgrades require a stopped maintenance window and forward Catalog publication; "
            "in-place rollback and --allow-live are no longer supported.",
            file=sys.stderr,
        )
        return publisher.EXIT_BLOCKED
    mode = {"plan": [], "apply": ["--apply"], "verify": ["--verify"]}[command]
    return publisher.main(mode + argv)


if __name__ == "__main__":
    sys.exit(main())
