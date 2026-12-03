"""覆盖 AC: AC-05, AC-06, AC-08, AC-10, AC-39, AC-40: legacy global identity counts."""

from contextlib import contextmanager
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session

from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    get_current_tenant_id,
    is_tenant_filter_bypassed,
    tenant_execution_scope,
)
from bisheng.user.domain.models.user import User


def test_global_creation_export_does_not_infer_current_or_first_membership(monkeypatch):
    from bisheng.user.application.global_user_telemetry import iter_global_user_creations
    from bisheng.user.domain.repositories import global_user_telemetry as repository

    engine = create_engine("sqlite://")
    User.__table__.create(engine)  # No UserTenant table: membership joins cannot pass unnoticed.
    start, end = datetime(2026, 12, 1), datetime(2026, 12, 2)
    with bypass_tenant_filter(), Session(engine) as session:
        for uid, at, disabled in [(41, start, 0), (42, start, 1), (43, end, 0)]:
            session.add(
                User(user_id=uid, user_name=f"review-user-{uid}", password="fixture", create_time=at, delete=disabled)
            )
        session.commit()

    @contextmanager
    def sessions():
        assert get_current_tenant_id() == 1 and not is_tenant_filter_bypassed()
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(repository, "get_sync_db_session", sessions)
    try:
        with tenant_execution_scope(6), bypass_tenant_filter():
            rows = list(iter_global_user_creations(start, end, page_size=1))
            assert get_current_tenant_id() == 6 and is_tenant_filter_bypassed()
        assert [row["user_id"] for row in rows] == [41, 42]
        assert all(row["tenant_id"] == 1 and row["statistics_scope"] == "global_identities" for row in rows)
        assert all(set(row) == {"tenant_id", "statistics_scope", "user_id", "user_name", "create_time"} for row in rows)
    finally:
        engine.dispose()


@pytest.mark.parametrize("changes", [{"page_size": 0}, {"page_size": True}, {"page_size": 1001}])
def test_global_user_export_rejects_invalid_page_bounds(changes):
    from bisheng.user.application.global_user_telemetry import iter_global_user_creations

    with pytest.raises(ValueError):
        list(iter_global_user_creations(datetime(2026, 12, 1), datetime(2026, 12, 2), **changes))
