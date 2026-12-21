from contextlib import contextmanager

import pytest
from sqlmodel import Session

from bisheng.dsh.domain.repositories.usage import DshUsageRepository
from bisheng.dsh.domain.services.automatic_quota_recovery import AutomaticQuotaRecovery
from bisheng.dsh.infrastructure.quota_redis import QuotaRejected
from bisheng.dsh.infrastructure.usage_index_backfill import backfill_quota_recovery_inventory
from test.dsh.test_tool_billing_ledger import _model_event, _tool_event
from test.dsh.test_tool_billing_ledger import ledger_db as ledger_db
from test.dsh.test_tool_billing_ledger import quota as quota


@contextmanager
def repository_scope(engine):
    with Session(engine) as session, session.begin():
        yield DshUsageRepository(session)


async def test_recovery_uses_index_without_full_scan_and_preserves_unlimited_cost(quota, ledger_db, monkeypatch):
    """AC-02 and AC-04: recover using indexed keys and separate personal deductions."""
    base, month = f"{quota.prefix}:{{2:20}}", "2026-11"
    assert (await backfill_quota_recovery_inventory(quota.redis, prefix=quota.prefix, apply=True))["ready"]

    async def disable_scan(*args, **kwargs):
        pytest.fail("Quota runtime must not scan the Redis database")

    monkeypatch.setattr(quota.redis, "scan", disable_scan)
    with repository_scope(ledger_db) as repository:
        repository.project_batch(
            [
                _model_event(billed_tokens=300, counts_toward_allowance=False),
                _tool_event(billed_tokens=700, counts_toward_allowance=True),
            ]
        )
    recovery = AutomaticQuotaRecovery(
        quota, lambda: repository_scope(ledger_db), billing_timezone="Asia/Shanghai", background=True
    )
    with pytest.raises(QuotaRejected, match="recovery_in_progress"):
        await recovery.ensure(2, 20, month)
    assert await quota.redis.hget(base + ":gate", "state") == "FROZEN"
    assert await recovery.dispatch() == 1
    assert await quota.redis.hget(base + f":month:{month}", "used") == "700"
    assert await recovery.healthy(base, month)
    # Fixture teardown scans only the isolated test namespace.
    monkeypatch.undo()


async def test_recovery_validates_sql_receipt_head_and_deduplicates(quota, ledger_db, monkeypatch):
    """AC-05: a SQL-only terminal committed after the snapshot keeps the user frozen."""
    base, month = f"{quota.prefix}:{{2:20}}", "2026-11"
    assert (await backfill_quota_recovery_inventory(quota.redis, prefix=quota.prefix, apply=True))["ready"]
    late = _model_event(billed_tokens=150, counts_toward_allowance=True)
    recovery = AutomaticQuotaRecovery(
        quota, lambda: repository_scope(ledger_db), billing_timezone="Asia/Shanghai", background=True
    )
    original = recovery._snapshot

    def late_receipt(user_id):
        snapshot = original(user_id)
        with repository_scope(ledger_db) as repository:
            repository.persist_quota_receipt(late)
        return snapshot

    monkeypatch.setattr(recovery, "_snapshot", late_receipt)
    with pytest.raises(QuotaRejected, match="recovery_in_progress"):
        await recovery.ensure(2, 20, month)
    assert await recovery.dispatch(max_users=1) == 0
    assert await quota.redis.hget(base + ":gate", "state") == "FROZEN"
    monkeypatch.setattr(recovery, "_snapshot", original)
    with repository_scope(ledger_db) as repository:
        repository.persist_quota_receipt(late)
        assert repository.quota_receipt_head(20) == 1
    await quota.redis.zadd(recovery.work, {base: 0})
    assert await recovery.dispatch() == 1
    assert await quota.redis.hget(base + f":month:{month}", "used") == "150"
    assert await quota.redis.hget(base + ":gate", "applied_sql_seq") == "1"


