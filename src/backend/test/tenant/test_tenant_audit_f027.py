"""F027 AC-13/14: tenant update / quota / delete / enable and admin grant/revoke write one v2 audit row."""

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# UserService is lazy-imported by the tenant service and pulls minio; stub it like the disable tests do.
_USER_SERVICE_MODULE = "bisheng.user.domain.services.user"
if _USER_SERVICE_MODULE not in sys.modules:
    _stub = MagicMock()
    _stub.UserService.ainvalidate_jwt_after_account_disabled = AsyncMock()
    sys.modules[_USER_SERVICE_MODULE] = _stub

from bisheng.tenant.domain.services import tenant_service as m  # noqa: E402

BASE = "bisheng.tenant.domain.services.tenant_service"
LOGIN = SimpleNamespace(user_id=99, user_name="super", tenant_id=1)


def _tenant(status="active", quota=None):
    t = MagicMock()
    t.id = 5
    t.tenant_name = "子公司A"
    t.status = status
    t.quota_config = quota
    t.model_dump.return_value = {"id": 5}
    return t


@pytest.fixture
def audit():
    with patch(f"{BASE}.AuditLogDao.ainsert_v2", new_callable=AsyncMock) as a:
        yield a


async def test_update_tenant_audits_changed_fields(audit):
    from bisheng.tenant.domain.schemas.tenant_schema import TenantUpdate

    with patch(f"{BASE}.TenantDao.aupdate_tenant", AsyncMock(return_value=_tenant())):
        await m.TenantService.aupdate_tenant(5, TenantUpdate(tenant_name="子公司A"), LOGIN)
    audit.assert_awaited_once()
    kw = audit.await_args.kwargs
    assert kw["action"] == "tenant.update"
    assert (kw["tenant_id"], kw["target_type"], kw["target_id"]) == (5, "tenant", "5")
    assert (kw["operator_id"], kw["operator_name"], kw["operator_tenant_id"]) == (99, "super", 1)
    assert kw["object_name"] == "子公司A"
    assert kw["metadata"] == {"fields": ["tenant_name"]}


async def test_update_missing_tenant_writes_nothing(audit):
    from bisheng.common.errcode.tenant import TenantNotFoundError
    from bisheng.tenant.domain.schemas.tenant_schema import TenantUpdate

    with patch(f"{BASE}.TenantDao.aupdate_tenant", AsyncMock(return_value=None)):
        with pytest.raises(TenantNotFoundError):
            await m.TenantService.aupdate_tenant(5, TenantUpdate(tenant_name="xx"), LOGIN)
    audit.assert_not_awaited()


async def test_set_quota_audits_old_and_new(audit):
    from bisheng.tenant.domain.schemas.tenant_schema import TenantQuotaUpdate

    with (
        patch("bisheng.role.domain.services.quota_service.QuotaService.validate_quota_config"),
        patch(f"{BASE}.TenantDao.aget_by_id", AsyncMock(return_value=_tenant(quota={"storage_gb": 1}))),
        patch(f"{BASE}.TenantDao.aupdate_tenant", AsyncMock(return_value=_tenant(quota={"storage_gb": 2}))),
    ):
        await m.TenantService.aset_quota(5, TenantQuotaUpdate(quota_config={"storage_gb": 2}), LOGIN)
    kw = audit.await_args.kwargs
    assert kw["action"] == "tenant.quota_update"
    assert kw["metadata"] == {"old_quota": {"storage_gb": 1}, "new_quota": {"storage_gb": 2}}


async def test_delete_tenant_audits_name_captured_before_delete(audit):
    with (
        patch(f"{BASE}.UserDepartmentDao.acount_users_by_tenant_subtree", AsyncMock(return_value=0)),
        patch(f"{BASE}.TenantDao.aget_by_id", AsyncMock(return_value=_tenant())),
        patch(f"{BASE}.UserTenantDao.adelete_by_tenant", AsyncMock()),
        patch("bisheng.database.models.department.DepartmentDao.adelete_by_tenant", AsyncMock(), create=True),
        patch(f"{BASE}.get_redis_client", AsyncMock(return_value=AsyncMock())),
        patch.object(m.TenantService, "_apply_tenant_permissions", AsyncMock()),
        patch(f"{BASE}.TenantDao.adelete_tenant", AsyncMock()),
    ):
        await m.TenantService.adelete_tenant(5, LOGIN)
    kw = audit.await_args.kwargs
    assert (kw["action"], kw["object_name"]) == ("tenant.delete", "子公司A")


async def test_delete_tenant_with_users_writes_nothing(audit):
    from bisheng.common.errcode.tenant import TenantHasUsersError

    with patch(f"{BASE}.UserDepartmentDao.acount_users_by_tenant_subtree", AsyncMock(return_value=3)):
        with pytest.raises(TenantHasUsersError):
            await m.TenantService.adelete_tenant(5, LOGIN)
    audit.assert_not_awaited()


async def test_admin_grant_audits_target_user(audit):
    with (
        patch(
            "bisheng.user.domain.models.user.UserDao.aget_user",
            AsyncMock(return_value=SimpleNamespace(user_name="张三")),
        ),
        patch(f"{BASE}.TenantDao.aget_by_id", AsyncMock(return_value=_tenant())),
    ):
        await m.aaudit_tenant_admin_change(LOGIN, m.TenantAuditAction.ADMIN_GRANT, 5, 42)
    kw = audit.await_args.kwargs
    assert kw["action"] == "tenant.admin_grant"
    assert (kw["target_type"], kw["target_id"], kw["object_name"]) == ("user", "42", "张三")
    assert kw["metadata"]["tenant_id"] == 5


async def test_audit_failure_only_logs(audit):
    audit.side_effect = RuntimeError("db down")
    await m.aaudit_tenant_action(LOGIN, m.TenantAuditAction.ENABLE, tenant_id=5, object_name="子公司A")


async def test_grant_endpoint_skips_audit_when_service_fails():
    from bisheng.common.errcode.tenant_fga import RootTenantAdminNotAllowedError
    from bisheng.tenant.api.endpoints import tenant_admin as ep

    with (
        patch.object(
            ep.TenantAdminService, "grant_tenant_admin", AsyncMock(side_effect=RootTenantAdminNotAllowedError())
        ),
        patch.object(ep, "aaudit_tenant_admin_change", AsyncMock()) as change,
    ):
        await ep.grant_tenant_admin(1, ep.TenantAdminGrant(user_id=42), LOGIN)
    change.assert_not_awaited()


async def test_revoke_endpoint_audits_on_success():
    from bisheng.tenant.api.endpoints import tenant_admin as ep

    with (
        patch.object(ep.TenantAdminService, "revoke_tenant_admin", AsyncMock()),
        patch.object(ep, "aaudit_tenant_admin_change", AsyncMock()) as change,
    ):
        await ep.revoke_tenant_admin(5, 42, LOGIN)
    change.assert_awaited_once_with(LOGIN, m.TenantAuditAction.ADMIN_REVOKE, 5, 42)
