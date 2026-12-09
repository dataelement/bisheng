"""Run registered self-check probes inline for the setup guide (F001 AC-08, AC-14).

No ``selfcheck_run`` row, no bot account, no data writes: only read-only probes are run, with
the same ``RunContext`` and ``Outcome`` types the run executor uses. Cleanup registrations are
ignored, so a probe that writes data must not be selected here.
"""

import asyncio
import inspect
from collections.abc import Mapping

from bisheng.core.context.tenant import DEFAULT_TENANT_ID, tenant_execution_scope
from bisheng.selfcheck.domain import checklist, registry
from bisheng.selfcheck.domain.registry import CheckSpec, Outcome
from bisheng.selfcheck.domain.services.run_executor import CHECK_STATUSES, RunContext, RunExecutor
from bisheng.selfcheck.domain.services.run_service import mask

INFRA_DOMAIN = "基础设施与部署"
REQUIRED = "必备"
CONCURRENCY = 8
MAX_SECONDS = 20
# Required probes that do not fit an inline run, with the reason.
EXCLUDED = {"OPN-001": "读取发起这次自检的管理员, 需要一条自检运行记录"}
# Capability checks the guide runs after saving a step-7 setting (AC-14).
CAPABILITY_ITEMS = {"office": ["INF-036"], "information": ["WS-006"]}


class _NoCleanup:
    def register(self, run_id, kind, ref, fn) -> None:
        return None


def select_env_items(items: Mapping[str, dict], registered: set[str]) -> list[str]:
    """Required probes of the infrastructure domain, plus required probes with an ops key elsewhere."""
    return [
        item["id"]
        for item in items.values()
        if item["level"] == REQUIRED
        and item["tier"] == "probe"
        and (item["domain"] == INFRA_DOMAIN or item.get("ops_key"))
        and (item.get("est_seconds") or 0) <= MAX_SECONDS
        and item["id"] not in EXCLUDED
        and item["id"] in registered
    ]


def env_item_ids() -> list[str]:
    registry.load_all()
    return select_env_items(checklist.items(), {spec.id for spec in registry.all_checks()})


async def _run_one(ctx: RunContext, spec: CheckSpec) -> Outcome:
    limit = min(spec.timeout, MAX_SECONDS)
    try:
        async with asyncio.timeout(limit) as deadline:
            if inspect.iscoroutinefunction(spec.fn):
                outcome = await spec.fn(ctx)
            else:
                outcome = await asyncio.to_thread(spec.fn, ctx)
        outcome = outcome or Outcome()
        if outcome.status not in CHECK_STATUSES:
            outcome = Outcome("fail", f"检查项返回了无效状态 {outcome.status}")
    except TimeoutError as e:
        expired = deadline.expired()
        outcome = Outcome("fail", f"超时: 超过 {limit:g} 秒未完成" if expired else f"{type(e).__name__}: {e}")
    except Exception as e:
        outcome = Outcome("fail", f"{type(e).__name__}: {e}")
    return outcome


async def run_checks(
    ids: list[str], *, specs: Mapping[str, CheckSpec] | None = None, items: Mapping[str, dict] | None = None
) -> list[dict]:
    """Run ``ids`` by dependency, at most 8 at a time; return one row per id in the given order."""
    if specs is None:
        registry.load_all()
        specs = {i: registry.get_check(i) for i in ids}
    items = items if items is not None else checklist.items()
    ctx = RunContext(0, "onboarding", None, _NoCleanup())
    pending = {i: specs[i] for i in ids}
    in_set = set(ids)
    done: dict[str, tuple[str, str | None]] = {}
    outcomes: dict[str, Outcome] = {}
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def one(spec: CheckSpec) -> None:
        # Same dependency rule as a full run; a dependency outside this set is ignored.
        outcome = RunExecutor._blocked(spec, done, None)
        if outcome is None:
            async with semaphore:
                outcome = await _run_one(ctx, spec)
        outcomes[spec.id] = outcome
        done[spec.id] = (outcome.status, outcome.reason)

    with tenant_execution_scope(DEFAULT_TENANT_ID):
        while pending:
            ready = [s for s in pending.values() if all(n not in in_set or n in done for n in s.needs)]
            if not ready:
                for spec in pending.values():
                    outcomes[spec.id] = Outcome("skip", "检查项之间的依赖成环")
                break
            for spec in ready:
                pending.pop(spec.id)
            await asyncio.gather(*(one(spec) for spec in ready))

    rows = []
    for item_id in ids:
        item, outcome = items.get(item_id, {}), outcomes[item_id]
        rows.append(
            {
                "id": item_id,
                "title": item.get("title") or item_id,
                "status": outcome.status,
                "reason": mask(outcome.reason),
                "fix_hint": item.get("fix_hint"),
                "ops_key": item.get("ops_key"),
            }
        )
    return rows
