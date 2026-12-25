"""Run one self-check run on a worker (F001 design §4.1, decisions 3, 6, 11).

Order: mark stale runs interrupted and sweep leftover data, enable the bot account, run the
checks by dependency (probes up to 8 at a time, smokes one by one, ui checks last and one by
one), run the cleanups, disable the bot, then write the summary. Browser items the page has
not posted by then become ``unchecked``; later posts are rejected.

The bot account and cleanup registry (T011b) are injected, so tests use fakes. Their methods
may be sync or async. ``Cleanup.register`` must be sync: sync checks call it from a thread.
"""

# ruff: noqa: RUF001  # reasons are Chinese text for administrators

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from loguru import logger

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.selfcheck import SelfcheckRunNotFoundError
from bisheng.selfcheck.domain import checklist, registry
from bisheng.selfcheck.domain.models.result import SelfcheckResult, SelfcheckResultDao
from bisheng.selfcheck.domain.models.run import (
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_INTERRUPTED,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    SelfcheckRunDao,
)
from bisheng.selfcheck.domain.registry import CheckSpec, Outcome

RESULT_STATUSES = ("pass", "fail", "ops", "skip", "disabled", "unchecked", "not_run")
# skip: the check cannot run in this deployment for a reason that is not a fault (a ui check that
# would sign the admin out); dependents are skipped too.
CHECK_STATUSES = ("pass", "fail", "ops", "disabled", "skip")
LAYERS = {"probe": "probe", "smoke": "api", "ui": "ui"}
BROWSER_LAYER = "browser"
BROWSER_UNCHECKED_REASON = "自检运行期间没有人打开自检页面，浏览器里的这项检查没有执行"
CANCELLED_REASON = "自检被取消，这一项没有执行"
BOT_TIERS = ("smoke", "ui")
PROBE_CONCURRENCY = 8
HEARTBEAT_INTERVAL = 30.0
STALE_AFTER = timedelta(minutes=5)
CANCEL_KEY = "selfcheck:cancel:{}"


class BotAccountPort(Protocol):
    def acquire(self, run_id: int) -> Any: ...

    def release(self, run_id: int) -> Any: ...


class CleanupPort(Protocol):
    def register(self, run_id: int, kind: str, ref: str, fn: Callable) -> Any: ...

    def run(self, run_id: int) -> Any: ...

    def sweep_stale(self) -> Any: ...


@dataclass
class RunContext:
    """What a check gets: the run, the bot account and a way to register its cleanup."""

    run_id: int
    run_no: str
    bot: Any
    cleanup: CleanupPort
    # Setup guide: trust the worker node names seen by the last full broadcast instead of waiting
    # out a broadcast timeout. A full self-check run keeps the full wait, so it finds new nodes.
    quick: bool = False

    @property
    def prefix(self) -> str:
        return f"selfcheck_{self.run_no}"

    def register_cleanup(self, kind: str, ref: str, fn: Callable) -> None:
        self.cleanup.register(self.run_id, kind, ref, fn)


async def _call(fn, *args):
    value = fn(*args)
    return await value if inspect.isawaitable(value) else value


async def _redis_cancel_requested(run_id: int) -> bool:
    from bisheng.core.cache.redis_manager import get_redis_client

    return bool(await (await get_redis_client()).aget(CANCEL_KEY.format(run_id)))


def _plain(value):
    if is_dataclass(value):
        return asdict(value)
    return value.model_dump() if hasattr(value, "model_dump") else value


def _named(item_id: str) -> str:
    """The checklist title and id of a dependency, so a skip reason says what did not pass."""
    title = checklist.items().get(item_id, {}).get("title")
    return f"「{title}」（{item_id}）" if title else f"「{item_id}」"


