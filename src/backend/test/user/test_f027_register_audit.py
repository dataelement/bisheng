"""F027 AC-10: self-registration leaves one register_user row operated by the new user."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.api.services.audit_log import AuditLogService
from bisheng.user.domain.models.user import UserCreate
from bisheng.user.domain.services import user as users
from bisheng.user.domain.services.account_identity_service import AccountIdentityService


@pytest.fixture
def rows(monkeypatch):
    calls = []
    monkeypatch.setattr(AuditLogService, "record", lambda **kw: calls.append(kw))
    monkeypatch.setattr(
        users, "settings", SimpleNamespace(get_from_db=lambda _: False, multi_tenant=SimpleNamespace(enabled=False))
    )
    monkeypatch.setattr(users.LegacyRBACSyncService, "sync_user_auth_created", AsyncMock())
    monkeypatch.setattr(users.UserService, "decrypt_md5_password_strict", lambda _: "hash")
    monkeypatch.setattr(users.UserService, "_resolve_registration_tenant_id", AsyncMock(return_value=1))
    for helper in (
        "_ensure_user_default_tenant_association",
        "_ensure_user_guest_department_membership",
        "areconcile_first_user_dashboard_permissions",
    ):
        monkeypatch.setattr(users.UserService, helper, AsyncMock())
    return calls


def _payload():
    return UserCreate(user_name="newbie", external_id="newbie-id", password="ciphertext")


async def test_register_writes_row_as_new_user(monkeypatch, rows):
    async def persist(row, *, bootstrap):
        row.user_id = 42
        return row

    monkeypatch.setattr(AccountIdentityService, "acreate_local", AsyncMock(side_effect=persist))
    await users.UserService.user_register(_payload())
    assert len(rows) == 1
    row = rows[0]
    assert (row["event_type"], row["operator_id"], row["operator_name"], row["object_id"]) == (
        "register_user",
        42,
        "newbie",
        "42",
    )
    assert row["note"] == "来源=自助注册；结果=成功"


async def test_failed_register_writes_no_row(monkeypatch, rows):
    monkeypatch.setattr(AccountIdentityService, "acreate_local", AsyncMock(side_effect=RuntimeError("duplicate")))
    with pytest.raises(RuntimeError):
        await users.UserService.user_register(_payload())
    assert rows == []
