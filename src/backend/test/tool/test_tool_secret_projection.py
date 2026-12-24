"""Tool response secrets must not leak or overwrite saved execution secrets."""

import json
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.tool.domain.const import ToolPresetType
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType, GptsToolsTypeRead
from bisheng.tool.domain.services import tool
from bisheng.tool.domain.services.read_projection import MASK

pytestmark = pytest.mark.mock

CANARY = "synthetic-api-key-DO-NOT-EXPOSE"


@pytest.fixture(autouse=True)
def preset_child_identity_boundary(monkeypatch):
    # These tests isolate config projection; action authorization is covered separately.
    monkeypatch.setattr(tool, "require_business_action", AsyncMock())
    monkeypatch.setattr(tool.GptsToolsDao, "aget_preset_child_keys", AsyncMock(return_value={}))


@pytest.mark.parametrize("action", ["use", "visible"])
@pytest.mark.parametrize("editable", [False, True])
@pytest.mark.parametrize("include_management", [False, True])
@pytest.mark.parametrize("kind,identity_key", [(ToolPresetType.API, "operationId"), (ToolPresetType.MCP, "name")])
async def test_tool_list_masks_api_key_on_response_copy(
    monkeypatch, editable, action, kind, identity_key, include_management
):
    from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService

    row = GptsToolsType(
        id=11,
        name="Shared tool",
        user_id=8,
        tenant_id=1,
        is_preset=kind.value,
        api_key=CANARY,
        extra=json.dumps({"api_key": CANARY}),
        openapi_schema=json.dumps({"mcpServers": {"x": {"headers": {"Authorization": CANARY}}}}),
    )
    child = GptsTools(
        id=12,
        type=11,
        name="显示名称",
        tool_key="0" * 32,
        is_preset=kind.value,
        extra=json.dumps({identity_key: "lookupRecord", "api_key": CANARY, "internal": "hidden"}),
    )
    before = deepcopy(row.model_dump()), deepcopy(child.model_dump())
    monkeypatch.setattr(tool.GptsToolsDao, "aget_tenant_tool_type", AsyncMock(return_value=[row]))
    monkeypatch.setattr(tool.GptsToolsDao, "aget_list_by_type", AsyncMock(return_value=[child]))

    permission_calls = []

    async def permissions(*_args, actions, **_kwargs):
        permission_calls.append(actions)
        return {"11": frozenset(actions if editable else set(actions) - {"edit"})}

    monkeypatch.setattr(tool, "batch_check_business_actions", permissions)
    from types import SimpleNamespace

    monkeypatch.setattr(tool, "resolve_permission_actor", AsyncMock(return_value=SimpleNamespace(current_tenant_id=1)))
    monkeypatch.setattr(
        tool,
        "get_f048_runtime",
        AsyncMock(
            return_value=SimpleNamespace(
                list_visible_objects=AsyncMock(return_value=SimpleNamespace(object_ids=["11"]))
            )
        ),
    )
    result = await tool.ToolServices(
        login_user=UserPayload(user_id=4, user_name="reader", tenant_id=1, user_role=[])
    ).get_tool_list(action=action, include_management=include_management)
    if not include_management:
        assert permission_calls == [(action,)]
        assert result[0].actions is None
    assert CANARY not in json.dumps([x.model_dump() for x in result], default=str)
    assert WorkCapabilitiesService._named_tools({12: result[0].children[0]}) == {"lookuprecord": [12]}
    assert result[0].api_key == "********"
    assert row.model_dump() == before[0]
    assert child.model_dump() == before[1]
    if include_management and action == "visible" and editable:
        assert "mcpServers" in result[0].openapi_schema
        assert "********" in result[0].openapi_schema
    else:
        assert result[0].openapi_schema == ""
        assert result[0].extra == "{}"
        assert json.loads(result[0].children[0].extra) == {identity_key: "lookupRecord"}