def blocked_by(spec: CheckSpec, done: dict, bot_error: str | None = None) -> Outcome | None:
    """The outcome a check gets without running, because a dependency did not pass; else None."""
    for need in spec.needs:
        if need not in done:
            continue
        status, reason = done[need]
        if status in ("fail", "ops"):
            return Outcome("skip", f"它依赖的检查{_named(need)}没有通过，这一项跳过")
        if status == "skip":
            return Outcome("skip", reason)
        if status == "disabled":
            return Outcome("disabled", f"它依赖的检查{_named(need)}未启用，这一项也不检查")
        if status == "not_run":
            return Outcome("not_run", reason)
    if bot_error and spec.tier in BOT_TIERS:
        return Outcome("skip", bot_error)
    return None


async def call_check(ctx, spec: CheckSpec, timeout: float | None = None) -> Outcome:
    """Run one check with a timeout (default ``spec.timeout``); an error or invalid status becomes ``fail``."""
    limit = spec.timeout if timeout is None else timeout
    try:
        async with asyncio.timeout(limit) as deadline:
            if inspect.iscoroutinefunction(spec.fn):
                outcome = await spec.fn(ctx)
            else:
                # shortcut: a timed-out sync check keeps its thread until it returns; make slow checks async.
                outcome = await asyncio.to_thread(spec.fn, ctx)
        outcome = outcome or Outcome()
        if outcome.status not in CHECK_STATUSES:
            outcome = Outcome("fail", f"检查程序返回了无法识别的结果 {outcome.status}，按失败处理")
    except TimeoutError as e:
        if not deadline.expired():
            outcome = Outcome("fail", "检查过程中有一步等待超时" + (f"（{e}）" if str(e) else ""))
        else:
            outcome = Outcome("fail", f"超过 {limit:g} 秒还没有完成，这一项按超时处理")
    except Exception as e:
        logger.opt(exception=True).warning("[selfcheck run={}] check {} raised", ctx.run_id, spec.id)
        outcome = Outcome("fail", f"检查程序出错，没有得出结论（{type(e).__name__}: {e}）")
    return outcome


