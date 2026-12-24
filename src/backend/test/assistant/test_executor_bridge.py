"""All executor modes stage private bytes; none publish assistant URLs."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng.assistant.domain.schemas.runtime import WorkspaceRun
from bisheng.assistant.domain.services.executor_bridge import ExecutorBridge
from bisheng.assistant.domain.services.workspace_backend import AssistantWorkspaceBackend
from bisheng_langchain.gpts.tools.code_interpreter.container_executor import ContainerExecutor
from bisheng_langchain.gpts.tools.code_interpreter.e2b_executor import E2bCodeExecutor
from bisheng_langchain.gpts.tools.code_interpreter.local_executor import LocalExecutor


@pytest.fixture
def backend(tmp_path):
    objects = {}
    store = SimpleNamespace(put=lambda key, data: objects.__setitem__(key, data), get=objects.get)
    return AssistantWorkspaceBackend(
        run=WorkspaceRun("workspace", "run", 1, 101),
        store=store,
        committed=[],
        check_live=lambda: None,
        file_dir=tmp_path / "cache",
    )


def test_executor_binding_keeps_available_libraries_and_environment_boundary(backend):
    from bisheng.assistant.domain.services.executor_bridge import bind_assistant_executor

    original = SimpleNamespace(executor=SimpleNamespace(description="Use pandas/openpyxl; offline, no pip install."))
    bound = bind_assistant_executor(original, backend)
    assert "pandas/openpyxl" in bound.description and "no pip install" in bound.description
    assert "read-only" in bound.description and "output/" in bound.description


@pytest.mark.parametrize("kind", [LocalExecutor, ContainerExecutor])
def test_private_port_skips_root_relocation_and_all_old_publishers(kind, backend, tmp_path):
    bridge = ExecutorBridge(backend)
    executor = kind(minio=None, workspace_io=bridge)
    executor.upload_minio = Mock(side_effect=AssertionError("legacy publish"))
    executor.sync_to_workspace = Mock(side_effect=AssertionError("legacy mirror"))
    executor._relocate_root_files = Mock(side_effect=AssertionError("legacy relocation"))

    def execute(code, root, lang):
        Path(root, "report.txt").write_text("result")
        return 0, "ok", ""

    executor._execute_in_dir = execute
    code, _logs, files = executor.run_with_dir("ignored", str(tmp_path), "python")
    assert code == 0 and files[0]["path"] == "report.txt"
    assert "http" not in str(files)
    assert backend._materialize("report.txt") == b"result"
    assert not bridge.active_calls


def test_readonly_input_changes_fail_and_release_view(backend, tmp_path):
    backend.put_file("uploads/original.csv", b"original", trusted=True, role="input")
    bridge = ExecutorBridge(backend)
    executor = LocalExecutor(minio=None, workspace_io=bridge)

    def execute(code, root, lang):
        source = Path(root, "uploads/original.csv")
        source.chmod(0o600)
        source.write_bytes(b"changed")
        return 0, "", ""

    executor._execute_in_dir = execute
    with pytest.raises(ValueError, match="read-only"):
        executor.run_with_dir("ignored", str(tmp_path), "python")
    assert backend._materialize("uploads/original.csv") == b"original"
    assert not bridge.active_calls


def test_skill_view_preserves_package_bytes_and_resolves_collision_per_call(backend):
    backend.skill_files = {
        "skills/by-id/1/report/scripts/create.py": b"open('skills/report/template.xlsx', 'rb')",
        "skills/by-id/1/report/template.xlsx": b"ZIP1",
        "skills/by-id/2/report/template.xlsx": b"ZIP2",
    }
    backend.ambiguous_skills = {"report": [1, 2]}
    bridge = ExecutorBridge(backend)
    with pytest.raises(ValueError, match="skill_id"):
        bridge.prepare("missing")
    one, two = bridge.for_skill(1), bridge.for_skill(2)
    root1, root2 = Path(one.prepare("one")), Path(two.prepare("two"))
    try:
        assert (root1 / "skills/report/template.xlsx").read_bytes() == b"ZIP1"
        assert (root2 / "skills/report/template.xlsx").read_bytes() == b"ZIP2"
        assert (root1 / "skills/by-id/1/report/scripts/create.py").read_bytes() == backend.skill_files[
            "skills/by-id/1/report/scripts/create.py"
        ]
    finally:
        one.release("one")
        two.release("two")
    with pytest.raises(ValueError, match="configured"):
        bridge.for_skill(99)


def test_e2b_copy_out_uses_private_port_and_inline_images_do_not_upload(backend):
    bridge = ExecutorBridge(backend)
    executor = E2bCodeExecutor(api_key="test", minio=None, workspace_io=bridge, keep_sandbox=False)
    executor._assistant_call_id = "e2b"
    bridge.prepare("e2b")
    executor.sandbox = SimpleNamespace(files=SimpleNamespace(read=lambda *a, **k: b"result"))
    executor._walk_sandbox = lambda: [SimpleNamespace(path="output/report.txt", size=6, modified_time=1)]
    executor._publish_product = Mock(side_effect=AssertionError("legacy publish"))
    executor.upload_minio = Mock(side_effect=AssertionError("legacy image publish"))
    executor.collect_deliverables = True
    try:
        results = executor._copy_out({}, publish=True, file_list=[])
        assert results[0]["path"] == "output/report.txt"
        executor.parse_results(
            [
                SimpleNamespace(
                    text=None, html=None, markdown=None, svg=None, png="aGVsbG8=", jpeg=None, json=None, data=None
                )
            ]
        )
        assert backend._materialize("output/report.txt") == b"result"
        assert any(name.endswith(".png") for name in backend.writes)
    finally:
        bridge.release("e2b")
    assert not bridge.active_calls


@pytest.mark.parametrize("requested, expected", [(None, 30), (5, 5), (60, 30)])
async def test_assistant_binding_preserves_runtime_limit_and_skill_parameter(backend, requested, expected):
    from bisheng.assistant.domain.services.executor_bridge import bind_assistant_executor
    from bisheng_langchain.gpts.tools.code_interpreter.tool import CodeInterpreterTool

    executor = SimpleNamespace(run=Mock(return_value={"exitcode": 0}), close=Mock())
    bound = bind_assistant_executor(CodeInterpreterTool(executor=executor, max_runtime_s=30), backend)
    assert {"python_code", "skill_id", "timeout_s"} <= bound.args_schema.model_fields.keys()
    payload = {"python_code": "pass"}
    if requested is not None:
        payload["timeout_s"] = requested
    await bound.ainvoke(payload)
    executor.run.assert_called_once_with("pass", timeout=expected)
    assert bound.executor is not executor
    assert not hasattr(executor, "workspace_io")


async def test_assistant_preserves_stop_status_but_hides_unexpected_errors(backend):
    from bisheng.assistant.domain.services.executor_bridge import bind_assistant_executor
    from bisheng.common.errcode.sandbox import SandboxExecTimeoutError, SandboxTerminationUnknownError
    from bisheng_langchain.gpts.tools.code_interpreter.tool import CodeInterpreterTool

    stopped = SandboxExecTimeoutError(msg="Execution timed out after 2s and the script was stopped.")
    unknown = SandboxTerminationUnknownError()
    executor = SimpleNamespace(run=Mock(side_effect=[stopped, unknown, RuntimeError("private detail")]), close=Mock())
    tool = bind_assistant_executor(CodeInterpreterTool(executor=executor, max_runtime_s=30), backend)
    for error in (stopped, unknown):
        result = await tool.ainvoke({"python_code": "pass", "timeout_s": 2})
        assert result == {"exitcode": 1, "log": str(error), "file_list": []}
    other = await tool.ainvoke({"python_code": "pass"})
    assert other["exitcode"] == 1 and "private detail" not in other["log"]
    assert executor.close.call_count == 3


@pytest.mark.parametrize("kind", [LocalExecutor, ContainerExecutor])
@pytest.mark.parametrize("failed", [False, True])
def test_assistant_blocks_share_view_and_budget_and_publish_only_after_success(kind, backend, monkeypatch, failed):
    from bisheng_langchain.gpts.tools.code_interpreter.runtime_limit import record_script_duration

    backend.put_file("output/report.txt", b"previous")
    bridge = ExecutorBridge(backend)
    executor = kind(minio=None, workspace_io=bridge)
    executor.upload_minio = Mock(side_effect=AssertionError("legacy publish"))
    monkeypatch.setattr(executor, "stage_kb_images", lambda root: "")
    calls = []

    def execute(code, work_dir, lang, timeout):
        calls.append((work_dir, timeout))
        target = Path(work_dir, "output/report.txt")
        if len(calls) == 1:
            assert target.read_bytes() == b"previous"
            target.write_bytes(b"partial")
            record_script_duration(4)
            return 0, "first", ""
        assert target.read_bytes() == b"partial"
        target.write_bytes(b"complete")
        return (1 if failed else 0), "second", ""

    monkeypatch.setattr(executor, "execute_code", execute)
    result = executor.run('```python\nprint("one")\n```\n```python\nprint("two")\n```', timeout=30)
    assert calls[0][0] == calls[1][0]
    assert [call[1] for call in calls] == [30, 26]
    assert backend._materialize("output/report.txt") == (b"previous" if failed else b"complete")
    assert bool(result["file_list"]) is not failed
    assert not bridge.active_calls
    assert not Path(calls[0][0]).exists()


async def test_unknown_container_termination_blocks_another_tool_instance(backend, monkeypatch):
    import fakeredis
    import httpx

    # The runner protocol helper uses the runner's real manifest parser.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "sandbox-runner"))

    from bisheng.assistant.domain.services.executor_bridge import bind_assistant_executor
    from bisheng_langchain.gpts.tools.code_interpreter.tool import CodeInterpreterTool
    from test.sandbox.fake_runner import FakeResponse, FakeRunnerClient

    class SlowRunner(FakeRunnerClient):
        ready = False
        first_exec = True

        def request(self, method, url, **kwargs):
            content = kwargs.get("content")
            if content is not None and not isinstance(content, (bytes, bytearray)):
                kwargs["content"] = b"".join(content)
            if url.endswith("/exec") and self.first_exec:
                self.first_exec = False
                raise httpx.ReadTimeout("slow")
            if url.endswith("?confirm=true"):
                self.calls.append((method, url))
                return FakeResponse(200, json_data={"ok": True, "termination_confirmed": self.ready})
            return super().request(method, url, **kwargs)

    fake = SlowRunner()
    fake.add_replica("http://runner-a:8080")
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(ContainerExecutor, "_execution_record", lambda self: (redis, self.workspace_prefix))
    executor = ContainerExecutor(
        minio=None, endpoints=["http://runner-a:8080"], token="test-token", client=fake, max_runtime_s=30
    )
    tool = CodeInterpreterTool(executor=executor, max_runtime_s=30)
    first = bind_assistant_executor(tool, backend)
    second = bind_assistant_executor(tool, backend)
    monkeypatch.setattr(first.executor, "stage_kb_images", lambda root: "")
    monkeypatch.setattr(second.executor, "stage_kb_images", lambda root: "")
    payload = {"python_code": "print(1)"}
    assert (await first.ainvoke(payload))["exitcode"] == 1
    assert (await second.ainvoke(payload))["exitcode"] == 1

    def acquired():
        return sum(method == "POST" and url.endswith("/v1/sessions") for method, url in fake.calls)

    assert acquired() == 1
    fake.ready = True
    assert (await second.ainvoke(payload))["exitcode"] == 0
    assert acquired() == 2
    assert not backend.writes
