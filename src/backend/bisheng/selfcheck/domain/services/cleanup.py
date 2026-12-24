"""Cleanup registry for the temporary data of a self-check run (F001 decision 11, AC-27..AC-29).

All functions are async. A cleanup function takes no arguments and returns ``None``
when the data is gone, or a reason string when the data stays by design (for
example a soft-deleted service account). Exceptions become ``Retained`` entries.
"""

import re
from collections.abc import Awaitable, Callable
from typing import TypedDict

from loguru import logger

from bisheng.selfcheck.domain.models.run import RUN_NO_PATTERN, SelfcheckRunDao

# Use PREFIX only to narrow a search; decide what to delete with is_run_name.
PREFIX = "selfcheck_"
_RUN_NAME = re.compile(rf"{PREFIX}{RUN_NO_PATTERN}")


class Retained(TypedDict):
    """One item the run could not delete; stored as-is in the run's ``summary["retained"]`` (AC-29)."""

    kind: str
    ref: str
    reason: str


CleanupFn = Callable[[], Awaitable[str | None]]
SweepFn = Callable[[], Awaitable[list[Retained]]]


def _failure(exc: Exception) -> str:
    return f"删除失败（{type(exc).__name__}: {str(exc)[:200]}）"  # noqa: RUF001


async def running_prefixes() -> set[str]:
    """Prefixes of the runs still running; a sweeper must keep their data."""
    return {f"{PREFIX}{run.run_no}" for run in await SelfcheckRunDao.alist_running()}


def is_run_name(name: str | None) -> bool:
    """True if ``name`` starts with a run prefix ``selfcheck_<run_no>`` (AC-27).

    A user may name their own data ``selfcheck_...``; the run_no format keeps it out of the sweeps.
    """
    return bool(name) and _RUN_NAME.match(name) is not None


def stale(name: str, keep: set[str]) -> bool:
    """True for a run-prefixed name that no running run owns."""
    return is_run_name(name) and not any(name.startswith(prefix) for prefix in keep)


class Cleanup:
    # shortcut: per-process registry; a run executes inside one Celery task, and data left
    # by a dead worker is removed by sweep_stale at the next run start (AC-28).
    _entries: dict[int, list[tuple[str, str, CleanupFn]]] = {}
    # Each check domain registers one sweeper that deletes its own `selfcheck_` leftovers.
    _sweepers: dict[str, SweepFn] = {}

    @classmethod
    async def prefix(cls, run_id: int) -> str:
        """Name prefix of every temporary object of this run: ``selfcheck_<run_no>`` (AC-27)."""
        run = await SelfcheckRunDao.aget(run_id)
        return f"{PREFIX}{run.run_no}"

    @classmethod
    def register(cls, run_id: int, kind: str, ref: str, fn: CleanupFn) -> None:
        cls._entries.setdefault(run_id, []).append((kind, ref, fn))

    @classmethod
    async def run(cls, run_id: int) -> list[Retained]:
        """Run the cleanups of one run in reverse registration order. Never raises."""
        retained: list[Retained] = []
        for kind, ref, fn in reversed(cls._entries.pop(run_id, [])):
            try:
                reason = await fn()
            except Exception as exc:
                logger.opt(exception=True).warning(
                    "[selfcheck run={}] cleanup failed kind={} ref={}", run_id, kind, ref
                )
                reason = _failure(exc)
            if reason:
                retained.append(Retained(kind=kind, ref=ref, reason=reason))
        return retained

    @classmethod
    def add_sweeper(cls, kind: str, fn: SweepFn) -> None:
        cls._sweepers[kind] = fn

    @classmethod
    async def sweep_stale(cls) -> list[Retained]:
        """Delete `selfcheck_` data left by earlier runs; call at run start (AC-28). Never raises."""
        retained: list[Retained] = []
        for kind, fn in list(cls._sweepers.items()):
            try:
                retained.extend(await fn())
            except Exception as exc:
                logger.opt(exception=True).warning("[selfcheck] sweep of stale {} data failed", kind)
                retained.append(Retained(kind=kind, ref=f"{PREFIX}*", reason=_failure(exc)))
        return retained