class RunExecutor:
    def __init__(
        self,
        bot_account: BotAccountPort,
        cleanup: CleanupPort,
        *,
        checks: Mapping[str, CheckSpec] | None = None,
        cancel_requested: Callable[[int], Awaitable[bool]] = _redis_cancel_requested,
        probe_concurrency: int = PROBE_CONCURRENCY,
        heartbeat_interval: float = HEARTBEAT_INTERVAL,
        stale_after: timedelta = STALE_AFTER,
    ):
        self._bot = bot_account
        self._cleanup = cleanup
        self._checks = checks
        self._cancel_requested = cancel_requested
        self._probe_concurrency = probe_concurrency
        self._heartbeat_interval = heartbeat_interval
        self._stale_after = stale_after
        self._running: set[str] = set()

    # ---- public API -------------------------------------------------------

    async def run(self, run_id: int, item_ids: Iterable[str], browser_items: Iterable[str] = ()) -> dict:
        """Execute ``item_ids`` (registered checks) for an existing ``running`` row; return the summary."""
        run = await SelfcheckRunDao.aget(run_id)
        if run is None:
            raise SelfcheckRunNotFoundError()
        specs = [self._checks[i] if self._checks is not None else registry.get_check(i) for i in item_ids]
        run_ended = asyncio.Event()
        heartbeat = asyncio.create_task(self._heartbeat(run_id, run_ended))
        status, error, retained = RUN_FAILED, None, []
        try:
            await self.sweep_stale_runs(exclude_run_id=run_id)
            await _call(self._cleanup.sweep_stale)
            ctx = RunContext(run_id, run.run_no, None, self._cleanup)
            bot_error = None
            try:
                ctx.bot = await _call(self._bot.acquire, run_id)
            except BaseErrorCode as e:
                bot_error = f"这一项要用自检账号，但自检账号不可用（错误码 {e.code}: {e.message}）"
                logger.warning("[selfcheck run={}] bot account unavailable: {}", run_id, bot_error)
            cancelled = await self._execute(ctx, specs, bot_error)
            status = RUN_CANCELLED if cancelled else RUN_SUCCEEDED
        except Exception as e:
            error = f"自检程序出错（{type(e).__name__}: {e}）"
            logger.exception("[selfcheck run={}] run aborted", run_id)
            raise
        finally:
            # Clean up on every path, before the bot is disabled; a cleanup error must not hide the original one.
            try:
                retained = await _call(self._cleanup.run, run_id) or []
            except Exception as e:
                logger.exception("[selfcheck run={}] cleanup failed", run_id)
                status, error = RUN_FAILED, error or f"清理自检临时数据时出错（{type(e).__name__}: {e}）"
            # Not cancel(): cancelling a database write can surface as a driver error, and the loop would go on.
            run_ended.set()
            await heartbeat
            try:
                retained = [*retained, *(await _call(self._bot.release, run_id) or [])]
            except Exception as e:
                # The bot may stay enabled; record it on the run instead of hiding it.
                logger.exception("[selfcheck run={}] releasing the bot account failed", run_id)
                status, error = (
                    RUN_FAILED,
                    error or f"停用自检账号时出错（{type(e).__name__}: {e}），请在「用户管理」里手动停用它",
                )
            summary = await self._finish(run_id, status, browser_items, retained, error)
        return summary

    async def sweep_stale_runs(self, exclude_run_id: int | None = None) -> list[int]:
        """Mark ``running`` runs whose heartbeat is older than 5 minutes as interrupted; return their ids."""
        cutoff = datetime.now() - self._stale_after
        # shortcut: a run that never heartbeated is judged by create_time (DB clock); set heartbeat_at on create.
        stale = [
            run.id
            for run in await SelfcheckRunDao.alist_running()
            if run.id != exclude_run_id and (run.heartbeat_at or run.create_time) < cutoff
        ]
        for run_id in stale:
            await SelfcheckRunDao.aupdate_fields(run_id, status=RUN_INTERRUPTED, finish_time=datetime.now())
            logger.warning("[selfcheck run={}] heartbeat stale, marked interrupted", run_id)
        return stale

    @staticmethod
    async def request_cancel(run_id: int) -> None:
        """Ask the worker running ``run_id`` to stop before its next item (any node can call this)."""
        from bisheng.core.cache.redis_manager import get_redis_client

        await (await get_redis_client()).aset(CANCEL_KEY.format(run_id), 1, expiration=86400)

    @staticmethod
    async def record_browser_result(run_id: int, item_id: str, status: str, reason: str | None = None) -> bool:
        """Store one browser check result. False once the run has finished or the item already has a result."""
        if status not in ("pass", "fail"):
            raise ValueError(f"browser result status must be pass or fail, got {status}")
        run = await SelfcheckRunDao.aget(run_id)
        if run is None:
            raise SelfcheckRunNotFoundError()
        if run.status != RUN_RUNNING:
            return False
        if any(row.item_id == item_id for row in await SelfcheckResultDao.alist_by_run(run_id)):
            return False
        await SelfcheckResultDao.aadd(
            SelfcheckResult(run_id=run_id, item_id=item_id, layer=BROWSER_LAYER, status=status, reason=reason)
        )
        return True

    # ---- scheduling -------------------------------------------------------

    async def _execute(self, ctx: RunContext, specs: list[CheckSpec], bot_error: str | None) -> bool:
        """Run every spec once; return True if the run was cancelled."""
        pending = {spec.id: spec for spec in specs}
        in_run = set(pending)
        done: dict[str, tuple[str, str | None]] = {}
        semaphore = asyncio.Semaphore(self._probe_concurrency)

        while pending:
            if await self._cancel_requested(ctx.run_id):
                for spec in list(pending.values()):
                    await self._save(ctx.run_id, spec, Outcome("not_run", CANCELLED_REASON), done)
                return True
            ready = [s for s in pending.values() if all(n not in in_run or n in done for n in s.needs)]
            if not ready:
                for spec in list(pending.values()):
                    reason = "检查项之间的依赖形成了循环，排不出先后顺序，这一项没有执行"
                    await self._save(ctx.run_id, spec, Outcome("skip", reason), done)
                break
            blocked = [(s, o) for s in ready if (o := self._blocked(s, done, bot_error))]
            for spec, outcome in blocked:
                pending.pop(spec.id)
                await self._save(ctx.run_id, spec, outcome, done)
            if blocked:
                continue

            probes = [s for s in ready if s.tier == "probe"]
            if probes:
                for spec in probes:
                    pending.pop(spec.id)
                await asyncio.gather(*(self._run_probe(ctx, spec, semaphore, done) for spec in probes))
                continue
            # Smokes before ui; both one at a time.
            spec = min(ready, key=lambda s: s.tier == "ui")
            pending.pop(spec.id)
            await self._run_one(ctx, spec, done)
        return False

    _blocked = staticmethod(blocked_by)

    async def _run_probe(self, ctx, spec, semaphore, done) -> None:
        async with semaphore:
            if await self._cancel_requested(ctx.run_id):
                await self._save(ctx.run_id, spec, Outcome("not_run", CANCELLED_REASON), done)
                return
            await self._run_one(ctx, spec, done)

    async def _run_one(self, ctx: RunContext, spec: CheckSpec, done: dict) -> None:
        self._running.add(spec.id)
        await self._progress(ctx.run_id)
        started = time.monotonic()
        try:
            outcome = await call_check(ctx, spec)
        finally:
            self._running.discard(spec.id)
        await self._save(ctx.run_id, spec, outcome, done, int((time.monotonic() - started) * 1000))

    # ---- persistence ------------------------------------------------------

    async def _save(self, run_id, spec, outcome: Outcome, done: dict, duration_ms: int | None = None) -> None:
        done[spec.id] = (outcome.status, outcome.reason)
        await SelfcheckResultDao.aadd(
            SelfcheckResult(
                run_id=run_id,
                item_id=spec.id,
                layer=LAYERS[spec.tier],
                status=outcome.status,
                duration_ms=duration_ms,
                reason=outcome.reason,
                failed_step=outcome.failed_step,
                screenshot_key=outcome.screenshot_key,
                node=outcome.node,
            )
        )

    async def _progress(self, run_id: int) -> None:
        await SelfcheckRunDao.aupdate_fields(run_id, summary={"running": sorted(self._running)})

    async def _heartbeat(self, run_id: int, run_ended: asyncio.Event) -> None:
        while not run_ended.is_set():
            try:
                await SelfcheckRunDao.aupdate_fields(run_id, heartbeat_at=datetime.now())
            except Exception:
                # A missed beat is retried next tick; five missed minutes is what marks the run interrupted.
                logger.exception("[selfcheck run={}] heartbeat write failed", run_id)
            with suppress(TimeoutError):
                await asyncio.wait_for(run_ended.wait(), self._heartbeat_interval)

    async def _finish(self, run_id, status, browser_items, retained, error) -> dict:
        # Final status first: from here record_browser_result rejects posts.
        await SelfcheckRunDao.aupdate_fields(run_id, status=status, finish_time=datetime.now())
        rows = await SelfcheckResultDao.alist_by_run(run_id)
        recorded = {row.item_id for row in rows}
        for item_id in dict.fromkeys(browser_items):
            if item_id not in recorded:
                rows.append(
                    await SelfcheckResultDao.aadd(
                        SelfcheckResult(
                            run_id=run_id,
                            item_id=item_id,
                            layer=BROWSER_LAYER,
                            status="unchecked",
                            reason=BROWSER_UNCHECKED_REASON,
                        )
                    )
                )
        counts = dict.fromkeys(RESULT_STATUSES, 0)
        for row in rows:
            counts[row.status] += 1
        summary = {
            "total": len(rows),
            "counts": counts,
            "running": [],
            "retained": [_plain(item) for item in retained],
            "error": error,
        }
        await SelfcheckRunDao.aupdate_fields(run_id, summary=summary)
        logger.info("[selfcheck run={}] finished {} {}", run_id, status, counts)
        return summary
