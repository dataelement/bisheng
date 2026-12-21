"""UI smoke cases that run in the product (F001 decisions 1 and 12, AC-41..AC-45).

``registry.load_all`` imports every module of this package. Each ``round1_*`` module holds one
acceptance case of round 1 (``e2e`` is its E2E id in docs/deploy-checklist) as a sync Playwright
function ``case(ui)``; ``@ui_check`` registers it as a ``ui`` tier check of the business domain it
exercises, so the report groups it with that domain and never shows how it was checked (AC-46).
CI runs the same functions through ``test/selfcheck/test_ui_cases_ci.py``.
"""

from collections.abc import Callable, Iterable

from bisheng.selfcheck.domain.registry import check

# item id -> case function, for the CI wrapper and the tests.
CASES: dict[str, Callable] = {}


def ui_check(id: str, e2e: str, *, needs: Iterable[str] = (), timeout: float = 180, level: str = "必备", group=None):
    def decorator(case):
        from bisheng.selfcheck.ui_checks.ctx import run_case

        async def run(ctx):
            return await run_case(ctx, id, case, timeout)

        case.item_id, case.e2e = id, e2e
        # Grace on top of the case's own deadline, so the case reports its step before the run gives up.
        check(id, "ui", level=level, group=group, needs=needs, timeout=timeout + 60)(run)
        CASES[id] = case
        return case

    return decorator