@pytest.mark.parametrize("submitted,expected", [("********", CANARY), ("replacement-key", "replacement-key"), ("", "")])
async def test_masked_api_key_update_preserves_saved_secret(monkeypatch, submitted, expected):
    saved = GptsToolsType(id=11, name="Shared tool", user_id=8, tenant_id=1, api_key=CANARY)
    req = GptsToolsTypeRead(id=11, name="Updated", api_key=submitted, children=[])
    monkeypatch.setattr(tool.GptsToolsDao, "aget_list_by_type", AsyncMock(return_value=[]))
    write = AsyncMock()
    monkeypatch.setattr(tool.GptsToolsDao, "update_tool_type", write)
    await tool.ToolServices._update_gpts_tools(saved, req)
    assert saved.api_key == expected
    assert write.call_args.args[0].api_key == expected


def test_nested_mask_roundtrip_restores_only_secret_fields_without_mutation():
    from bisheng.tool.domain.services.read_projection import mask_configuration, restore_masked_configuration

    original = {"servers": [{"Authorization": CANARY, "config": {"db_password": CANARY}, "name": "old"}]}
    before = deepcopy(original)
    projected = mask_configuration(original)
    assert CANARY not in json.dumps(projected)
    projected["servers"][0]["name"] = "new"
    restored = restore_masked_configuration(projected, original)
    assert restored["servers"][0]["Authorization"] == CANARY
    assert restored["servers"][0]["config"]["db_password"] == CANARY
    assert restored["servers"][0]["name"] == "new"
    assert original == before


async def test_preset_config_mask_roundtrip_keeps_nested_list_secrets(monkeypatch):
    saved = GptsToolsType(
        id=11,
        name="Preset",
        is_preset=ToolPresetType.PRESET.value,
        extra=json.dumps({"servers": [{"api_key": CANARY}]}),
    )
    monkeypatch.setattr(tool.GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=saved))
    write = AsyncMock()
    monkeypatch.setattr(tool.GptsToolsDao, "update_tools_extra", write)
    service = tool.ToolServices(login_user=UserPayload(user_id=1, tenant_id=1, user_role=[], is_global_super=True))
    await service.update_tool_config(11, {"servers": [{"api_key": "********"}]})
    assert json.loads(write.call_args.args[1])["servers"][0]["api_key"] == CANARY


async def test_authorized_mcp_update_restores_mask_before_schema_discovery(monkeypatch):
    schema = {"mcpServers": {"server": {"url": "https://example.invalid/mcp", "headers": {"Authorization": CANARY}}}}
    saved = GptsToolsType(
        id=11,
        name="MCP",
        tenant_id=1,
        is_preset=ToolPresetType.MCP.value,
        openapi_schema=json.dumps(schema),
        api_key=CANARY,
    )
    request_schema = deepcopy(schema)
    request_schema["mcpServers"]["server"]["headers"]["Authorization"] = "********"
    req = GptsToolsTypeRead(
        id=11,
        name="MCP",
        is_preset=ToolPresetType.MCP.value,
        openapi_schema=json.dumps(request_schema),
        api_key=MASK,
        children=[],
    )
    monkeypatch.setattr(tool.GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=saved))
    monkeypatch.setattr(tool.GptsToolsDao, "get_one_tool_type_by_name", AsyncMock(return_value=saved))
    monkeypatch.setattr(tool.GptsToolsDao, "aget_list_by_type", AsyncMock(return_value=[]))
    monkeypatch.setattr(tool.GptsToolsDao, "update_tool_type", AsyncMock())
    authorize = AsyncMock()
    monkeypatch.setattr(tool, "require_business_action", authorize)
    discovery = AsyncMock()
    monkeypatch.setattr(tool.ToolServices, "parse_mcp_schema", discovery)
    monkeypatch.setattr(tool.ToolServices, "update_tool_hook", AsyncMock())
    service = tool.ToolServices(login_user=UserPayload(user_id=8, tenant_id=1, user_role=[]))
    result = await service.update_tools(req)
    authorize.assert_awaited_once()
    assert json.loads(discovery.call_args.args[0]) == schema
    assert saved.api_key == CANARY
    assert json.loads(saved.openapi_schema) == schema
    assert CANARY not in json.dumps(result.model_dump(), default=str)
    assert req.api_key == "********"
    assert json.loads(req.openapi_schema) == request_schema


