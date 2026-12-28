"""Real ASGI upload/discovery routes with isolated identity and storage ports."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.open_endpoints.api.endpoints import filelib
from test.open_api import test_file_upload_validation as validation
from test.open_api.test_dependencies import service_account_principal

upload_api = validation.upload_api

pytestmark = pytest.mark.usefixtures("configured_upload_type_source")


@pytest.mark.parametrize("resource_type", [0, 1, 3])
async def test_direct_http_unsupported_type_has_no_cache_registration_or_tasks(upload_api, resource_type):
    upload_api.lookup.return_value.type = resource_type
    response = await upload_api.client.post(
        "/api/v2/filelib/file/7",
        files={"file": ("payload.exe", b"fixture", "application/pdf")},
        headers={"Authorization": "Bearer fixture"},
    )
    assert response.status_code == 400
    assert response.json()["status_code"] == 10914
    upload_api.save.assert_not_called()
    upload_api.process.assert_not_awaited()
    upload_api.add_file.assert_not_awaited()


async def test_http_authorization_failure_precedes_type_policy(upload_api, monkeypatch):
    from bisheng.common.errcode.http_error import UnAuthorizedError
    from bisheng.knowledge.domain.services import upload_type_policy

    monkeypatch.setattr(
        filelib.KnowledgeService.permission_service,
        "ensure_knowledge_write_async",
        AsyncMock(side_effect=UnAuthorizedError()),
    )
    rules = Mock()
    monkeypatch.setattr(upload_type_policy, "current_upload_extensions", rules)
    response = await upload_api.client.post(
        "/api/v2/filelib/file/7",
        files={"file": ("payload.exe", b"fixture")},
        headers={"Authorization": "Bearer fixture"},
    )
    assert response.status_code == 403
    rules.assert_not_called()
    upload_api.save.assert_not_called()


async def test_http_capabilities_are_read_only_target_scoped(upload_api, monkeypatch):
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_upload_capability_service.get_current_tenant_id", lambda: 9
    )
    read = AsyncMock()
    monkeypatch.setattr(filelib.KnowledgeService.permission_service, "ensure_knowledge_read_async", read)
    upload_api.validate.return_value = service_account_principal(scopes=frozenset({"knowledge:read"}))
    upload_api.app.dependency_overrides[filelib.get_knowledge_file_repository] = lambda: None
    response = await upload_api.client.get(
        "/api/v2/filelib/upload_capabilities",
        params={"knowledge_id": 7},
        headers={"Authorization": "Bearer fixture"},
    )
    assert response.status_code == 200
    result = response.json()["data"]
    assert result["schema_version"] == 1 and result["status"] == "known"
    assert result["knowledge_id"] == 7 and result["parent_id"] is None
    assert "pdf" in result["supported_extensions"] and "mp4" not in result["supported_extensions"]
    assert set(result) == {
        "schema_version",
        "status",
        "knowledge_id",
        "parent_id",
        "resource_type",
        "supported_extensions",
        "filename_rule",
        "rule_version",
    }
    read.assert_awaited_once()
    upload_api.save.assert_not_called()


async def test_one_time_ticket_unsupported_upload_burns_ticket_without_staging(upload_api, monkeypatch):
    from bisheng.bootstrap import open_api_knowledge as bootstrap
    from bisheng.open_api.domain.scopes import UPLOAD_ONCE_SCOPE

    principal = SimpleNamespace(actor_kind="natural_person", has_scope=lambda scope: scope == UPLOAD_ONCE_SCOPE)
    monkeypatch.setattr(filelib, "get_current_open_api_principal", lambda: principal)
    monkeypatch.setattr(filelib, "_require_resolved_tenant", Mock())
    upload_api.lookup.return_value.type = 3
    enforce = AsyncMock()
    revoke = AsyncMock()
    stage = AsyncMock()
    monkeypatch.setattr(bootstrap, "enforce_upload_ticket", enforce)
    monkeypatch.setattr(bootstrap, "revoke_upload_credential", revoke)
    monkeypatch.setattr(filelib, "build_knowledge_space_upload_stage_service", stage)
    response = await upload_api.client.post(
        "/api/v2/filelib/file/7",
        files={"file": ("payload.exe", b"fixture")},
        headers={"Authorization": "Bearer fixture"},
    )
    assert response.status_code == 400 and response.json()["status_code"] == 10914
    enforce.assert_awaited_once()
    revoke.assert_awaited_once_with(principal)
    stage.assert_not_awaited()
    upload_api.add_file.assert_not_awaited()
