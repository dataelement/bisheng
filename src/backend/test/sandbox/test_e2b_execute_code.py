"""E2B execute_code is code-only: no workspace copy-in and no file harvest."""

from threading import Event
from types import SimpleNamespace

import pytest

from bisheng.common.errcode.sandbox import SandboxExecTimeoutError
from bisheng_langchain.gpts.tools.code_interpreter import e2b_executor
from bisheng_langchain.gpts.tools.code_interpreter.e2b_executor import E2bCodeExecutor


def _executor(sandbox) -> E2bCodeExecutor:
    executor = E2bCodeExecutor(minio={}, api_key="fixture")
    executor.sandbox = sandbox
    executor.keep_sandbox = False
    executor.minio = {}
    return executor


def test_execute_code_returns_stdout_and_does_not_copy_workspace():
    calls: list[str] = []

    class _Sandbox:
        def run_code(self, code, timeout=None):
            calls.append(code)
            return SimpleNamespace(logs=SimpleNamespace(stdout=["hello\n"], stderr=["warn"]), error=None)

        def kill(self):
            calls.append("kill")

    executor = _executor(_Sandbox())
    executor._copy_in = lambda *_a, **_k: calls.append("copy_in")
    executor._copy_out = lambda *_a, **_k: calls.append("copy_out")
    exitcode, logs, stderr = executor.execute_code(code="print(1)", lang="python", work_dir="/app")
    assert exitcode == 0
    assert logs == "hello\n"
    assert stderr == "warn"
    assert calls == ["print(1)", "kill"]


def test_execute_code_failure_puts_the_error_in_logs():
    class _Sandbox:
        def run_code(self, code, timeout=None):
            return SimpleNamespace(
                logs=SimpleNamespace(stdout=["partial"], stderr=[]),
                error=SimpleNamespace(name="ValueError", value="bad", traceback="tb"),
            )

        def kill(self):
            return None

    executor = _executor(_Sandbox())
    exitcode, logs, stderr = executor.execute_code(code="raise ValueError('bad')")
    assert exitcode == 1
    assert stderr == ""
    assert "ValueError" in logs
    assert "bad" in logs
    assert "partial" not in logs


def test_wall_clock_timeout_destroys_sandbox_and_rebuilds_on_next_call(monkeypatch):
    sandboxes = []

    class Sandbox:
        def __init__(self, **kwargs):
            self.files = SimpleNamespace(make_dir=lambda _: None)
            self.killed = Event()
            self.lifetime = kwargs["timeout"]
            sandboxes.append(self)

        def run_code(self, code, **kwargs):
            if code == "slow":
                self.killed.wait(1)
            return SimpleNamespace(logs=SimpleNamespace(stdout=["done"], stderr=[]), error=None)

        def kill(self, **kwargs):
            self.killed.set()

    monkeypatch.setattr(e2b_executor, "Sandbox", Sandbox)
    executor = E2bCodeExecutor(minio={}, api_key="fixture", max_runtime_s=10, keep_sandbox=True)
    with pytest.raises(SandboxExecTimeoutError, match="No files"):
        executor.execute_code("slow", timeout=0.02)
    assert sandboxes[0].killed.is_set()
    assert sandboxes[0].lifetime > 10
    assert executor.sandbox is None
    assert executor.execute_code("fast", timeout=1) == (0, "done", "")
    assert len(sandboxes) == 2
    executor.close()


def test_traffic_token_sandbox_attaches_header_when_present():
    sbx = object.__new__(e2b_executor._TrafficTokenSandbox)
    sbx._transport = None
    sbx._traffic_access_token = "tok-123"
    assert sbx._client.headers.get("e2b-traffic-access-token") == "tok-123"

    sbx._traffic_access_token = None
    assert "e2b-traffic-access-token" not in sbx._client.headers