async def test_partial_preset_update_merges_nested_config_without_data_loss(monkeypatch):
    old = {"config": {"local": {"endpoint": "https://example.invalid", "api_key": CANARY, "keep": 1}}, "other": True}
    saved = GptsToolsType(id=11, name="Preset", is_preset=ToolPresetType.PRESET.value, extra=json.dumps(old))
    monkeypatch.setattr(tool.GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=saved))
    write = AsyncMock()
    monkeypatch.setattr(tool.GptsToolsDao, "update_tools_extra", write)
    submitted = {"config": {"local": {"api_key": "********", "new_field": 2}}}
    service = tool.ToolServices(login_user=UserPayload(user_id=1, tenant_id=1, user_role=[], is_global_super=True))
    await service.update_tool_config(11, submitted)
    result = json.loads(write.call_args.args[1])
    assert result == {
        "config": {"local": {"endpoint": "https://example.invalid", "api_key": CANARY, "keep": 1, "new_field": 2}},
        "other": True,
    }
    assert json.loads(saved.extra) == old
    assert submitted["config"]["local"]["api_key"] == "********"


async def test_partial_preset_secret_explicit_clear_preserves_omitted_fields(monkeypatch):
    old = {"config": {"api_key": CANARY, "keep": {"endpoint": "https://example.invalid"}}, "other": True}
    saved = GptsToolsType(
        id=11, name="Preset", tenant_id=1, is_preset=ToolPresetType.PRESET.value, extra=json.dumps(old)
    )
    monkeypatch.setattr(tool.GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=saved))
    write = AsyncMock()
    monkeypatch.setattr(tool.GptsToolsDao, "update_tools_extra", write)
    service = tool.ToolServices(login_user=UserPayload(user_id=1, tenant_id=1, user_role=[], is_global_super=True))
    with tenant_execution_scope(1):
        await service.update_tool_config(11, {"config": {"api_key": ""}})
    assert json.loads(write.call_args.args[1]) == {**old, "config": {**old["config"], "api_key": ""}}
    assert json.loads(saved.extra) == old


@pytest.mark.parametrize("old", ["[]", '"text"', "not-json", "null"])
async def test_malformed_stored_preset_config_rejects_before_write(monkeypatch, old):
    saved = GptsToolsType(id=11, name="Preset", is_preset=ToolPresetType.PRESET.value, extra=old)
    monkeypatch.setattr(tool.GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=saved))
    write = AsyncMock()
    monkeypatch.setattr(tool.GptsToolsDao, "update_tools_extra", write)
    service = tool.ToolServices(login_user=UserPayload(user_id=1, tenant_id=1, user_role=[], is_global_super=True))
    with pytest.raises(ValueError):
        await service.update_tool_config(11, {"config": {"api_key": "********"}})
    write.assert_not_awaited()


@pytest.mark.parametrize("config,seconds", [({}, 1800), ({"max_runtime_s": 10}, 10)])
def test_executor_description_uses_limit_without_exposing_config(config, seconds):
    child = GptsTools(id=12, name="代码执行器", tool_key="bisheng_code_interpreter", desc="600 秒")
    row = GptsToolsTypeRead(
        id=11, name="代码执行器", is_preset=ToolPresetType.PRESET.value, extra=json.dumps(config), children=[child]
    )
    view = tool.tool_read_view(row, include_configuration=False)
    assert f"最多运行 {seconds} 秒" in view.children[0].desc
    assert view.extra == "{}"
    assert child.desc == "600 秒"


@pytest.mark.parametrize(
    "target",
    ["https://other.invalid", "http://service.invalid", "https://service.invalid:443", "https://service.invalid/v2"],
)
async def test_saved_key_cannot_follow_a_changed_service(monkeypatch, target):
    from bisheng.common.errcode.tool import ToolCredentialTargetChangedError

    saved = GptsToolsType(id=11, name="API", tenant_id=1, server_host="https://service.invalid", api_key=CANARY)
    req = GptsToolsTypeRead(id=11, name="Renamed", server_host=target, api_key=MASK, auth_method=1)
    write = AsyncMock()
    monkeypatch.setattr(tool.GptsToolsDao, "update_tool_type", write)
    monkeypatch.setattr(tool.GptsToolsDao, "aget_list_by_type", AsyncMock(return_value=[]))
    with pytest.raises(ToolCredentialTargetChangedError):
        await tool.ToolServices._update_gpts_tools(saved, req)
    write.assert_not_awaited()
    assert saved.server_host == "https://service.invalid" and saved.api_key == CANARY

    req.api_key = "new-key"
    await tool.ToolServices._update_gpts_tools(saved, req)
    assert saved.server_host == target and saved.api_key == "new-key"


