from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

MIN_RUNTIME_S = 10
MAX_RUNTIME_S = 3600
DEFAULT_RUNTIME_S = 1800


def valid_runtime_limit(value: object) -> bool:
    return type(value) is int and MIN_RUNTIME_S <= value <= MAX_RUNTIME_S


def runtime_limit(extra: dict) -> int:
    value = extra.get("max_runtime_s")
    return value if valid_runtime_limit(value) else DEFAULT_RUNTIME_S


class ScriptBudget:
    def __init__(self, seconds: float):
        self.seconds = seconds
        self.remaining = seconds


script_budget: ContextVar[ScriptBudget | None] = ContextVar("script_budget", default=None)


def record_script_duration(seconds: float) -> None:
    budget = script_budget.get()
    if budget is not None:
        budget.remaining -= seconds


@contextmanager
def measure_script() -> Iterator[None]:
    started = monotonic()
    try:
        yield
    finally:
        record_script_duration(monotonic() - started)
