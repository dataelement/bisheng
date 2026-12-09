"""F027 AC-11: exporting audit or session logs writes one row whose note lists the filters."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from bisheng.api.v1 import audit as endpoint_mod
from test.audit.conftest import make_user_payload


@pytest.fixture
def record(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(endpoint_mod.AuditLogService, "record", mock)
    return mock


@pytest.fixture
def admin():
    return make_user_payload(user_id=3, is_admin=True, is_global_super=True)


async def test_audit_export_records_filters(monkeypatch, record, admin):
    monkeypatch.setattr(endpoint_mod.AuditLogService, "export_audit_log", AsyncMock(return_value=([{}, {}], 2)))

    await endpoint_mod.export_audit_logs(
        group_ids=[],
        operator_ids=[3],
        start_time=datetime(2026, 12, 1),
        end_time=datetime(2026, 12, 7),
        system_id=None,
        event_type="user_login",
        target_app_id=None,
        tenant_id=None,
        dept_ids=[],
        include_descendants=True,
        include_none=False,
        include_unrecorded=False,
        note=None,
        login_user=admin,
    )

    record.assert_called_once()
    kw = record.call_args.kwargs
    assert kw["event_type"] == "export_audit_log"
    assert (kw["system_id"], kw["object_type"]) == ("system", "none")
    assert kw["operator_id"] == 3
    assert kw["note"] == (
        "筛选=时间 2026-12-01 00:00:00~2026-12-07 00:00:00, 操作人=3, 行为=user_login;条数=2;结果=成功"
    )


async def test_session_export_records_filters(monkeypatch, record, admin):
    monkeypatch.setattr(endpoint_mod.AuditLogService, "get_session_messages", AsyncMock(return_value=[{}]))

    await endpoint_mod.get_session_messages(
        login_user=admin,
        flow_ids=[],
        user_ids=[],
        group_ids=[],
        start_date=None,
        end_date=None,
        feedback=None,
        sensitive_status=0,
        dept_ids=[],
        include_descendants=True,
        include_none=False,
        include_unrecorded=False,
        usage_type="daily",
    )

    kw = record.call_args.kwargs
    assert kw["event_type"] == "export_session_log"
    assert kw["note"] == "筛选=审核状态=0, 类型=daily;条数=1;结果=成功"


async def test_failed_export_writes_nothing(monkeypatch, record, admin):
    monkeypatch.setattr(endpoint_mod.AuditLogService, "get_session_messages", AsyncMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        await endpoint_mod.get_session_messages(
            login_user=admin,
            flow_ids=[],
            user_ids=[],
            group_ids=[],
            start_date=None,
            end_date=None,
            feedback=None,
            sensitive_status=None,
            dept_ids=[],
            include_descendants=True,
            include_none=False,
            include_unrecorded=False,
            usage_type=None,
        )
    record.assert_not_called()
