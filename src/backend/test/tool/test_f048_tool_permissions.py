"""F048 tool authorization contracts."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.permission import (
    InvalidCatalogActionError,
    PermissionFGAUnavailableError,
    PermissionInvalidResourceError,
)
from bisheng.common.errcode.tool import ToolTypeIsPresetError
from bisheng.permission.domain.services.permission_action_service import (
    PermissionActor,
)
from bisheng.tool.domain.models.gpts_tools import GptsToolsType
from bisheng.tool.domain.services.f048_tool_permission import (
    F048ToolPermissionAdapter,
    ToolPermissionRecord,
)
from bisheng.tool.domain.services.tool import (
    ToolResourceAuthorizationPort,
    ToolServices,
)


class _Loader:
    def __init__(self, records: tuple[ToolPermissionRecord, ...]):
        self.records = {record.resource_id: record for record in records}

    async def load_permission_record(self, resource_id):
        return self.records.get(resource_id)


class _Permission:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.error: Exception | None = None

    async def check_action(self, actor, target, action):
        self.calls.append(("check", (actor, target, action)))
        if self.error is not None:
            raise self.error
        return True

    async def batch_check_actions(self, actor, targets, action):
        self.calls.append(("batch", (actor, targets, action)))
        return tuple(True for _ in targets)

    async def authorize_created(self, **kwargs):
        self.calls.append(("create", kwargs))
        return {"status": "FINALIZED"}

    async def authorize_system_owned(self, **kwargs):
        self.calls.append(("system", kwargs))
        return {"status": "FINALIZED"}

    async def project_delete(self, **kwargs):
        self.calls.append(("delete", kwargs))
        return {"status": "FINALIZED"}


def _record(
    *,
    resource_id: str = "10",
    tenant_id: int = 5,
    status: str = "ACTIVE",
    preset: bool = False,
) -> ToolPermissionRecord:
    return ToolPermissionRecord(
        tenant_id=tenant_id,
        resource_id=resource_id,
        status=status,
        owner_user_id=None if preset else 7,
        permission_version=2,
        context_version=f"tool-{resource_id}-v2",
        preset=preset,
    )


def _actor(tenant_id: int = 5) -> PermissionActor:
    return PermissionActor(user_id=7, current_tenant_id=tenant_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "action",
    ("visible", "edit", "delete", "manage_permission"),
)
async def test_custom_tool_uses_exact_action(action) -> None:
    record = _record()
    permission = _Permission()
    adapter = F048ToolPermissionAdapter(
        loader=_Loader((record,)),
        permission=permission,
    )

    assert await adapter.check_action(
        resource_id="10",
        actor=_actor(),
        action=action,
    )
    assert permission.calls[0][1][2] == action


@pytest.mark.asyncio
async def test_tool_business_port_builds_verified_target() -> None:
    record = _record()
    adapter = F048ToolPermissionAdapter(
        loader=_Loader((record,)),
        permission=_Permission(),
    )
    port = ToolResourceAuthorizationPort(adapter)

    target = await port.resolve_permission_target(
        resource_id="10",
        actor=_actor(),
        action="visible",
    )

    assert target.resource_type == "tool"
    assert target.tenant_id == 5


@pytest.mark.asyncio
async def test_custom_tool_create_projects_protected_owner() -> None:
    record = _record()
    permission = _Permission()
    adapter = F048ToolPermissionAdapter(
        loader=_Loader((record,)),
        permission=permission,
    )

    await adapter.authorize_created(record=record, actor=_actor())

    create = permission.calls[0][1]
    assert create["mode"] == "CUSTOM"
    assert create["owner_user_id"] == 7
    assert create["protected"] is True


@pytest.mark.asyncio
async def test_preset_tool_create_projects_read_only_system_actions() -> None:
    preset = _record(preset=True)
    permission = _Permission()
    adapter = F048ToolPermissionAdapter(
        loader=_Loader((preset,)),
        permission=permission,
    )

    await adapter.authorize_created(record=preset, actor=_actor())

    system = permission.calls[0][1]
    assert system["action_codes"] == ("visible",)
    assert "owner_user_id" not in system


@pytest.mark.asyncio
@pytest.mark.parametrize("owner_user_id", [None, 7])
async def test_preset_tool_delegates_edit_without_granting_delete(owner_user_id) -> None:
    preset = replace(_record(preset=True), owner_user_id=owner_user_id)
    permission = _Permission()
    adapter = F048ToolPermissionAdapter(loader=_Loader((preset,)), permission=permission)
    for action in ("visible", "edit", "manage_permission"):
        assert await adapter.check_action(resource_id="10", actor=_actor(), action=action)
        assert permission.calls[-1][1][2] == action
    with pytest.raises(InvalidCatalogActionError):
        await adapter.check_action(resource_id="10", actor=_actor(), action="delete")


@pytest.mark.asyncio
async def test_fga_failure_does_not_fallback_to_legacy_tool_service() -> None:
    permission = _Permission()
    permission.error = PermissionFGAUnavailableError()
    adapter = F048ToolPermissionAdapter(
        loader=_Loader((_record(),)),
        permission=permission,
    )

    with pytest.raises(PermissionFGAUnavailableError):
        await adapter.check_action(
            resource_id="10",
            actor=_actor(),
            action="visible",
        )
    assert len(permission.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "record",
    (
        None,
        _record(tenant_id=6),
        _record(status="DELETED"),
    ),
)
async def test_invalid_tool_business_facts_fail_closed(record) -> None:
    adapter = F048ToolPermissionAdapter(
        loader=_Loader(tuple(row for row in (record,) if row is not None)),
        permission=_Permission(),
    )
    with pytest.raises(PermissionInvalidResourceError):
        await adapter.resolve_permission_target(
            resource_id="10",
            actor=_actor(),
            action="visible",
        )


@pytest.mark.asyncio
async def test_custom_tool_create_rejects_forged_preset_type() -> None:
    service = ToolServices(
        login_user=UserPayload(
            user_id=7,
            tenant_id=5,
            user_role=[],
        )
    )

    with pytest.raises(ToolTypeIsPresetError):
        await service.add_tools(SimpleNamespace(is_preset=1))


@pytest.mark.asyncio
async def test_refresh_mcp_requires_exact_edit_action(monkeypatch) -> None:
    tool_type = SimpleNamespace(id=10, name="MCP", type=10)
    require_action = AsyncMock()
    refresh = AsyncMock()
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_user_tool_type",
        AsyncMock(return_value=[tool_type]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_list_by_type",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.require_business_action",
        require_action,
    )
    monkeypatch.setattr(ToolServices, "refresh_mcp_tools", refresh)
    login_user = UserPayload(
        user_id=7,
        tenant_id=5,
        user_role=[],
    )

    assert await ToolServices(login_user=login_user).refresh_all_mcp() == []

    require_action.assert_awaited_once_with(
        login_user,
        resource_type="tool",
        resource_id=10,
        action="edit",
    )
    refresh.assert_awaited_once_with(tool_type, [])


@pytest.mark.asyncio
async def test_visible_tool_list_enumerates_ids_before_database_query(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_preset_child_keys",
        AsyncMock(return_value={}),
    )
    preset_tool_type = GptsToolsType(
        id=20,
        tenant_id=1,
        user_id=None,
        name="Preset",
        is_preset=1,
    )
    tool_type = GptsToolsType(
        id=10,
        tenant_id=1,
        user_id=7,
        name="API",
        is_preset=0,
    )
    list_visible = AsyncMock(return_value=SimpleNamespace(object_ids=("10",)))
    runtime = SimpleNamespace(list_visible_objects=list_visible)
    load_types = AsyncMock(return_value=[preset_tool_type, tool_type])
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_tenant_tool_type",
        load_types,
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_list_by_type",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.get_f048_runtime",
        AsyncMock(return_value=runtime),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.resolve_permission_actor",
        AsyncMock(return_value=_actor(tenant_id=1)),
    )
    login_user = UserPayload(
        user_id=7,
        tenant_id=1,
        user_role=[],
    )

    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.batch_check_business_actions",
        AsyncMock(return_value={"10": {"visible"}, "20": {"visible"}}),
    )
    result = await ToolServices(login_user=login_user).get_tool_list(action="visible")

    assert [item.id for item in result] == [20, 10]
    assert result[0].write is False
    assert result[0].delete is False
    list_visible.assert_awaited_once()
    assert load_types.await_args.kwargs["tool_type_ids"] == [10]
    assert load_types.await_args.kwargs["include_preset_without_id_filter"] is True


@pytest.mark.asyncio
async def test_visible_preset_tool_list_is_visible_to_regular_users(monkeypatch) -> None:
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_preset_child_keys",
        AsyncMock(return_value={}),
    )
    preset_tool_type = GptsToolsType(
        id=20,
        tenant_id=1,
        user_id=None,
        name="Preset",
        is_preset=1,
    )
    list_visible = AsyncMock()
    runtime = SimpleNamespace(list_visible_objects=list_visible)
    load_types = AsyncMock(return_value=[preset_tool_type])
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_tenant_tool_type",
        load_types,
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_list_by_type",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.get_f048_runtime",
        AsyncMock(return_value=runtime),
    )
    login_user = UserPayload(user_id=7, tenant_id=1, user_role=[])

    decisions = AsyncMock(return_value={"20": {"visible"}})
    monkeypatch.setattr("bisheng.tool.domain.services.tool.batch_check_business_actions", decisions)
    result = await ToolServices(login_user=login_user).get_tool_list(is_preset=1, action="visible")
    decisions.return_value = {}
    assert await ToolServices(login_user=login_user).get_tool_list(is_preset=1, action="visible") == []

    assert [item.id for item in result] == [20]
    assert result[0].write is False
    assert result[0].delete is False
    list_visible.assert_not_awaited()
    assert load_types.await_args.kwargs["is_preset"].value == 1


@pytest.mark.asyncio
async def test_use_tool_list_checks_only_requested_action(monkeypatch) -> None:
    tool_type = GptsToolsType(
        id=10,
        tenant_id=1,
        user_id=7,
        name="API",
        is_preset=0,
    )
    batch_actions = AsyncMock(return_value={"10": frozenset({"use"})})
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_tenant_tool_type",
        AsyncMock(return_value=[tool_type]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_list_by_type",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.batch_check_business_actions",
        batch_actions,
    )
    login_user = UserPayload(user_id=7, tenant_id=1, user_role=[])

    result = await ToolServices(login_user=login_user).get_tool_list(action="use")

    assert [item.id for item in result] == [10]
    assert batch_actions.await_args.kwargs["actions"] == ("use",)


@pytest.mark.parametrize("allowed", [True, False])
async def test_preset_config_requires_exact_edit_action(monkeypatch, allowed):
    row = GptsToolsType(id=10, tenant_id=5, name="Preset", is_preset=1, extra="{}")
    monkeypatch.setattr("bisheng.tool.domain.services.tool.get_current_tenant_id", lambda: 5)
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_one_tool_type", AsyncMock(return_value=row)
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_preset_child_keys", AsyncMock(return_value={})
    )
    authorize = AsyncMock(side_effect=None if allowed else UnAuthorizedError())
    monkeypatch.setattr("bisheng.tool.domain.services.tool.require_business_action", authorize)
    save = AsyncMock()
    monkeypatch.setattr("bisheng.tool.domain.services.tool.GptsToolsDao.update_tools_extra", save)
    user = UserPayload(user_id=7, tenant_id=5, user_role=[])
    service = ToolServices(login_user=user)
    if allowed:
        assert await service.update_tool_config(10, {"proxy": "https://proxy.example.test"})
        save.assert_awaited_once()
    else:
        with pytest.raises(UnAuthorizedError):
            await service.update_tool_config(10, {})
        save.assert_not_awaited()
    authorize.assert_awaited_once_with(user, resource_type="tool", resource_id=10, action="edit")


@pytest.mark.parametrize("foreign,deleted", [(True, False), (False, True)])
async def test_preset_config_rejects_invalid_target_before_authorization(monkeypatch, foreign, deleted):
    row = GptsToolsType(id=10, tenant_id=6 if foreign else 5, name="Preset", is_preset=1, is_delete=int(deleted))
    monkeypatch.setattr("bisheng.tool.domain.services.tool.get_current_tenant_id", lambda: 5)
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_one_tool_type", AsyncMock(return_value=row)
    )
    authorize = AsyncMock()
    monkeypatch.setattr("bisheng.tool.domain.services.tool.require_business_action", authorize)
    save = AsyncMock()
    monkeypatch.setattr("bisheng.tool.domain.services.tool.GptsToolsDao.update_tools_extra", save)
    user = UserPayload(user_id=7, tenant_id=5, user_role=[])
    with pytest.raises(UnAuthorizedError):
        await ToolServices(login_user=user).update_tool_config(10, {})
    authorize.assert_not_awaited()
    save.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_tool_checks_delete_then_projects_lifecycle(
    monkeypatch,
) -> None:
    tool_type = GptsToolsType(
        id=10,
        tenant_id=5,
        user_id=7,
        name="API",
        is_preset=0,
    )
    require_action = AsyncMock()
    adapter = SimpleNamespace(
        load_permission_record=AsyncMock(return_value=_record()),
        project_delete=AsyncMock(),
        cleanup_deleted=AsyncMock(),
    )
    delete_row = AsyncMock()
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_one_tool_type",
        AsyncMock(return_value=tool_type),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.delete_tool_type",
        delete_row,
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.require_business_action",
        require_action,
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.get_f048_resource_adapter",
        AsyncMock(return_value=adapter),
    )
    monkeypatch.setattr(
        "bisheng.permission.application.relation_api.is_tenant_admin",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(ToolServices, "delete_tool_hook", AsyncMock())
    login_user = UserPayload(
        user_id=7,
        tenant_id=5,
        user_role=[],
    )

    assert await ToolServices(login_user=login_user).delete_tools(10)

    require_action.assert_awaited_once_with(
        login_user,
        resource_type="tool",
        resource_id=10,
        action="delete",
    )
    adapter.project_delete.assert_awaited_once()
    delete_row.assert_awaited_once_with(10, tenant_id=5)


@pytest.mark.asyncio
async def test_legacy_visible_tool_list_includes_batch_actions(monkeypatch) -> None:
    tool_type = GptsToolsType(id=10, tenant_id=1, user_id=7, name="API", is_preset=0)
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_tenant_tool_type",
        AsyncMock(return_value=[tool_type]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_list_by_type",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.GptsToolsDao.aget_preset_child_keys",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.get_f048_runtime",
        AsyncMock(
            return_value=SimpleNamespace(
                list_visible_objects=AsyncMock(return_value=SimpleNamespace(object_ids=["10"]))
            )
        ),
    )
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.resolve_permission_actor",
        AsyncMock(return_value=SimpleNamespace(current_tenant_id=1)),
    )

    async def fake_batch(_user, *, resource_type, resource_ids, actions):
        assert resource_type == "tool"
        if tuple(actions) == ("visible",):
            return {"10": frozenset({"visible"})}
        assert tuple(actions) == ("edit", "delete", "manage_permission")
        return {"10": frozenset({"edit", "manage_permission"})}

    monkeypatch.setattr("bisheng.tool.domain.services.tool.batch_check_business_actions", fake_batch)
    login_user = UserPayload(user_id=7, tenant_id=1, user_role=[])

    result = await ToolServices(login_user=login_user).get_tool_list(
        is_preset=0, action="visible", include_management=True
    )

    assert len(result) == 1
    assert result[0].actions == ["edit", "manage_permission"]
    assert result[0].write is True
    assert result[0].delete is False
