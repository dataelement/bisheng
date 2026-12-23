"""F006 T204: the tool-group usage-mode interface."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.tool import ToolUsageModeMigratingError, ToolUsageModeReadOnlyError
from bisheng.core.context.tenant import current_tenant_id, set_current_tenant_id
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao, GptsToolsTypeRead
from bisheng.tool.domain.repositories.tool_usage_mode import ToolUsageModeRepository
from bisheng.tool.domain.services import user_availability
from bisheng.tool.domain.services.tool import ToolServices

USER = UserPayload(user_id=7, user_name="admin", user_role=[], tenant_id=5)


@pytest.fixture
def tenant5():
    token = set_current_tenant_id(5)
    yield
    current_tenant_id.reset(token)


@pytest.fixture
def phase(monkeypatch):
    state = {"phase": "modes"}

    async def marker(tenant_id):
        return state["phase"]

    monkeypatch.setattr(user_availability, "_aread_marker", marker)
    return state


@pytest.fixture
def audit(monkeypatch):
    record = Mock()
    monkeypatch.setattr("bisheng.api.services.audit_log.AuditLogService.record", record)
    return record


def _group(**kw):
    values = {"id": 3, "tenant_id": 5, "is_delete": 0, "is_preset": 1, "name": "天眼查"}
    values.update(kw)
    return SimpleNamespace(**values)


def _patch_dao(monkeypatch, group, keys=frozenset({"tianyancha_search"})):
    monkeypatch.setattr(GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=group))
    monkeypatch.setattr(GptsToolsDao, "aget_preset_child_keys", AsyncMock(return_value={group.id: set(keys)}))


def test_route_requires_tenant_admin():
    from bisheng.tool.api.tool import router

    route = next(r for r in router.routes if r.path.endswith("/usage-mode"))
    assert route.methods == {"PATCH"}
    assert [d.call for d in route.dependant.dependencies] == [UserPayload.get_tenant_admin_user]


async def test_sets_mode_and_writes_audit(tenant5, phase, audit, monkeypatch):
    group = _group()
    _patch_dao(monkeypatch, group)
    updated = _group(default_checked=0, auto_enabled=1)
    aset = AsyncMock(return_value=updated)
    monkeypatch.setattr(ToolUsageModeRepository, "aset", aset)
    result = await ToolServices(login_user=USER).set_usage_mode(3, "auto")
    assert result == {"tool_type_id": 3, "usage_mode": "auto", "default_checked": 0, "auto_enabled": 1}
    aset.assert_awaited_once_with(3, "auto")
    assert audit.call_args.kwargs["object_id"] == "3"


async def test_row_of_another_tenant_is_read_only(tenant5, phase, monkeypatch):
    _patch_dao(monkeypatch, _group(tenant_id=1))
    monkeypatch.setattr(ToolUsageModeRepository, "aset", AsyncMock())
    with pytest.raises(ToolUsageModeReadOnlyError):
        await ToolServices(login_user=USER).set_usage_mode(3, "default")
    ToolUsageModeRepository.aset.assert_not_awaited()


async def test_knowledge_search_is_rejected(tenant5, phase, monkeypatch):
    _patch_dao(monkeypatch, _group(), keys={"bisheng_knowledge_search"})
    monkeypatch.setattr(ToolUsageModeRepository, "aset", AsyncMock())
    with pytest.raises(ToolUsageModeReadOnlyError):
        await ToolServices(login_user=USER).set_usage_mode(3, "auto")


@pytest.mark.parametrize("value", [None, "unknown"])
async def test_before_phase_a_returns_migrating(tenant5, phase, monkeypatch, value):
    phase["phase"] = value
    _patch_dao(monkeypatch, _group())
    monkeypatch.setattr(ToolUsageModeRepository, "aset", AsyncMock())
    with pytest.raises(ToolUsageModeMigratingError):
        await ToolServices(login_user=USER).set_usage_mode(3, "default")
    ToolUsageModeRepository.aset.assert_not_awaited()


async def test_create_ignores_usage_mode_in_body(tenant5, monkeypatch):
    req = GptsToolsTypeRead(
        name="api", is_preset=0, openapi_schema="{}", children=[], auto_enabled=1, default_checked=1
    )
    monkeypatch.setattr(ToolServices, "parse_openapi_schema", AsyncMock())
    monkeypatch.setattr(GptsToolsDao, "get_one_tool_type_by_name", AsyncMock(return_value=None))
    seen = {}

    async def insert(row):
        seen.update(default_checked=row.default_checked, auto_enabled=row.auto_enabled)
        raise RuntimeError("stop after insert")

    monkeypatch.setattr(GptsToolsDao, "insert_tool_type", insert)
    with pytest.raises(RuntimeError):
        await ToolServices(login_user=USER).add_tools(req)
    assert seen == {"default_checked": 0, "auto_enabled": 0}


@pytest.mark.parametrize(
    "tenant, super_, child_admin, expected",
    [(1, True, False, True), (1, False, True, False), (5, False, True, True), (5, False, False, False)],
)
async def test_list_rows_report_editability(monkeypatch, tenant, super_, child_admin, expected):
    token = set_current_tenant_id(tenant)
    try:
        monkeypatch.setattr(
            "bisheng.common.permission_identity.check_tenant_admin", AsyncMock(return_value=child_admin)
        )
        own = GptsToolsTypeRead(id=1, name="own", tenant_id=tenant, is_preset=0, default_checked=1, children=[])
        shared = GptsToolsTypeRead(id=2, name="shared", tenant_id=99, is_preset=0, auto_enabled=1, children=[])
        user = UserPayload(user_id=USER.user_id, tenant_id=tenant, user_role=[], is_global_super=super_)
        rows = await ToolServices(login_user=user).with_usage_modes([own, shared])
    finally:
        current_tenant_id.reset(token)
    assert [(r["usage_mode"], r["usage_mode_editable"]) for r in rows] == [("default", expected), ("auto", False)]


async def test_summary_includes_usage_mode_without_management_actions(tenant5, monkeypatch):
    from bisheng.tool.api.tool import get_tool_list

    row = GptsToolsTypeRead(id=1, name="own", tenant_id=5, is_preset=0, default_checked=1, children=[])
    listing = AsyncMock(return_value=[row])
    monkeypatch.setattr(ToolServices, "get_tool_list", listing)
    monkeypatch.setattr(ToolServices, "_is_tenant_admin", AsyncMock(return_value=True))
    result = await get_tool_list(view="summary", login_user=USER)
    listing.assert_awaited_once_with(None, "visible", include_management=False)
    assert result.data[0]["usage_mode"] == "default"
    assert result.data[0]["usage_mode_editable"] is True
    assert not {"actions", "write", "delete"}.intersection(result.data[0])
