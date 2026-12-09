"""The check-item checklist the backend reads at runtime (F001 design decision 2).

``bisheng/selfcheck/checks.json`` is a copy of ``docs/deploy-checklist/<version>/checks.json``:
the backend image is built from ``src/backend/`` only, so ``docs/`` is not in it.
``test/selfcheck/test_runs_api.py`` fails when the two copies differ.
"""

import json
from functools import cache
from pathlib import Path

CHECKLIST_PATH = Path(__file__).resolve().parents[1] / "checks.json"
REQUIRED = "必备"
BROWSER_TIER = "browser"
OPS_TIER = "ops"


@cache
def _load() -> dict:
    return json.loads(CHECKLIST_PATH.read_text(encoding="utf-8"))


def items() -> dict[str, dict]:
    """All items by id, in checklist order."""
    return {item["id"]: item for item in _load()["items"]}


def groups() -> list[dict]:
    return _load()["groups"]


def group_keys() -> set[str]:
    return {group["key"] for group in groups()}


def in_scope(group_keys: list[str]) -> list[dict]:
    """Required items plus the items of the selected optional groups, in checklist order."""
    selected = set(group_keys)
    return [item for item in items().values() if item["level"] == REQUIRED or item["group"] in selected]


def runnable(item: dict) -> bool:
    """Ops items need a person on the host; every other item runs in the product."""
    return item["tier"] != OPS_TIER
