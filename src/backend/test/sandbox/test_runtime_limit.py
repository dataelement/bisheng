from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.sandbox import SandboxRuntimeLimitError
from bisheng.workflow.nodes.code import code_parse
from bisheng_langchain.gpts.tools.code_interpreter import factory
from bisheng_langchain.gpts.tools.code_interpreter.local_executor import LocalExecutor
from bisheng_langchain.gpts.tools.code_interpreter.runtime_limit import runtime_limit
from bisheng_langchain.gpts.tools.code_interpreter.tool import CodeInterpreterTool


@pytest.mark.parametrize(("stored", "expected"), [(None, 1800), ({}, 1800), (10, 10), (3600, 3600), (True, 1800)])
def test_saved_runtime_limit(stored, expected):
    assert runtime_limit({"max_runtime_s": stored}) == expected


async def test_each_tool_has_its_own_limit_and_clamps_requested_time():
    executor = SimpleNamespace(arun=AsyncMock(return_value={"exitcode": 0}))
    tool = CodeInterpreterTool(executor=executor, max_runtime_s=120)
    other = CodeInterpreterTool(executor=executor, max_runtime_s=600)
    assert "120 seconds" in tool.args_schema.model_fields["timeout_s"].description
    assert "600 seconds" in other.args_schema.model_fields["timeout_s"].description

    await tool.ainvoke({"python_code": "pass", "timeout_s": 1800})
    executor.arun.assert_awaited_with("pass", timeout=120)
    await tool.ainvoke({"python_code": "pass", "timeout_s": 20})
    executor.arun.assert_awaited_with("pass", timeout=20)
    await tool.ainvoke({"python_code": "pass"})
    executor.arun.assert_awaited_with("pass", timeout=120)


async def test_daily_chat_prepares_workspace_then_forwards_time_limit():
    from bisheng.linsight.domain.services.tool_assembly import defer_workspace_preparation

    executor = SimpleNamespace(arun=AsyncMock(return_value={"exitcode": 0}))
    prepare = AsyncMock()
    tool = CodeInterpreterTool(executor=executor, max_runtime_s=120)
    assert defer_workspace_preparation([tool], prepare) == 1
    await tool.ainvoke({"python_code": "pass", "timeout_s": 30})
    prepare.assert_awaited_once()
    executor.arun.assert_awaited_once_with("pass", timeout=30)


async def test_save_validates_at_the_api_boundary(monkeypatch):
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
    from bisheng.tool.domain.services.tool import ToolServices

    service = ToolServices(login_user=None)
    monkeypatch.setattr(
        ToolServices, "require_preset_tool_edit", AsyncMock(return_value=SimpleNamespace(extra="{}", tenant_id=1))
    )
    monkeypatch.setattr(
        GptsToolsDao, "aget_preset_child_keys", AsyncMock(return_value={8: {"bisheng_code_interpreter"}})
    )
    write = AsyncMock()
    monkeypatch.setattr(GptsToolsDao, "update_tools_extra", write)
    for invalid in (9, 3601, True, 10.5, "100"):
        with pytest.raises(SandboxRuntimeLimitError):
            await service.update_tool_config(8, {"max_runtime_s": invalid})
    write.assert_not_awaited()
    assert '"max_runtime_s": 100' in await service.update_tool_config(8, {"max_runtime_s": 100})
    write.assert_awaited_once()


@pytest.mark.parametrize("kind", ["local", "container", "e2b"])
def test_workflow_code_node_uses_saved_limit_without_model_override(monkeypatch, kind):
    calls = []

    def execute(**kwargs):
        calls.append(kwargs)
        return 0, "", ""

    monkeypatch.setattr(code_parse, "load_code_interpreter_extra", lambda: {"type": kind, "max_runtime_s": 240})
    monkeypatch.setattr(
        factory, "build_code_executor", lambda *_a, **_k: SimpleNamespace(execute_code=execute, close=lambda: None)
    )
    code_parse.SandboxCodeParser("def main(): pass")._invoke_execute("wrapper")
    assert calls[0]["timeout"] == 240


def test_local_blocks_share_budget_and_failed_call_keeps_prior_files(tmp_path, monkeypatch):
    f = tmp_path / "previous.txt"
    f.write_text("delivered")
    executor = LocalExecutor(minio={}, local_sync_path=str(tmp_path))

    def publish(*_args):
        pytest.fail("an incomplete call must not publish files")

    monkeypatch.setattr(executor, "_publish_generated_files", publish)
    result = executor.run(
        '```python\nimport time\nopen("previous.txt", "w").write("partial")\ntime.sleep(0.4)\n```\n'
        '```python\nimport time\ntime.sleep(0.7)\nopen("new.txt", "w").write("late")\n```',
        timeout=1,
    )
    assert result["exitcode"] != 0
    assert "1s limit" in result["log"]
    assert f.read_text() == "delivered"
    assert not (tmp_path / "new.txt").exists()
