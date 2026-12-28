"""Exercise real fork and Celery signals in isolation from the pytest process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires POSIX fork")
@pytest.mark.parametrize("mode", ["parse", "recycle", "threads", "dead-thread", "rotation"])
def test_worker_runtime(mode):
    result = subprocess.run(
        [sys.executable, "-m", "test.worker.test_prefork_runtime", mode],
        cwd=Path(__file__).resolve().parents[2],
        timeout=20,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def _pool_probe():
    import asyncio

    from bisheng.utils.async_utils import run_async_safe
    from bisheng.worker._asyncio_utils import run_async_task

    async def loop_id():
        return id(asyncio.get_running_loop())

    assert run_async_safe(loop_id()) == run_async_task(loop_id)
    return os.getpid()


def _exercise(mode):
    import asyncio
    import signal
    from types import ModuleType
    from unittest.mock import MagicMock, patch

    from celery import signals
    from celery.concurrency.prefork import TaskPool

    from bisheng.utils.async_utils import run_async_safe

    # Load the actual worker hooks without registering business tasks or contacting services.
    package = ModuleType("bisheng.worker")
    package.__path__ = [str(Path.cwd() / "bisheng" / "worker")]
    sys.modules["bisheng.worker"] = package
    for name in (
        "bisheng.worker.tenant_context",
        "bisheng.bootstrap.approval_scenarios",
        "bisheng.common.services.config_service",
        "bisheng.core.cache.redis_manager",
        "bisheng.core.context",
        "bisheng.core.logger",
    ):
        sys.modules[name] = MagicMock()

    with patch("celery.Celery"):
        from bisheng.worker import _asyncio_utils as worker
        from bisheng.worker import main

    events = []

    async def identify():
        return os.getpid(), asyncio.get_running_loop()

    async def initialize(settings, *, instance_role):
        assert instance_role == "celery"
        events.append(("init", await identify()))

    async def close():
        events.append(("close", await identify()))

    main.initialize_app_context = initialize
    main.close_app_context = close
    main._register_worker_permission_contexts = MagicMock()
    main.worker_alive_beat = lambda *args, **kwargs: None
    instance = MagicMock()
    instance.pool_cls = TaskPool if mode != "threads" else object
    signals.celeryd_after_setup.send(sender="test", instance=instance)
    if mode == "threads":
        identity = worker.run_async_task(identify)
        assert events == [("init", identity)]
        assert run_async_safe(identify()) == identity
        signals.worker_shutting_down.send(sender="test")
        assert events[-1] == ("close", identity)
        return

    # Simulate an import that already used a bridge before the pool forked.
    parent = worker.run_async_task(identify)
    if mode == "rotation":
        from celery import Celery

        app = Celery("probe", broker="memory:", set_as_current=True)
        pool = TaskPool(limit=1, app=app, initargs=(app, "probe"), maxtasksperchild=1)
        pool.start()
        try:
            pids = [pool.apply_async(_pool_probe).get(timeout=5) for _ in range(2)]
            assert len(set(pids)) == 2 and os.getpid() not in pids
        finally:
            pool.terminate()
        return

    pid = os.fork()
    if pid == 0:
        signal.alarm(5)
        signals.worker_process_init.send(sender=None)
        if mode == "dead-thread":
            loop = worker.get_worker_loop()
            loop.call_soon_threadsafe(loop.stop)
            worker._loop_thread.join(timeout=2)
            worker.run_async_task(identify)
            os._exit(3)
        first = run_async_safe(identify()) if mode == "parse" else worker.run_async_task(identify)
        assert first[0] == os.getpid() and first[1] is not parent[1]
        assert run_async_safe(identify()) == worker.run_async_task(identify) == first
        assert events == [("init", first)]
        main._register_worker_permission_contexts.assert_called_once()
        signals.worker_process_shutdown.send(sender=None, pid=os.getpid(), exitcode=0)
        assert events == [("init", first), ("close", first)]
        os._exit(0)

    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    assert code == (1 if mode == "dead-thread" else 0), code
    assert worker.run_async_task(identify) == parent
    signals.worker_shutting_down.send(sender="test")
    assert not events


if __name__ == "__main__":
    _exercise(sys.argv[1])
