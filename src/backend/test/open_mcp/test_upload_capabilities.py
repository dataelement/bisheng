"""Upload capability contract and authorization regressions for Issue 151."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.open_mcp import application, contracts
from bisheng.open_mcp.registry import TOOL_REGISTRY


def test_upload_capabilities_is_a_read_only_tool_with_explicit_contract():
    definition = TOOL_REGISTRY.get("bisheng_knowledge_upload_capabilities")
    assert definition is not None, "Missing target-scoped upload capability tool"
    assert definition.scope == "knowledge:read"
    assert definition.annotations.readOnlyHint is True
    command = definition.input_model(knowledge_id=7, parent_id=9)
    assert command.knowledge_id == 7
    assert command.parent_id == 9
    assert "supported_extensions" in definition.output_model.model_fields


async def test_capability_query_checks_read_permission_without_granting_upload(monkeypatch):
    query = getattr(application, "get_upload_capabilities", None)
    assert query is not None, "Missing shared capability application adapter"
    user = SimpleNamespace(user_id=12, tenant_id=9)
    row = SimpleNamespace(id=7, type=3, tenant_id=9)
    monkeypatch.setattr(application, "get_open_api_operator_async", AsyncMock(return_value=user))
    monkeypatch.setattr(application, "get_current_tenant_id", lambda: 9)
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_upload_capability_service.get_current_tenant_id", lambda: 9
    )
    monkeypatch.setattr(application.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=row))
    owner = SimpleNamespace(
        _require_read_permission=AsyncMock(return_value=row),
        _get_folder_for_action=AsyncMock(return_value=SimpleNamespace(id=9)),
        _require_action=AsyncMock(),
        authorize_upload_stage=AsyncMock(),
    )
    monkeypatch.setattr(application, "_space_service", Mock(return_value=owner))
    from bisheng.knowledge.domain.services import upload_type_policy

    monkeypatch.setattr(upload_type_policy, "current_upload_extensions", lambda: ("txt", "pdf"))
    command = contracts.UploadCapabilitiesInput(knowledge_id=7, parent_id=9)
    answer = await query(request=object(), command=command, version_repo=None, doc_repo=None, file_repo=None)
    assert answer.supported_extensions == ["txt", "pdf"]
    assert answer.status == "known"
    assert answer.schema_version == 1
    owner._require_read_permission.assert_awaited_once_with(7)
    owner._require_action.assert_awaited_once_with("folder", 9, "visible")
    owner.authorize_upload_stage.assert_not_awaited()


@pytest.mark.parametrize("actor_tenant,target_tenant,current_tenant", [(8, 9, 9), (9, 8, 9), (9, 9, None)])
async def test_wrong_tenant_never_reads_upload_rules(monkeypatch, actor_tenant, target_tenant, current_tenant):
    from bisheng.knowledge.domain.services import knowledge_upload_capability_service as service

    monkeypatch.setattr(service, "get_current_tenant_id", lambda: current_tenant)
    monkeypatch.setattr(
        service.KnowledgeDao,
        "aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=7, type=3, tenant_id=target_tenant)),
    )
    rules = Mock()
    monkeypatch.setattr(service, "upload_capabilities", rules)
    owner = Mock()
    with pytest.raises(Exception) as error:
        await service.get_target_upload_capabilities(
            login_user=SimpleNamespace(tenant_id=actor_tenant),
            knowledge_id=7,
            parent_id=None,
            space_service_factory=owner,
        )
    assert error.value.status_code == 404
    rules.assert_not_called()
    owner.assert_not_called()


@pytest.mark.parametrize(
    "resource_type,parent_id,expected_error", [(0, None, None), (1, None, None), (0, 9, 400), (2, None, 10962)]
)
async def test_library_capabilities_use_library_read_authorization(
    monkeypatch, resource_type, parent_id, expected_error
):
    from bisheng.knowledge.domain.services import knowledge_upload_capability_service as service

    monkeypatch.setattr(service, "get_current_tenant_id", lambda: 9)
    monkeypatch.setattr(
        service.KnowledgeDao,
        "aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=7, user_id=12, type=resource_type, tenant_id=9)),
    )
    read = AsyncMock()
    monkeypatch.setattr(service.KnowledgeService.permission_service, "ensure_knowledge_read_async", read)
    rules = Mock(return_value={"status": "known", "supported_extensions": []})
    monkeypatch.setattr(service, "upload_capabilities", rules)
    kwargs = {
        "login_user": SimpleNamespace(tenant_id=9),
        "knowledge_id": 7,
        "parent_id": parent_id,
        "space_service_factory": Mock(),
    }
    if expected_error:
        with pytest.raises(Exception) as error:
            await service.get_target_upload_capabilities(**kwargs)
        assert error.value.status_code == expected_error
        rules.assert_not_called()
    else:
        assert await service.get_target_upload_capabilities(**kwargs) == {"status": "known", "supported_extensions": []}
        read.assert_awaited_once()


async def test_new_tool_dispatch_uses_the_explicit_contract(monkeypatch):
    from contextlib import asynccontextmanager

    from bisheng.open_mcp.tools import execute_tool

    @asynccontextmanager
    async def repositories():
        yield application.Repositories(version=None, document=None, file=None)

    result = contracts.UploadCapabilitiesData(
        knowledge_id=7, parent_id=None, resource_type=3, supported_extensions=[], rule_version="fixture"
    )
    facade = AsyncMock(return_value=result)
    monkeypatch.setattr(application, "knowledge_repositories", repositories)
    monkeypatch.setattr(application, "get_upload_capabilities", facade)
    assert await execute_tool("bisheng_knowledge_upload_capabilities", {"knowledge_id": 7}) == result
    assert isinstance(facade.await_args.kwargs["command"], contracts.UploadCapabilitiesInput)


async def test_unreadable_target_never_reads_upload_rules(monkeypatch):
    from fastapi import HTTPException

    from bisheng.knowledge.domain.services import knowledge_upload_capability_service as service

    monkeypatch.setattr(service, "get_current_tenant_id", lambda: 9)
    monkeypatch.setattr(
        service.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(id=7, type=3, tenant_id=9))
    )
    rules = Mock()
    monkeypatch.setattr(service, "upload_capabilities", rules)
    owner = SimpleNamespace(_require_read_permission=AsyncMock(side_effect=HTTPException(403)))
    with pytest.raises(HTTPException) as error:
        await service.get_target_upload_capabilities(
            login_user=SimpleNamespace(tenant_id=9),
            knowledge_id=7,
            parent_id=None,
            space_service_factory=lambda: owner,
        )
    assert error.value.status_code == 403
    rules.assert_not_called()
