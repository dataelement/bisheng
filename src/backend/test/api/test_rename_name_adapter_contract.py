"""MCP and trusted native assistant retain the same rename name contract."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from bisheng.bootstrap import assistant_knowledge
from bisheng.knowledge.domain.schemas.knowledge_space_rename_schema import KnowledgeSpaceRenameInput
from bisheng.open_mcp.contracts import KnowledgeFileRenameInput
from bisheng.open_mcp.registry import TOOL_REGISTRY


async def test_native_factory_and_mcp_use_the_same_rename_model(monkeypatch):
    from bisheng.knowledge.domain.services import space_flow_retrieval

    monkeypatch.setattr(assistant_knowledge, "get_current_tenant_id", lambda: 2)
    monkeypatch.setattr(
        space_flow_retrieval,
        "abuild_scoped_login_user",
        AsyncMock(return_value=SimpleNamespace(user_id=20, tenant_id=2)),
    )
    execute = AsyncMock(return_value={"status": "not_submitted"})
    monkeypatch.setattr(assistant_knowledge.AssistantSpaceAdapter, "_execute", execute)
    tools = await assistant_knowledge.build_assistant_space_tools(user_id=20, tenant_id=2, space_ids=[7])
    rename = next(tool for tool in tools if tool.name == "bisheng_knowledge_file_rename")
    assert rename.args_schema is KnowledgeSpaceRenameInput
    assert KnowledgeFileRenameInput is KnowledgeSpaceRenameInput
    assert TOOL_REGISTRY.get(rename.name).input_model is KnowledgeSpaceRenameInput
    arguments = {
        "knowledge_id": 7,
        "resource_id": 11,
        "resource_type": "folder",
        "name": "a" * 101,
        "expected_name": "old" * 200,
        "expected_parent_id": None,
    }
    with pytest.raises(ValidationError):
        await rename.ainvoke(arguments)
    execute.assert_not_awaited()
    arguments["name"] = "\ufeff" + "a" * 100 + "\ufeff"
    await rename.ainvoke(arguments)
    execute.assert_awaited_once()
    command = execute.await_args.args[-1]
    assert command.name == "a" * 100
    assert command.expected_name == arguments["expected_name"]
