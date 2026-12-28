"""Trusted native-tool scope is checked before repository or byte access."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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


async def test_real_native_schemas_keep_identity_out_and_preserve_shared_outcomes(monkeypatch):
    from bisheng.knowledge.domain.services import space_flow_retrieval

    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 2)
    monkeypatch.setattr(
        space_flow_retrieval,
        "abuild_scoped_login_user",
        AsyncMock(
            return_value=SimpleNamespace(user_id=20, tenant_id=2),
        ),
    )
    execute = AsyncMock(return_value={"status": "pending"})
    monkeypatch.setattr(module.AssistantSpaceAdapter, "_execute", execute)
    tools = await module.build_assistant_space_tools(user_id=20, tenant_id=2, space_ids=[7])
    assert {tool.name for tool in tools} == {
        "bisheng_knowledge_file_list",
        "bisheng_knowledge_file_rename",
        "bisheng_knowledge_upload_capabilities",
    }
    rename = next(tool for tool in tools if tool.name.endswith("rename"))
    arguments = {
        "knowledge_id": 7,
        "resource_id": 11,
        "resource_type": "folder",
        "name": "new.folder",
        "expected_name": "old.folder",
        "expected_parent_id": None,
        "confirmed": True,
    }
    assert await rename.ainvoke(arguments) == {"status": "pending"}
    assert execute.await_args.args[1].resource_type == "folder"
    with pytest.raises(ValidationError):
        await rename.ainvoke({**arguments, "user_id": 1})
    assert execute.await_count == 1


@pytest.mark.parametrize(
    "resolved", [None, SimpleNamespace(user_id=99, tenant_id=2), SimpleNamespace(user_id=20, tenant_id=3)]
)
async def test_factory_never_falls_back_to_another_identity(monkeypatch, resolved):
    from bisheng.knowledge.domain.services import space_flow_retrieval

    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 2)
    monkeypatch.setattr(space_flow_retrieval, "abuild_scoped_login_user", AsyncMock(return_value=resolved))
    assert await module.build_assistant_space_tools(user_id=20, tenant_id=2, space_ids=[7]) == []


@pytest.mark.parametrize("keyword", [None, "notice"])
async def test_native_list_calls_the_business_service_with_pagination(monkeypatch, keyword):
    from bisheng.open_mcp import application

    operator = SimpleNamespace(user_id=20, tenant_id=2)
    adapter = module.AssistantSpaceAdapter(operator, frozenset({7}))
    owner = SimpleNamespace(
        list_space_children=AsyncMock(),
        asearch_space_children_cursor=AsyncMock(),
    )
    page = SimpleNamespace(model_dump=Mock(return_value={"data": [], "has_more": True, "next_cursor": "next"}))
    owner.list_space_children.return_value = page
    owner.asearch_space_children_cursor.return_value = page

    @asynccontextmanager
    async def repositories():
        yield SimpleNamespace(version="version", document="document", file="file")

    monkeypatch.setattr(application, "knowledge_repositories", repositories)
    factory = Mock(return_value=owner)
    monkeypatch.setattr(application, "_space_service", factory)
    command = KnowledgeFileListInput(knowledge_id=7, keyword=keyword, cursor="previous", page_size=3)
    result = await adapter._execute("bisheng_knowledge_file_list", command)
    assert result["has_more"] and result["next_cursor"] == "next"
    assert factory.call_args.args[1] is operator
    called = owner.asearch_space_children_cursor if keyword else owner.list_space_children
    assert called.await_args.kwargs["cursor"] == "previous" and called.await_args.kwargs["page_size"] == 3


@pytest.mark.parametrize("operation", ["rename", "capabilities", "invalid"])
async def test_native_composition_keeps_the_operator_on_shared_services(monkeypatch, operation):
    from bisheng.bootstrap import open_api_knowledge
    from bisheng.knowledge.domain.services import knowledge_upload_capability_service
    from bisheng.open_mcp import application
    from bisheng.open_mcp.contracts import KnowledgeFileRenameInput, UploadCapabilitiesInput

    operator = SimpleNamespace(user_id=20, tenant_id=2)
    adapter = module.AssistantSpaceAdapter(operator, frozenset({7}))
    owner = object()

    @asynccontextmanager
    async def repositories():
        yield SimpleNamespace(version="version", document="document", file="file")

    monkeypatch.setattr(application, "knowledge_repositories", repositories)
    monkeypatch.setattr(application, "_space_service", Mock(return_value=owner))
    rename = AsyncMock(return_value=SimpleNamespace(model_dump=Mock(return_value={"status": "pending"})))
    rename_factory = Mock(return_value=SimpleNamespace(rename=rename))
    monkeypatch.setattr(open_api_knowledge, "build_knowledge_space_rename_service", rename_factory)
    capabilities = AsyncMock(return_value={"status": "known", "supported_extensions": []})
    monkeypatch.setattr(knowledge_upload_capability_service, "get_target_upload_capabilities", capabilities)
    if operation == "rename":
        command = KnowledgeFileRenameInput(
            knowledge_id=7,
            resource_id=11,
            resource_type="file",
            name="new.txt",
            expected_name="old.txt",
            expected_parent_id=None,
            confirmed=True,
        )
        assert await adapter._execute("bisheng_knowledge_file_rename", command) == {"status": "pending"}
        assert rename_factory.call_args.kwargs["login_user"] is operator
        rename.assert_awaited_once_with(command)
        capabilities.assert_not_awaited()
    elif operation == "capabilities":
        command = UploadCapabilitiesInput(knowledge_id=7)
        assert (await adapter._execute("bisheng_knowledge_upload_capabilities", command))["status"] == "known"
        assert capabilities.await_args.kwargs["login_user"] is operator
        assert capabilities.await_args.kwargs["space_service_factory"]() is owner
        rename.assert_not_awaited()
    else:
        with pytest.raises(ValueError):
            await adapter._execute("unsupported", UploadCapabilitiesInput(knowledge_id=7))
