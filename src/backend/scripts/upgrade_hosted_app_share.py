#!/usr/bin/env python3
"""Add app to the existing share action in a persisted F048 Catalog.

Run from src/backend with the live service's config. The default plan and verify
are read-only; apply and resume publish the Catalog, not a new OpenFGA model:
  python scripts/upgrade_hosted_app_share.py plan
  python scripts/upgrade_hosted_app_share.py apply --plan-digest DIGEST --operator-id ID --idempotency-key KEY
  python scripts/upgrade_hosted_app_share.py resume --draft-id ID --operator-id ID --idempotency-key KEY
  python scripts/upgrade_hosted_app_share.py verify
"""

import sys
from pathlib import Path

_BACKEND_ROOT = str(Path(__file__).resolve().parents[1])
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from scripts.upgrade_knowledge_edit_scopes import main as _main  # noqa: E402


def main():
    return _main(hosted_app_share=True, description=__doc__)


if __name__ == "__main__":
    raise SystemExit(main())