async def test_saved_key_requires_relative_operation_path():
    saved = GptsToolsType(id=11, name="API", tenant_id=1, server_host="https://service.invalid", api_key=CANARY)
    child = GptsTools(name="lookup", tool_key="lookup", desc="", extra=json.dumps({"path": "invalid"}))
    req = GptsToolsTypeRead(id=11, name="API", server_host=saved.server_host, api_key=MASK, children=[child])
    with pytest.raises(tool.ToolDestinationDeniedError):
        await tool.ToolServices._update_gpts_tools(saved, req)


async def test_mcp_credentials_are_bound_before_discovery(monkeypatch):
    from bisheng.common.errcode.tool import ToolCredentialTargetChangedError

    schema = {"mcpServers": {"main": {"url": "https://service.invalid/mcp", "headers": {"Authorization": CANARY}}}}
    saved = GptsToolsType(
        id=11,
        name="MCP",
        tenant_id=1,
        is_preset=ToolPresetType.MCP.value,
        openapi_schema=json.dumps(schema),
        server_host="https://service.invalid/mcp",
    )
    changed = deepcopy(schema)
    server = changed["mcpServers"]["main"]
    server["url"] = "https://other.invalid/mcp"
    server["headers"]["Authorization"] = "********"
    req = GptsToolsTypeRead(
        id=11, name="MCP", is_preset=saved.is_preset, openapi_schema=json.dumps(changed), server_host=saved.server_host
    )
    monkeypatch.setattr(tool.GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=saved))
    monkeypatch.setattr(tool.GptsToolsDao, "get_one_tool_type_by_name", AsyncMock(return_value=saved))
    monkeypatch.setattr(tool.GptsToolsDao, "aget_list_by_type", AsyncMock(return_value=[]))
    write, discovery = AsyncMock(), AsyncMock()
    monkeypatch.setattr(tool.GptsToolsDao, "update_tool_type", write)
    monkeypatch.setattr(tool.ToolServices, "parse_mcp_schema", discovery)
    monkeypatch.setattr(tool.ToolServices, "update_tool_hook", AsyncMock())
    service = tool.ToolServices(login_user=UserPayload(user_id=8, tenant_id=1, user_role=[]))
    with pytest.raises(ToolCredentialTargetChangedError):
        await service.update_tools(req)
    discovery.assert_not_awaited()
    write.assert_not_awaited()
    assert json.loads(saved.openapi_schema) == schema

    server["headers"]["Authorization"] = "replacement"
    req.openapi_schema = json.dumps(changed)
    req.server_host = server["url"]
    result = await service.update_tools(req)
    assert json.loads(discovery.call_args.args[0]) == changed
    assert json.loads(saved.openapi_schema) == changed
    assert "replacement" not in result.openapi_schema


async def test_api_description_edit_retains_usable_saved_key(monkeypatch):
    saved = GptsToolsType(
        id=11,
        name="API",
        tenant_id=1,
        user_id=8,
        server_host="https://service.invalid",
        api_key=CANARY,
        auth_method=1,
        auth_type="bearer",
    )
    operation = GptsTools(id=42, name="lookup", tool_key="lookup", desc="", extra=json.dumps({"path": "/lookup"}))
    req = GptsToolsTypeRead(
        id=11,
        name="Renamed",
        description="Edited",
        server_host=saved.server_host,
        auth_method=1,
        auth_type="bearer",
        api_key=MASK,
        children=[operation],
    )
    monkeypatch.setattr(tool.GptsToolsDao, "aget_list_by_type", AsyncMock(return_value=[operation]))
    monkeypatch.setattr(tool.GptsToolsDao, "update_tool_type", AsyncMock())
    await tool.ToolServices._update_gpts_tools(saved, req)
    assert saved.name == "Renamed" and saved.description == "Edited"
    params = tool.OpenApiSchema.parse_openapi_tool_params(
        operation.name,
        operation.desc,
        operation.extra,
        saved.server_host,
        saved.auth_method,
        saved.auth_type,
        saved.api_key,
    )
    assert params["headers"] == {"Authorization": f"Bearer {CANARY}"}
    assert params["url"] == "https://service.invalid"
