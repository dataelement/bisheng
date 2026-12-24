"""Builder detail reads an explicit visible grant, or an effective edit decision."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from bisheng.api.services import flow as service
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.database.models.flow import Flow, FlowType


def _flow() -> Flow:
    return Flow(
        id="app-1",
        name="other",
        user_id=2,
        tenant_id=7,
        flow_type=FlowType.WORKFLOW.value,
        data={"nodes": [], "edges": []},
    )


def _patch(monkeypatch, decide):
    monkeypatch.setattr(service.FlowDao, "aget_flow_by_id", AsyncMock(return_value=_flow()))
    monkeypatch.setattr(service.FlowService, "get_logo_share_link_async", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "check_business_action", decide)


@pytest.mark.asyncio
async def test_detail_opens_on_edit_when_visible_grant_is_absent(monkeypatch):
    calls = []

    async def decide(*_args, **kwargs):
        calls.append(kwargs["action"])
        return kwargs["action"] == "edit"

    _patch(monkeypatch, decide)
    result = await service.FlowService.get_one_flow(object(), "app-1")

    assert result.data["id"] == "app-1"
    assert calls == ["visible", "edit", "share"]


@pytest.mark.asyncio
async def test_detail_stays_denied_without_visible_or_edit(monkeypatch):
    calls = []

    async def deny(*_args, **kwargs):
        calls.append(kwargs["action"])
        return False

    _patch(monkeypatch, deny)
    with pytest.raises(UnAuthorizedError):
        await service.FlowService.get_one_flow(object(), "app-1")

    assert calls == ["visible", "edit"]


@pytest.mark.asyncio
async def test_detail_keeps_an_explicit_visible_grant(monkeypatch):
    calls = []

    async def decide(*_args, **kwargs):
        calls.append(kwargs["action"])
        return kwargs["action"] == "visible"

    _patch(monkeypatch, decide)
    result = await service.FlowService.get_one_flow(object(), "app-1")

    assert result.data["id"] == "app-1"
    assert calls == ["visible", "edit", "share"]


@pytest.mark.parametrize("access", ["visible", "share", "edit", "read_scope"])
async def test_workflow_read_projects_only_for_non_editors(monkeypatch, access):
    from bisheng.api.v1 import flows, workflow
    from bisheng.open_endpoints.api.endpoints import flow as open_flow
    from test.public_endpoints.test_public_secret_projection import CANARY, graph

    async def decide(*args, action, **kwargs):
        if access == "share":
            return False
        return action in {"visible", "share"} or access in {"edit", "read_scope"}

    _patch(monkeypatch, decide)
    row = service.FlowDao.aget_flow_by_id.return_value
    row.data = graph()
    share = SimpleNamespace(meta_data={"flowId": row.id}, resource_id="chat") if access == "share" else None
    if access == "read_scope":
        row.id = UUID(int=1).hex
        monkeypatch.setattr(open_flow, "get_open_api_operator", object)
        response = await open_flow.get_flow(SimpleNamespace(client=SimpleNamespace(host="test")), UUID(row.id))
    else:
        endpoint = flows.read_flow if share else workflow.read_flow
        response = await endpoint(flow_id=row.id, login_user=object(), share_link=share)
    assert (CANARY in response.model_dump_json()) == (access == "edit")
    assert response.data["can_share"] is (access != "share")
    assert response.data["data"]["nodes"][1]["data"]["group_params"][0]["params"][0]["key"] == "user_input"
    assert row.data == graph()


@pytest.mark.parametrize("editable", [True, False])
async def test_history_config_requires_edit_on_parent(monkeypatch, editable):
    from bisheng.api.v1 import workflow
    from test.public_endpoints.test_public_secret_projection import CANARY, graph

    version = service.FlowVersion(id=42, name="saved", flow_id="app-1", data=graph())
    user = object()
    monkeypatch.setattr(service.FlowVersionDao, "get_version_by_id", Mock(return_value=version))
    monkeypatch.setattr(service, "require_business_action", AsyncMock())
    monkeypatch.setattr(service, "check_business_action", AsyncMock(return_value=editable))
    response = await workflow.get_version_info(login_user=user, version_id=42)
    service.require_business_action.assert_awaited_once_with(
        user, resource_type="workflow", resource_id="app-1", action="visible"
    )
    service.check_business_action.assert_awaited_once_with(
        user, resource_type="workflow", resource_id="app-1", action="edit"
    )
    assert (CANARY in response.model_dump_json()) == editable
    assert response.data.id == 42
    assert version.data == graph()


async def test_copy_source_requires_direct_access_and_clears_configuration(monkeypatch):
    from bisheng.api.v1 import workflow

    row = _flow()
    secret = "synthetic-credential"
    params = [
        {"key": "sql_agent", "value": {"open": True, "db_password": secret, "db_username": secret}},
        {"key": "apiKey", "value": secret},
        {"key": "prompt", "value": "keep me"},
        {"key": "code", "value": "print(123)"},
        {"type": "password", "default": secret, "value": secret},
    ]
    row.data = {"nodes": [{"data": {"group_params": [{"params": params}]}}], "edges": [], "source": secret}
    row.is_shared = True
    user = object()
    _patch(monkeypatch, AsyncMock())
    service.FlowDao.aget_flow_by_id.return_value = row
    require = AsyncMock(side_effect=UnAuthorizedError())
    monkeypatch.setattr(service, "require_business_action", require)
    with pytest.raises(UnAuthorizedError):
        await workflow.get_copy_source(login_user=user, flow_id=row.id)
    require.assert_awaited_once_with(user, resource_type="workflow", resource_id=row.id, action="visible")
    require.side_effect = None
    result = await workflow.get_copy_source(login_user=user, flow_id=row.id)
    assert secret not in result.model_dump_json()
    assert {"status", "is_shared", "user_id", "id"}.isdisjoint(result.data)
    copied = result.data["data"]["nodes"][0]["data"]["group_params"][0]["params"]
    assert copied[0]["value"] == {"open": True, "db_password": "", "db_username": ""}
    assert copied[1]["value"] == ""
    assert copied[2:4] == params[2:4]
    assert params[0]["value"]["db_password"] == secret
