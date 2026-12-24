"""Check item registry (F001 design decision 2).

Each check is a function decorated with ``@check``. It receives a ``RunContext`` and either
returns ``None`` (pass), returns an ``Outcome`` (fail / ops / disabled / pass with detail),
or raises (fail). Ids and tiers match ``docs/deploy-checklist/<version>/checks.json``;
``test/selfcheck/test_registry_matches_checklist.py`` keeps the two in sync.
"""

import importlib
import importlib.util
import pkgutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

# Browser items are run by the frontend and ops items need a human, so neither registers.
TIERS = ("probe", "smoke", "ui")
CHECK_PACKAGES = ("bisheng.selfcheck.domain.checks", "bisheng.selfcheck.ui_checks")


@dataclass(frozen=True)
class CheckSpec:
    id: str
    tier: str
    level: str
    group: str | None
    needs: tuple[str, ...]
    timeout: float
    fn: Callable[[Any], Any]


@dataclass
class Outcome:
    status: str = "pass"  # pass / fail / ops / disabled / skip
    reason: str | None = None
    failed_step: str | None = None
    node: str | None = None
    screenshot_key: str | None = None


_REGISTRY: dict[str, CheckSpec] = {}


def check(
    id: str,
    tier: str,
    level: str = "必备",
    group: str | None = None,
    needs: Iterable[str] = (),
    timeout: float = 30,
):
    if tier not in TIERS:
        raise ValueError(f"check {id}: tier must be one of {TIERS}, got {tier}")

    def decorator(fn):
        if id in _REGISTRY:
            raise ValueError(f"check {id} is already registered")
        _REGISTRY[id] = CheckSpec(id, tier, level, group, tuple(needs), timeout, fn)
        return fn

    return decorator


def get_check(check_id: str) -> CheckSpec:
    return _REGISTRY[check_id]


def all_checks() -> list[CheckSpec]:
    return list(_REGISTRY.values())


def load_all() -> None:
    """Import every check module so their decorators run; packages that do not exist yet are skipped."""
    for package in CHECK_PACKAGES:
        if importlib.util.find_spec(package) is None:
            continue
        module = importlib.import_module(package)
        for info in pkgutil.iter_modules(module.__path__):
            importlib.import_module(f"{package}.{info.name}")
