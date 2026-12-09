"""Check registry vs checklist, both directions (F001 T008, design decision 2, AC-38).

Browser items are run by the frontend and ops items need a human, so neither is registered.

Wave 3 (T014-T021) registers the checks one domain at a time. Domains still in
``PENDING_DOMAINS`` may miss required items: the test then xfails and lists the missing ids.
A domain not in the set must be complete, and a fully registered domain must leave the set,
so the guard tightens as Wave 3 lands instead of hiding gaps behind a blanket xfail.
"""

import json
import re
from pathlib import Path

import pytest

from bisheng.selfcheck.domain import registry

CHECKLIST_DIR = Path(__file__).resolve().parents[4] / "docs" / "deploy-checklist" / "v3.2.0"
REGISTERED_TIERS = {"probe", "smoke", "ui"}
# Remove a prefix when its Wave 3 domain task (T014-T020) registers all of its required items.
PENDING_DOMAINS = {"INF", "IAM", "MDL", "KB", "APP", "WS", "OPN"}


def _items() -> dict[str, dict]:
    data = json.loads((CHECKLIST_DIR / "checks.json").read_text(encoding="utf-8"))
    return {item["id"]: item for item in data["items"]}


def _registered() -> dict[str, registry.CheckSpec]:
    registry.load_all()
    return {spec.id: spec for spec in registry.all_checks()}


def test_every_registered_check_is_in_the_checklist():
    items = _items()
    for check_id, spec in _registered().items():
        assert check_id in items, f"{check_id} is registered but missing from checks.json"
        item = items[check_id]
        assert item["tier"] in REGISTERED_TIERS, f"{check_id} has tier {item['tier']}, which is not registered"
        assert (spec.tier, spec.level, spec.group) == (item["tier"], item["level"], item["group"]), (
            f"{check_id}: registry and checks.json disagree on tier/level/group"
        )


def test_registered_needs_match_the_checklist():
    """The executor reads ``needs`` from the decorators; checks.json documents the same order of checks."""
    items = _items()
    for check_id, spec in _registered().items():
        assert sorted(spec.needs) == sorted(items[check_id]["needs"]), f"{check_id}: needs differ"
        unknown = [need for need in spec.needs if need not in items]
        assert not unknown, f"{check_id} needs unknown ids {unknown}"


def test_every_required_item_is_registered():
    registered = _registered()
    required = sorted(
        item_id for item_id, item in _items().items() if item["level"] == "必备" and item["tier"] in REGISTERED_TIERS
    )
    missing = [item_id for item_id in required if item_id not in registered]

    unexpected = [item_id for item_id in missing if item_id.split("-")[0] not in PENDING_DOMAINS]
    assert not unexpected, f"required items not registered: {unexpected}"
    finished = sorted(
        prefix for prefix in PENDING_DOMAINS if not any(item_id.startswith(f"{prefix}-") for item_id in missing)
    )
    assert not finished, f"all required items registered; remove {finished} from PENDING_DOMAINS"
    if missing:
        pytest.xfail(f"{len(missing)} required items wait for Wave 3: {', '.join(missing)}")


def test_every_item_links_an_e2e_case():
    e2e = json.loads((CHECKLIST_DIR / "e2e.json").read_text(encoding="utf-8"))
    case_ids = {case["id"] for case in e2e["cases"]}
    for item_id, item in _items().items():
        assert item["cases"], f"{item_id} links no E2E case"
        for case in item["cases"]:
            assert re.fullmatch(r"E2E-\d{3}", case) and case in case_ids, f"{item_id} links unknown case {case}"
