# ruff: noqa: F811
"""Workflow node selection authority, batch delivery and text compatibility (AC-04,18,35..37)."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.assistant import AssistantSkillUnavailableError
from bisheng.linsight.application.assistant_skill_contracts import SkillBindingSummary
from bisheng.workflow.application.assistant_skills import WorkflowAssistantSkills
from test.assistant.conftest import runtime_context, runtime_db  # noqa: F401


def graph(values):
    return {
        "nodes": [
            {
                "id": "agent1",
                "data": {
                    "id": "agent1",
                    "type": "agent",
                    "group_params": [{"name": "skills", "params": [{"key": "skill_bindings", "value": values}]}],
                },
            }
        ],
        "edges": [],
    }


async def test_node_json_cannot_forge_another_personal_skill(runtime_db, runtime_context):
    port = SimpleNamespace(
        validate_new_bindings=AsyncMock(
            side_effect=AssistantSkillUnavailableError(skill_name="other", kind="personal", status="unavailable")
        )
    )
    svc = WorkflowAssistantSkills(port=port)
    forged = graph([{"skill_id": 9, "name": "other", "kind": "personal", "owner_user_id": 99}])
    async with runtime_db.sessions() as session, session.begin():
        with pytest.raises(AssistantSkillUnavailableError):
            await svc.normalize(session, "flow", forged, SimpleNamespace(user_id=7), old_graph=forged)
    assert port.validate_new_bindings.await_args.args[2] == []


async def test_node_retains_server_recorded_owner_and_empty_clears_only_new_graph(runtime_db, runtime_context):
    selected = SkillBindingSummary(skill_id=9, name="original", kind="personal", owner_user_id=7)

    async def validate(ids, editor, existing):
        old = {item.skill_id: item for item in existing}
        if ids and not old:
            assert editor.user_id == 7
        return [old.get(identifier, selected) for identifier in ids]

    svc = WorkflowAssistantSkills(port=SimpleNamespace(validate_new_bindings=validate))
    async with runtime_db.sessions() as session, session.begin():
        original = await svc.normalize(session, "flow", graph([9]), SimpleNamespace(user_id=7))
        changed = deepcopy(original)
        changed["nodes"][0]["data"]["group_params"][0]["params"][0]["value"][0]["owner_user_id"] = 999
        retained = await svc.normalize(session, "flow", changed, SimpleNamespace(user_id=8), old_graph=original)
        values = retained["nodes"][0]["data"]["group_params"][0]["params"][0]["value"]
        assert values[0]["owner_user_id"] == 7
        await svc.normalize(session, "flow", graph([]), SimpleNamespace(user_id=8), old_graph=original)
        assert await svc.resolve(session, "flow", values)
        with pytest.raises(AssistantSkillUnavailableError):
            await svc.resolve(session, "another-flow", values)


@pytest.mark.parametrize("output_user", [True, False])
@pytest.mark.parametrize("source_channel", ["workflow_chat", "workflow_openapi"])
async def test_real_node_batches_keep_file_outputs_separate(
    runtime_db, runtime_context, monkeypatch, output_user, source_channel
):
    import asyncio
    from dataclasses import replace
    from unittest.mock import Mock
    from urllib.parse import parse_qs, urlsplit

    from langchain_core.messages import AIMessage
    from minio import Minio
    from sqlmodel import Session

    from bisheng.assistant.domain.services import runtime_service
    from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
    from bisheng.assistant.domain.services.workspace_service import WorkspaceService
    from bisheng.common.services.config_service import ConfigService
    from bisheng.core.config.settings import LinsightConf
    from bisheng.core.storage.minio.minio_storage import MinioStorage
    from bisheng.core.storage.minio.signed_reference import verify_signed_reference
    from bisheng.database.models.session import MessageSession
    from bisheng.llm.domain.services import LLMService
    from bisheng.workflow.callback.base_callback import BaseCallback
    from bisheng.workflow.common.node import BaseNodeData
    from bisheng.workflow.nodes.agent.agent import AgentNode
    from test.assistant.fixtures.scripted_model import ScriptedModel
    from test.assistant.test_workspace_service import MemoryObjects

    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())
    storage = MinioStorage.__new__(MinioStorage)
    storage.bucket, storage.tmp_bucket = "bisheng", "tmp-dir"
    storage.minio_config = SimpleNamespace(
        sharepoint="storage.invalid:9000", share_schema=False, access_key="fixture-access", secret_key="fixture-secret"
    )
    storage.share_minio_client = Minio(
        storage.minio_config.sharepoint,
        access_key=storage.minio_config.access_key,
        secret_key=storage.minio_config.secret_key,
        secure=False,
        region="us-east-1",
    )
    monkeypatch.setattr(runtime_service, "get_minio_storage", AsyncMock(return_value=storage))
    with Session(runtime_db.engine) as session:
        row = session.get(MessageSession, "chat-a")
        row.flow_type = 10
        session.add(row)
        session.commit()
    provider = ScriptedModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "batch-1",
                        "name": "write_file",
                        "args": {"file_path": "output/report.txt", "content": "one"},
                    }
                ],
            ),
            AIMessage(content="one"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "batch-2",
                        "name": "write_file",
                        "args": {"file_path": "output/report.txt", "content": "two"},
                    }
                ],
            ),
            AIMessage(content="two"),
        ]
    )
    monkeypatch.setattr(LLMService, "get_bisheng_llm_sync", lambda **kw: provider)
    values = {
        "model_id": 1,
        "system_prompt": "BUILDER",
        "user_prompt": "input",
        "chat_history_flag": {"value": 2},
        "tool_list": [],
        "knowledge_id": {"type": "knowledge", "value": []},
        "output_user": output_user,
        "batch_variable": ["input.one", "input.two"],
        "output": [{"key": "first"}, {"key": "second"}],
    }
    data = BaseNodeData(
        id="agent1",
        type="agent",
        name="Agent",
        tab={"value": "batch"},
        group_params=[
            {"name": "parameters", "params": [{"key": key, "value": value} for key, value in values.items()]}
        ],
    )
    callback = BaseCallback()
    callback.on_stream_over = Mock()
    state = SimpleNamespace(save_context=Mock(), get_variable_by_str=lambda key: key)
    node = AgentNode(
        node_data=data,
        workflow_id="assistant-a",
        user_id=7,
        graph_state=state,
        target_edges=[],
        max_steps=10,
        callback=callback,
        tenant_id=101,
    )
    service = AssistantRuntimeService(
        workspace=WorkspaceService(
            sessions=runtime_db.sessions, sync_sessions=runtime_db.sync_sessions, store=MemoryObjects()
        )
    )

    async def invoke(messages, output_key, callbacks):
        context = replace(runtime_context, source_channel=source_channel, node_id="agent1")
        return await service.execute(
            context=context,
            model=provider,
            tools=node._runtime_tools,
            system_prompt="BUILDER",
            messages=messages,
            context_window={"usable_input": 32000},
            batch_key=output_key,
        )

    node._invoke_runtime = invoke
    monkeypatch.setattr(node, "_init_knowledge_tools", lambda conf: [])
    monkeypatch.setattr(node, "_resolve_kb_name_by_id", lambda: {})
    result = await asyncio.to_thread(node._run, "run")
    assert result["first"] == "one" and result["second"] == "two"
    assert not any(isinstance(message, AIMessage) and message.content == "one" for message in provider.requests[2])
    assert result["first_deliverables"] != result["second_deliverables"]
    assert result["first_deliverables"].startswith("report.txt ")
    assert callback.on_stream_over.call_count == (2 if output_user else 0)
    if output_user:
        emitted = [call.args[0].files for call in callback.on_stream_over.call_args_list]
        assert len(emitted[0]) == len(emitted[1]) == 1
        assert emitted[0][0]["file_id"] != emitted[1][0]["file_id"]
    logs = node.parse_log("run", result)
    for key, batch_log in zip(("first", "second"), logs, strict=True):
        filename, url = result[f"{key}_deliverables"].split(" ", 1)
        assert filename == "report.txt"
        assert url.startswith("http://storage.invalid:9000/bisheng/assistant-workspace/")
        assert parse_qs(urlsplit(url).query)["X-Amz-Expires"] == ["604800"]
        reference = verify_signed_reference(url, storage)
        assert service.workspace.store.get(reference.object_name) == result[key].encode()
        assert batch_log[-2]["type"] == "assistant_files"
        (card,) = batch_log[-2]["value"]
        card_prefix = (
            "/api/v2/workflow/assistant-a/files/"
            if source_channel == "workflow_openapi"
            else "/api/v1/assistant/runtime/files/"
        )
        assert card["file_url"] == card_prefix + card["file_id"]
        assert batch_log[-1] == {
            "key": f"agent1.{key}_deliverables",
            "value": result[f"{key}_deliverables"],
            "type": "variable",
        }


async def test_workflow_node_preserves_skill_bindings_alongside_upstream_files(
    runtime_db, runtime_context, monkeypatch
):
    """F028 AC-13/14. Exercise the actual node adapter, not a replacement of _invoke_runtime."""
    from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
    from bisheng.chat_session.application import assistant_runtime
    from bisheng.core import database
    from bisheng.dsh.domain.services import vision
    from bisheng.tool.domain.services.image_runtime import digest
    from bisheng.workflow.graph.graph_state import GraphState
    from bisheng.workflow.nodes.agent.agent import AgentNode

    node = AgentNode.__new__(AgentNode)
    node.id, node.workflow_id, node.tenant_id, node.user_id = "agent", "assistant-a", 101, 7
    node._tab, node._runtime_system_prompt, node._runtime_tools, node._llm, node._data_source = (
        "single",
        "",
        [],
        None,
        None,
    )
    node.graph_state = GraphState(chat_id="chat-a")
    node.current_step = 0
    node.node_params = {"model_id": 1, "input_files": ["in.images"], "skill_bindings": [9]}
    node.graph_state.set_variable("in", "images", ["cup.png"])
    node.graph_state._file_outputs["in.images"] = (digest(["cup.png"]), None)
    skills = [SkillBindingSummary(skill_id=9, name="poster", kind="personal", owner_user_id=7)]
    monkeypatch.setattr(WorkflowAssistantSkills, "resolve", AsyncMock(return_value=skills))
    monkeypatch.setattr(assistant_runtime, "workflow_runtime_subject", AsyncMock(return_value=runtime_context.subject))
    monkeypatch.setattr(database, "get_async_db_session", runtime_db.sessions)
    monkeypatch.setattr(vision, "read_vision", AsyncMock(return_value=SimpleNamespace(vision=False)))
    execute = AsyncMock()
    monkeypatch.setattr(AssistantRuntimeService, "execute", execute)
    await node._invoke_runtime([], "output", [])
    assert execute.await_args.kwargs["bindings"] == skills
    assert execute.await_args.kwargs["upstream_files"] == ["cup.png"]
    scope = execute.await_args.kwargs["image_run_id"]
    await node._invoke_runtime([], "output", [])
    assert execute.await_args.kwargs["image_run_id"] == scope
    node.current_step += 1
    await node._invoke_runtime([], "output", [])
    assert execute.await_args.kwargs["image_run_id"] != scope


async def test_workflow_assistant_continues_model_with_original_tools_and_files(
    runtime_db, runtime_context, monkeypatch
):
    """F029 AC-18. Preserve a prior file and multiple tool results across a real assistant interruption."""
    import json
    from dataclasses import replace

    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langchain_core.tools import tool
    from sqlmodel import Session

    from bisheng.assistant.domain.services import runtime_service
    from bisheng.assistant.domain.services.workspace_service import WorkspaceService
    from bisheng.common.services.config_service import ConfigService
    from bisheng.core.config.settings import LinsightConf
    from bisheng.database.models.session import MessageSession
    from bisheng.tool.domain.services.mcp_turn import McpPause
    from test.assistant.fixtures.scripted_model import ScriptedModel
    from test.assistant.test_workspace_service import MemoryObjects

    with Session(runtime_db.engine) as session:
        row = session.get(MessageSession, "chat-a")
        row.flow_type = 10
        session.add(row)
        session.commit()
    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())
    storage = SimpleNamespace(get_share_link=AsyncMock(return_value="https://storage.invalid/report.txt"))
    monkeypatch.setattr(runtime_service, "get_minio_storage", AsyncMock(return_value=storage))
    calls = []

    @tool
    async def lookup(ticket: str):
        """Look up my ticket."""
        calls.append(ticket)
        raise McpPause(ticket)

    model = ScriptedModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "write",
                        "name": "write_file",
                        "args": {"file_path": "output/report.txt", "content": "report"},
                    }
                ],
            ),
            AIMessage(
                content="", tool_calls=[{"id": name, "name": "lookup", "args": {"ticket": name}} for name in ("a", "b")]
            ),
            AIMessage(content="two tickets reviewed"),
        ]
    )
    runtime = runtime_service.AssistantRuntimeService(
        workspace=WorkspaceService(
            sessions=runtime_db.sessions, sync_sessions=runtime_db.sync_sessions, store=MemoryObjects()
        )
    )
    kwargs = {
        "context": replace(runtime_context, source_channel="workflow_chat", node_id="agent"),
        "model": model,
        "tools": [lookup],
        "system_prompt": "BUILDER",
        "messages": [HumanMessage(content="report tickets")],
        "context_window": {"usable_input": 32000},
    }
    with pytest.raises(McpPause) as caught:
        await runtime.execute(**kwargs)
    assert len(model.requests) == 2
    assert set(caught.value.args) == {"a", "b"}
    saved = json.loads(json.dumps(caught.value.assistant))
    assert not await runtime.workspace.files(saved["workspace_id"])
    result = await runtime.execute(**kwargs, mcp_continuation=(saved, {"a": "A-102", "b": "B-208"}))
    assert sorted(calls) == ["a", "b"] and len(model.requests) == 3
    assert [msg.content for msg in model.requests[-1] if isinstance(msg, ToolMessage)][-2:] == ["A-102", "B-208"]
    assert result.messages[-1].content == "two tickets reviewed"
    assert [item.file_name for item in result.files] == ["report.txt"]


async def test_replayed_workflow_assistant_restores_saved_images_in_order(runtime_db, runtime_context):
    from dataclasses import replace
    from io import BytesIO

    from PIL import Image

    from bisheng.assistant.domain.services.image_files import assistant_session
    from bisheng.assistant.domain.services.workspace_service import WorkspaceService
    from test.assistant.test_workspace_service import MemoryObjects

    workspace = WorkspaceService(
        sessions=runtime_db.sessions, sync_sessions=runtime_db.sync_sessions, store=MemoryObjects()
    )
    first = await workspace.begin(runtime_context)
    backend = await workspace.backend(first)
    buffer = BytesIO()
    Image.new("RGB", (2, 2), "red").save(buffer, "PNG")
    pic = (buffer.getvalue(), "image/png")
    images = assistant_session(first, backend, 7, [], "画雪山")
    files = images.publish(images.operation_id(4), [pic, pic])
    # A worker can disappear before the normal workspace publish step.
    await workspace.finish(first)
    retry = await workspace.begin(runtime_context)
    resumed = await workspace.backend(retry)
    replay = assistant_session(replace(retry, run_id=first.run_id), resumed, 7, [], "画雪山")
    replay.restore_outputs(files)
    published = await workspace.publish(retry, resumed)
    assert [row.filename for row in published] == [item["file_name"] for item in files]
    assert all(row.last_run_id == retry.run_id for row in published)
    # A replaced second object must not leave even the first one pending for delivery.
    from bisheng.tool.domain.services.image_runtime import ImageGenerationError

    third = await workspace.begin(runtime_context)
    other = await workspace.backend(third)
    backend.store.put(backend.writes["output/" + files[-1]["file_name"]].object_key, b"changed")
    with pytest.raises(ImageGenerationError):
        assistant_session(replace(third, run_id=first.run_id), other, 7, [], "画雪山").restore_outputs(files)
    assert not other.writes
    await workspace.finish(third)
