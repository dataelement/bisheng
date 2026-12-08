"""Current identity adapter delegates to existing user and membership lookups."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from bisheng.dsh.domain.repositories.identities import CurrentIdentityRecords


async def test_current_membership_and_deleted_user_are_not_cached(monkeypatch):
    from bisheng.database.models.tenant import TenantDao, UserTenantDao
    from bisheng.user.domain.models.user import UserDao

    user = SimpleNamespace(
        user_id=1001, user_name="alice", external_id="account.alice", delete=0, dsh_profile_version=3
    )
    membership = SimpleNamespace(tenant_id=2, status="active", is_active=1)
    monkeypatch.setattr(UserDao, "aget_user", AsyncMock(return_value=user))
    monkeypatch.setattr(UserTenantDao, "aget_active_user_tenant", AsyncMock(return_value=membership))
    monkeypatch.setattr(UserTenantDao, "aget_user_tenant", AsyncMock(return_value=None))
    monkeypatch.setattr(
        TenantDao, "aget_by_id", AsyncMock(return_value=SimpleNamespace(status="active", tenant_name="Team"))
    )
    records = CurrentIdentityRecords()
    identity = await records.get("2", "1001")
    assert identity.active
    assert identity.external_id == "account.alice"
    assert await records.get("3", "1001") is None
    user.delete = 1
    assert not (await records.get("2", "1001")).active
    membership.status = "disabled"
    assert not (await records.get("2", "1001")).tenant_active


async def test_switched_tenant_active_membership_is_accepted(monkeypatch):
    from bisheng.database.models.tenant import TenantDao, UserTenantDao
    from bisheng.user.domain.models.user import UserDao

    user = SimpleNamespace(user_id=840, user_name="admin", external_id=None, delete=0, dsh_profile_version=1)
    home_membership = SimpleNamespace(tenant_id=1, status="active", is_active=1)
    switched_membership = SimpleNamespace(tenant_id=69, status="active", is_active=None)
    monkeypatch.setattr(UserDao, "aget_user", AsyncMock(return_value=user))
    monkeypatch.setattr(UserTenantDao, "aget_active_user_tenant", AsyncMock(return_value=home_membership))
    monkeypatch.setattr(
        UserTenantDao,
        "aget_user_tenant",
        AsyncMock(side_effect=lambda uid, tid: switched_membership if (uid, tid) == (840, 69) else None),
    )
    monkeypatch.setattr(
        TenantDao, "aget_by_id", AsyncMock(return_value=SimpleNamespace(status="active", tenant_name="Tenant69"))
    )
    records = CurrentIdentityRecords()
    identity = await records.get("69", "840")
    assert identity is not None and identity.active and identity.tenant_active
    assert await records.get("70", "840") is None
    switched_membership.status = "disabled"
    assert not (await records.get("69", "840")).tenant_active
