"""Login-time audit rows are written before any tenant context exists.

They must name the user's home tenant explicitly; otherwise ``tenant_id`` and
``operator_tenant_id`` stay NULL and ``AuditLogDao._visible_for_tenant`` hides
every login row from child-tenant admins and from a super admin's tenant view.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng.api.services import audit_log as audit_module
from bisheng.api.services.audit_log import AuditLogService
from bisheng.core.context.tenant import DEFAULT_TENANT_ID
from bisheng.user.domain.services import user as user_module

UserService = user_module.UserService


@pytest.fixture
def inserted(monkeypatch):
    rows = []
    monkeypatch.setattr(audit_module.AuditLogDao, "insert_audit_logs", lambda logs: rows.extend(logs))
    return rows


def test_successful_login_row_names_the_users_home_tenant(monkeypatch, inserted):
    monkeypatch.setattr(audit_module.UserGroupDao, "get_user_group", lambda _uid: [])
    login_user = SimpleNamespace(user_id=7, user_name="alice", tenant_id=5)

    AuditLogService.user_login(login_user, "1.2.3.4")

    (row,) = inserted
    assert (row.event_type, row.tenant_id, row.operator_tenant_id) == ("user_login", 5, 5)


def test_login_failure_row_names_the_users_home_tenant(monkeypatch, inserted):
    monkeypatch.setattr(user_module, "get_request_ip", lambda _r: "1.2.3.4", raising=False)
    monkeypatch.setattr(
        "bisheng.database.models.tenant.UserTenantDao.get_active_user_tenant",
        Mock(return_value=SimpleNamespace(tenant_id=5)),
    )

    UserService._audit_login_failure(Mock(), account="alice", reason="密码错误", user_id=7)

    (row,) = inserted
    assert (row.event_type, row.tenant_id, row.operator_tenant_id) == ("user_login", 5, 5)


def test_unknown_account_failure_has_no_tenant_to_attribute(monkeypatch, inserted):
    lookup = Mock()
    monkeypatch.setattr("bisheng.database.models.tenant.UserTenantDao.get_active_user_tenant", lookup)

    UserService._audit_login_failure(Mock(), account="nobody", reason="账号不存在")

    (row,) = inserted
    assert (row.tenant_id, row.operator_tenant_id) == (None, None)
    lookup.assert_not_called()


def test_automatic_lockout_is_on_the_users_tenant_and_operated_by_root(monkeypatch, inserted):
    monkeypatch.setattr(
        "bisheng.database.models.tenant.UserTenantDao.get_active_user_tenant",
        Mock(return_value=SimpleNamespace(tenant_id=5)),
    )

    UserService._audit_auto_forbid(Mock(), SimpleNamespace(user_id=7, user_name="alice"))

    (row,) = inserted
    assert (row.event_type, row.tenant_id, row.operator_tenant_id) == ("forbid_user", 5, DEFAULT_TENANT_ID)


def test_home_tenant_lookup_failure_still_writes_the_row(monkeypatch, inserted):
    monkeypatch.setattr(
        "bisheng.database.models.tenant.UserTenantDao.get_active_user_tenant",
        Mock(side_effect=RuntimeError("db down")),
    )

    UserService._audit_login_failure(Mock(), account="alice", reason="密码错误", user_id=7)

    (row,) = inserted
    assert row.tenant_id is None
