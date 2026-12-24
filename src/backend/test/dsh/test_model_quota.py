"""Actual per-model allowance regression; no reservation and no rate-limiting semantics."""

from sqlmodel import Session, select

from bisheng.dsh.domain.models.user_policy import DshUserPolicy
from bisheng.dsh.domain.repositories.usage import DshUsageRepository
from test.dsh.test_quota_admission import running
from test.dsh.test_quota_settlement import terminal
from test.dsh.test_usage_repository import usage_db as usage_db


def test_sql_estimate_remaining_is_per_model_and_preserves_removed_model_usage(usage_db):
    with Session(usage_db) as session, session.begin():
        policy = session.scalar(select(DshUserPolicy).where(DshUserPolicy.user_id == 20))
        policy.version, policy.monthly_token_limit = 1, 1000
        session.add(
            DshUserPolicy(
                tenant_id=2, user_id=20, model_id=5, enabled=1, version=1, monthly_token_limit=100, updated_by=1
            )
        )
        repo = DshUsageRepository(session)
        repo.project_batch([terminal(running(4), amount=1200), terminal(running(5), amount=20)])
    with Session(usage_db) as session, session.begin():
        repo = DshUsageRepository(session)
        value = repo.persisted_usage(20, "2026-09")
        assert (value["used"], value["limit"], value["remaining"]) == (1220, 1100, 80)
        assert value["model_limits"] == {"4": 1000, "5": 100}
        policy = session.scalar(select(DshUserPolicy).where(DshUserPolicy.user_id == 20))
        policy.enabled = 0
    with Session(usage_db) as session:
        value = DshUsageRepository(session).persisted_usage(20, "2026-09")
        assert (value["used"], value["limit"], value["remaining"]) == (1220, 100, 80)
        assert value["models"] == {"4": 1200, "5": 20}
        assert value["model_limits"] == {"5": 100}
