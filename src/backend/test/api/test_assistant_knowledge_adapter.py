"""Trusted native-tool scope is checked before repository or byte access."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from bisheng.bootstrap import assistant_knowledge as module
from bisheng.open_mcp.contracts import KnowledgeFileListInput


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 2)
    value = module.AssistantSpaceAdapter(SimpleNamespace(user_id=20, tenant_id=2), frozenset({7}))
    value._execute = AsyncMock(return_value={"items": [], "has_more": True, "next_cursor": "next"})
    return value


async def test_selected_space_does_not_expand_and_preserves_pagination(adapter):
    result = await adapter.invoke(
        "bisheng_knowledge_file_list", KnowledgeFileListInput, knowledge_id=7, cursor="previous"
    )
    assert result["has_more"] and result["next_cursor"] == "next"
    assert adapter._execute.await_args.args[1].cursor == "previous"
    with pytest.raises(PermissionError):
        await adapter.invoke("bisheng_knowledge_file_list", KnowledgeFileListInput, knowledge_id=8)
    assert adapter._execute.await_count == 1


async def test_model_cannot_supply_a_user_or_tenant(adapter):
    with pytest.raises(ValidationError):
        await adapter.invoke(
            "bisheng_knowledge_file_list", KnowledgeFileListInput, knowledge_id=7, user_id=1, tenant_id=1
        )
    adapter._execute.assert_not_awaited()


async def test_bound_identity_does_not_survive_a_tenant_context_change(adapter, monkeypatch):
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 3)
    with pytest.raises(PermissionError):
        await adapter.invoke("bisheng_knowledge_file_list", KnowledgeFileListInput, knowledge_id=7)
    adapter._execute.assert_not_awaited()


@pytest.mark.parametrize("user_id,tenant_id,space_ids,current", [(0, 2, [7], 2), (20, 2, [], 2), (20, 2, [7], 3)])
async def test_factory_fails_closed_without_a_current_authenticated_scope(
    monkeypatch, user_id, tenant_id, space_ids, current
):
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: current)
    assert await module.build_assistant_space_tools(user_id=user_id, tenant_id=tenant_id, space_ids=space_ids) == []