async def test_tool_redelivery_after_redis_cleanup_uses_durable_receipt(quota, ledger_db):
    """AC-05: cleanup of the Redis snapshot cannot turn a replay into a new charge."""
    from bisheng.dsh.domain.services.projection import DshProjectionService

    base, month = f"{quota.prefix}:{{2:20}}", "2026-11"
    await backfill_quota_recovery_inventory(quota.redis, prefix=quota.prefix, apply=True)

    def scope():
        return repository_scope(ledger_db)

    recovery = AutomaticQuotaRecovery(quota, scope, billing_timezone="Asia/Shanghai", background=True)
    with pytest.raises(QuotaRejected, match="recovery_in_progress"):
        await recovery.ensure(2, 20, month)
    assert await recovery.dispatch() == 1
    quota.recovery = recovery
    event = _tool_event(billed_tokens=200, counts_toward_allowance=True)
    await quota.stage_tool_usage(event)
    await quota.record_tool_usage(event)
    projection = DshProjectionService(quota, scope, consumer="recovery-test")
    await projection.project_batch(2, 20)
    key = base + ":request:" + event.request_id
    await quota.redis.hset(key, "sql_confirmed_ms", "0")
    assert await projection.cleanup_batch(2, 20, retention_seconds=1) == 1
    await quota.stage_tool_usage(event)
    await quota.record_tool_usage(event)
    assert await quota.redis.hget(base + f":month:{month}", "used") == "200"
    assert not await quota.redis.hexists(base + ":tool_settlements", event.request_id)


async def test_desktop_balance_reports_persisted_then_live_after_recovery(quota, ledger_db, monkeypatch):
    """AC-02 and AC-06: the real HTTP usage path stays bounded while recovery runs in the worker."""
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import httpx
    from fastapi import FastAPI

    from bisheng.dsh.api.dependencies import get_runtime
    from bisheng.dsh.api.endpoints import models
    from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository
    from bisheng.dsh.domain.services.usage import DshUsageService
    from bisheng.dsh.runtime import ModelRuntime
    from test.dsh.test_model_service import principal

    month = datetime.now(UTC).strftime("%Y-%m")
    await backfill_quota_recovery_inventory(quota.redis, prefix=quota.prefix, apply=True)
    with repository_scope(ledger_db) as repository:
        repository.project_batch(
            [
                _model_event(usage_month=month, billed_tokens=800, counts_toward_allowance=False),
                _tool_event(usage_month=month, billed_tokens=200, counts_toward_allowance=True),
            ]
        )

    def scope():
        return repository_scope(ledger_db)

    async def read_policy(user_id):
        with scope() as repository:
            return UnifiedPolicyRepository(repository.session).effective(user_id)

    async def persisted(user_id, usage_month):
        with scope() as repository:
            return repository.persisted_usage(user_id, usage_month)

    settings = SimpleNamespace(billing_timezone="UTC")
    runtime = SimpleNamespace(
        settings=settings,
        sessions=SimpleNamespace(record_activity=AsyncMock()),
        access=SimpleNamespace(authenticate=AsyncMock(return_value=principal())),
    )
    quota.recovery = AutomaticQuotaRecovery(quota, scope, billing_timezone="UTC", background=True)
    model_runtime = ModelRuntime(None, DshUsageService(quota), quota, settings)
    monkeypatch.setattr(models, "get_model_runtime", AsyncMock(return_value=model_runtime))
    monkeypatch.setattr(models, "read_policy", read_policy)
    monkeypatch.setattr(models, "read_persisted_usage", persisted)
    app = FastAPI()
    app.include_router(models.router, prefix="/api/v1")
    app.dependency_overrides[get_runtime] = lambda: runtime
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = "/api/v1/dsh/usage"
        assert (await client.get(path)).status_code == 401
        headers = {"Authorization": "Bearer quota-test"}
        pending = await client.get(path, headers=headers)
        assert pending.status_code == 200
        assert pending.json()["source"] == "persisted"
        assert pending.json()["used"] == 200
        assert await quota.recovery.dispatch() == 1
        ready = await client.get(path, headers=headers)
        assert ready.status_code == 200
        assert ready.json()["source"] == "live"
        assert ready.json()["used"] == 200
