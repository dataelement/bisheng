"""Real assistant graphs exercise the shared workspace lifecycle (AC-01,03,35,41..46)."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from bisheng.assistant.domain.services.executor_bridge import NO_EXECUTOR_NOTICE
from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.common.errcode.assistant import AssistantSkillUnavailableError, AssistantWorkspaceUnavailableError
from bisheng.common.services.config_service import ConfigService
from bisheng.core.config.settings import LinsightConf
from bisheng.workflow.callback.llm_callback import LLMNodeCallbackHandler
from bisheng.workflow.nodes.agent.agent import AgentNode
from test.assistant.fixtures.scripted_model import ScriptedModel
from test.assistant.test_workspace_service import MemoryObjects


@pytest.fixture
def runtime(runtime_db, monkeypatch):
    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())
    workspace = WorkspaceService(
        sessions=runtime_db.sessions, sync_sessions=runtime_db.sync_sessions, store=MemoryObjects()
    )
    return AssistantRuntimeService(workspace=workspace)


def writer(text):
    return ScriptedModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "write-1",
                        "name": "write_file",
                        "args": {"file_path": "/output/result.txt", "content": text},
                    }
                ],
            ),
            AIMessage(content="done"),
        ]
    )


async def execute(runtime, context, model, *, tools=(), **kwargs):
    return await runtime.execute(
        context=context,
        model=model,
        tools=tools,
        system_prompt="BUILDER",
        messages=[HumanMessage(content="write")],
        context_window={"usable_input": 32000},
        **kwargs,
    )


async def test_formal_turns_restore_and_replace_one_stable_deliverable(runtime, runtime_context):
    first = await execute(runtime, runtime_context, writer("one"))
    second = await execute(runtime, runtime_context, writer("two"))
    assert first.files[0].file_id == second.files[0].file_id
    assert first.files[0].content_hash != second.files[0].content_hash
    assert first.files[0].file_url.endswith(first.files[0].file_id)
    assert first.messages[-1].content == "done"
    assert first.workflow_deliverables == second.workflow_deliverables == ""


async def test_ephemeral_call_closes_and_never_delivers_a_file(runtime, runtime_context):
    context = replace(runtime_context, source_channel="assistant_openai", chat_id=None)
    result = await execute(runtime, context, writer("one"))
    assert result.files == []
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await runtime.workspace.files(result.workspace_id)


async def test_provider_failure_releases_lease_without_publishing(runtime, runtime_context):
    provider = ScriptedModel(replies=[ValueError("provider failed")])
    with pytest.raises(ValueError, match="provider failed"):
        await execute(runtime, runtime_context, provider)
    again = await runtime.workspace.begin(runtime_context)
    assert await runtime.workspace.files(again.workspace_id) == []
    await runtime.workspace.finish(again)


async def test_invalid_configured_skill_stops_before_model_io(runtime, runtime_context):
    runtime.skills.resolve_bindings = AsyncMock(
        side_effect=AssistantSkillUnavailableError(skill_name="required", kind="tenant", status="disabled")
    )
    provider = writer("one")
    with pytest.raises(AssistantSkillUnavailableError):
        await execute(runtime, runtime_context, provider, bindings=[object()])
    assert provider.requests == []


@pytest.mark.parametrize("manual", [False, True])
async def test_skill_assembles_and_reports_the_executor_only_when_automatically_added(runtime, runtime_context, manual):
    snapshot = SimpleNamespace(
        skill_id=1, content_hash="hash", display_name="Summary", kind="tenant", description="Summarize", path="skills/1"
    )
    runtime.skills.resolve_bindings = AsyncMock(return_value=[snapshot])
    runtime.skills.materialize_bindings = AsyncMock()
    tool = SimpleNamespace(name="bisheng_code_interpreter", executor=SimpleNamespace())
    loader = AsyncMock(return_value=tool)
    logs = []
    callback = LLMNodeCallbackHandler(
        SimpleNamespace(), "run", "node", "Agent", False, "output", tool_list=logs, cancel_llm_end=True
    )
    provider = ScriptedModel(replies=[AIMessage(content="done")])
    await execute(
        runtime,
        runtime_context,
        provider,
        bindings=[object()],
        tools=[tool] if manual else [],
        callbacks=[callback],
        code_executor_loader=loader,
    )
    names = [tool["function"]["name"] for tool in provider.options[0]["tools"]]
    assert names.count("bisheng_code_interpreter") == 1
    assert loader.await_count == (0 if manual else 1)
    parsed = AgentNode.__new__(AgentNode).parse_tool_log(logs)
    assert (
        any(item["key"] == "assistant_runtime" and "已自动绑定代码执行器。" in item["value"] for item in parsed)
        is not manual
    )


@pytest.mark.parametrize("stream", [False, True])
async def test_warnings_and_loaded_skills_are_logged_without_rewriting_answer(runtime, runtime_context, stream):
    snapshot = SimpleNamespace(
        skill_id=1, content_hash="hash", display_name="Writer", kind="tenant", description="Write", path="skills/1"
    )
    runtime.skills.resolve_bindings = AsyncMock(return_value=[snapshot])
    runtime.skills.materialize_bindings = AsyncMock()
    logs, chunks = [], []
    callback = LLMNodeCallbackHandler(
        SimpleNamespace(), "run", "node", "Agent", False, "output", tool_list=logs, cancel_llm_end=True
    )

    async def on_chunk(chunk):
        chunks.append(chunk.content)

    provider = ScriptedModel(replies=[AIMessage(content='{"ok":true}')])
    result = await execute(
        runtime,
        runtime_context,
        provider,
        bindings=[object()],
        callbacks=[callback],
        on_chunk=on_chunk if stream else None,
    )
    assert result.messages[-1].content == '{"ok":true}'
    assert result.warnings == [NO_EXECUTOR_NOTICE]
    assert NO_EXECUTOR_NOTICE not in str(provider.requests)
    assert NO_EXECUTOR_NOTICE not in str(chunks)
    node = AgentNode.__new__(AgentNode)
    parsed = node.parse_tool_log(logs)
    assert [item["key"] for item in parsed] == ["assistant_skills", "assistant_runtime"]
    assert "Writer" in parsed[0]["value"]
    assert NO_EXECUTOR_NOTICE in parsed[1]["value"]


async def test_runtime_diagnostics_support_async_callbacks():
    callback = SimpleNamespace(on_tool_start=AsyncMock(), on_tool_end=AsyncMock())
    await AssistantRuntimeService._warning_logs(["unavailable"], [callback])
    callback.on_tool_start.assert_awaited_once()
    callback.on_tool_end.assert_awaited_once()


async def test_cancelled_ephemeral_call_still_closes(runtime, runtime_context):
    import asyncio

    context = replace(runtime_context, source_channel="assistant_evaluation", chat_id=None)
    entered = asyncio.Event()

    class BlockingModel(ScriptedModel):
        async def _agenerate(self, *args, **kwargs):
            entered.set()
            await asyncio.Event().wait()

    provider = BlockingModel()
    task = asyncio.create_task(execute(runtime, context, provider))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with runtime.workspace.sessions() as session:
        from sqlmodel import select

        from bisheng.assistant.domain.models.runtime import AssistantWorkspace

        rows = (await session.execute(select(AssistantWorkspace))).scalars().all()
        assert rows and all(row.state == "closed" for row in rows)
