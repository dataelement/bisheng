"""F027 AC-06: role menu save leaves one update_role row listing added/removed menus."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bisheng.api.services.audit_log import AuditLogService
from bisheng.common.errcode.role import RoleNotFoundError
from bisheng.role.domain.services import role_service as module
from bisheng.role.domain.services.role_service import RoleService

ADMIN = SimpleNamespace(user_id=1, user_name="admin", is_admin=lambda: True)


@pytest.fixture
def rows(monkeypatch):
    calls = []
    monkeypatch.setattr(AuditLogService, "record", lambda **kw: calls.append(kw))
    monkeypatch.setattr(RoleService, "_check_role_permission", AsyncMock())
    monkeypatch.setattr(RoleService, "_ensure_role_mutation_access", AsyncMock())
    store = MagicMock()
    store.menu = AsyncMock(return_value=[SimpleNamespace(third_id="build"), SimpleNamespace(third_id="system_config")])
    store.update = AsyncMock()
    monkeypatch.setattr(module, "RoleDefinitionRepository", store)
    return calls


async def test_menu_update_writes_row(monkeypatch, rows):
    role = SimpleNamespace(id=15, role_name="Editor", role_type="tenant")
    monkeypatch.setattr(module.RoleDao, "aget_role_by_id", AsyncMock(return_value=role))
    await RoleService.update_menu(15, ["knowledge", "model"], ADMIN)
    assert len(rows) == 1
    row = rows[0]
    assert (row["event_type"], row["object_type"], row["object_id"], row["object_name"]) == (
        "update_role",
        "role_conf",
        "15",
        "Editor",
    )
    assert row["note"] == "菜单权限；新增=knowledge,model；移除=build；结果=成功"


async def test_missing_role_writes_no_row(monkeypatch, rows):
    monkeypatch.setattr(module.RoleDao, "aget_role_by_id", AsyncMock(return_value=None))
    with pytest.raises(RoleNotFoundError):
        await RoleService.update_menu(15, ["build"], ADMIN)
    assert rows == []
