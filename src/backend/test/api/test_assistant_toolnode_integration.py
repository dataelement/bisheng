"""Actual StructuredTool/ToolNode wiring, with business I/O isolated."""

import inspect
import json
import sys
import types
from types import SimpleNamespace
from typing import get_type_hints
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolInvocationError
from langgraph.runtime import Runtime
from pydantic import ValidationError

from bisheng.bootstrap import assistant_knowledge as module

ARGUMENTS = {
    "bisheng_knowledge_file_list": {"knowledge_id": 7, "cursor": "synthetic-cursor"},
    "bisheng_knowledge_file_rename": {
        "knowledge_id": 7,
        "resource_id": 11,
        "resource_type": "file",
        "name": "synthetic-new.txt",
        "expected_name": "synthetic-old.txt",
        "expected_parent_id": None,
        "confirmed": True,
    },
    "bisheng_knowledge_upload_capabilities": {"knowledge_id": 7, "parent_id": None},
}


@pytest.fixture
async def native_tools(monkeypatch):
    # Isolate only identity lookup; ToolNode, StructuredTool, contracts and adapter are real.
    space_flow_retrieval = types.ModuleType("bisheng.knowledge.domain.services.space_flow_retrieval")
    monkeypatch.setitem(sys.modules, space_flow_retrieval.__name__, space_flow_retrieval)
    operator = SimpleNamespace(user_id=20, tenant_id=2)
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 2)
    monkeypatch.setattr(
        space_flow_retrieval, "abuild_scoped_login_user", AsyncMock(return_value=operator), raising=False
    )
    calls = []

    async def execute(adapter, tool_name, command):
        calls.append((adapter, tool_name, command))
        return {"tool_name": tool_name, "schema": type(command).__name__, "status": "pending"}

    monkeypatch.setattr(module.AssistantSpaceAdapter, "_execute", execute)
    tools = await module.build_assistant_space_tools(user_id=20, tenant_id=2, space_ids=[7])
    assert all(isinstance(tool, StructuredTool) for tool in tools)
    return tools, operator, calls


def request_for(name, arguments):
    return {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": name,
                        "args": arguments,
                        "id": "synthetic-call",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    }


async def test_real_toolnode_constructs_with_all_native_tools(native_tools):
    tools, _, _ = native_tools
    node = ToolNode(tools, handle_tool_errors=False)
    assert set(node.tools_by_name) == set(ARGUMENTS)
    for tool in tools:
        assert inspect.iscoroutinefunction(tool.coroutine)
        assert all(p.default is inspect.Parameter.empty for p in inspect.signature(tool.coroutine).parameters.values())
        get_type_hints(tool.coroutine)


@pytest.mark.parametrize("name", ARGUMENTS)
async def test_real_toolnode_ainvoke_preserves_each_binding(native_tools, name):
    tools, operator, calls = native_tools
    result = await ToolNode(tools, handle_tool_errors=False).ainvoke(
        request_for(name, ARGUMENTS[name]), runtime=Runtime()
    )
    message = result["messages"][0]
    assert message.name == name and message.tool_call_id == "synthetic-call"
    assert json.loads(message.content)["tool_name"] == name
    assert len(calls) == 1
    adapter, called_name, command = calls[0]
    assert adapter.operator is operator and adapter.space_ids == frozenset({7})
    assert called_name == name
    expected_schema = next(tool.args_schema for tool in tools if tool.name == name)
    assert type(command) is expected_schema
    assert command.model_dump() == expected_schema.model_validate(ARGUMENTS[name]).model_dump()


async def test_all_three_bindings_stay_distinct_in_one_toolnode(native_tools):
    tools, _, calls = native_tools
    node = ToolNode(tools, handle_tool_errors=False)
    for name in ARGUMENTS:
        await node.ainvoke(request_for(name, ARGUMENTS[name]), runtime=Runtime())
    assert [name for _, name, _ in calls] == list(ARGUMENTS)
    assert len({type(command) for _, _, command in calls}) == 3


@pytest.mark.parametrize("name", ARGUMENTS)
@pytest.mark.parametrize("field", ["user_id", "tenant_id", "adapter", "tool_name", "schema"])
async def test_real_toolnode_rejects_model_identity_or_binding_override(native_tools, name, field):
    tools, _, calls = native_tools
    node = ToolNode(tools, handle_tool_errors=False)
    with pytest.raises(ToolInvocationError) as caught:
        await node.ainvoke(request_for(name, {**ARGUMENTS[name], field: 99}), runtime=Runtime())
    assert isinstance(caught.value.__cause__, ValidationError)
    assert any(
        error["loc"] == (field,) and error["type"] == "extra_forbidden" for error in caught.value.__cause__.errors()
    )
    assert calls == []


@pytest.mark.parametrize("name", ARGUMENTS)
async def test_real_toolnode_keeps_original_business_exception(native_tools, monkeypatch, name):
    tools, _, _ = native_tools
    original = RuntimeError("synthetic business failure")
    execute = AsyncMock(side_effect=original)
    monkeypatch.setattr(module.AssistantSpaceAdapter, "_execute", execute)
    node = ToolNode(tools, handle_tool_errors=False)
    with pytest.raises(RuntimeError) as caught:
        await node.ainvoke(request_for(name, ARGUMENTS[name]), runtime=Runtime())
    assert caught.value is original
    assert execute.await_count == 1


@pytest.mark.parametrize("name", ARGUMENTS)
async def test_real_toolnode_keeps_selected_space_guard(native_tools, name):
    tools, _, calls = native_tools
    node = ToolNode(tools, handle_tool_errors=False)
    with pytest.raises(PermissionError):
        await node.ainvoke(request_for(name, {**ARGUMENTS[name], "knowledge_id": 8}), runtime=Runtime())
    assert calls == []
