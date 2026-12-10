"""F001 decision 10: the guide-state row is written on first read.

A database that already holds a model provider or an app is an upgraded environment
(``completed``, AC-02); otherwise the super admin is sent to the guide (``pending``, AC-01).
Later reads never overwrite the stored status.
"""

import asyncio
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.onboarding.domain.models.onboarding_state import OnboardingState
from bisheng.onboarding.domain.repositories import onboarding_state_repository as repo
from bisheng.onboarding.domain.repositories.onboarding_state_repository import OnboardingStateRepository
from bisheng.onboarding.domain.services.onboarding_state_service import OnboardingStateService
from test.fixtures.tenant_filter import isolated_tenant_filter as isolated_tenant_filter

SEEDS = {
    "provider": "INSERT INTO llm_server (id, name) VALUES (1, 'openai')",
    "flow": "INSERT INTO flow (id, name) VALUES ('f1', 'wf')",
    "assistant": "INSERT INTO assistant (id, name) VALUES ('a1', 'helper')",
}


def _make_db(tmp_path, monkeypatch, tenant_column=False):
    path = tmp_path / "onboarding.db"
    engine = create_engine(f"sqlite:///{path}")
    extra = ", tenant_id INTEGER" if tenant_column else ""
    with engine.begin() as conn:
        for name, key in (("llm_server", "INTEGER"), ("flow", "VARCHAR(32)"), ("assistant", "VARCHAR(32)")):
            conn.exec_driver_sql(f"CREATE TABLE {name} (id {key} PRIMARY KEY, name VARCHAR(255){extra})")
    OnboardingState.__table__.create(engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")

    @asynccontextmanager
    async def async_session():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(repo, "get_async_db_session", async_session)
    return engine


@pytest.fixture
def db(tmp_path, monkeypatch):
    return _make_db(tmp_path, monkeypatch)


def _rows(engine):
    with engine.connect() as conn:
        return conn.exec_driver_sql("SELECT status FROM onboarding_state").scalars().all()


@pytest.mark.asyncio
async def test_empty_database_starts_the_guide(db):
    assert (await OnboardingStateService.get_or_init()).status == "pending"
    assert _rows(db) == ["pending"]


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", SEEDS.values(), ids=SEEDS.keys())
async def test_existing_provider_or_app_marks_the_guide_completed(db, seed):
    with db.begin() as conn:
        conn.exec_driver_sql(seed)
    assert (await OnboardingStateService.get_or_init()).status == "completed"
    assert (await OnboardingStateService.get_or_init()).status == "completed"
    assert _rows(db) == ["completed"]


@pytest.mark.asyncio
async def test_later_reads_keep_the_stored_status(db):
    await OnboardingStateService.get_or_init()
    await OnboardingStateService.save("skipped", "models", 1)
    with db.begin() as conn:
        conn.exec_driver_sql(SEEDS["provider"])
    row = await OnboardingStateService.get_or_init()
    assert (row.status, row.current_step, row.updated_by) == ("skipped", "models", 1)
    assert _rows(db) == ["skipped"]


@pytest.mark.asyncio
async def test_save_before_first_read_inserts_the_row(db):
    await OnboardingStateService.save("completed", None, 1)
    assert _rows(db) == ["completed"]


@pytest.mark.asyncio
async def test_concurrent_first_reads_keep_one_row(db, monkeypatch):
    """Two workers both find the table empty; both must return the same row, and one row stays."""
    real_aget = OnboardingStateRepository.aget.__func__
    both_read = asyncio.Barrier(2)

    async def aget(cls):
        row = await real_aget(cls)
        await both_read.wait()  # both callers see "no row" before either inserts
        return row

    monkeypatch.setattr(OnboardingStateRepository, "aget", classmethod(aget))
    first, second = await asyncio.gather(OnboardingStateService.get_or_init(), OnboardingStateService.get_or_init())
    assert first.id == second.id
    assert _rows(db) == ["pending"]


@pytest.mark.asyncio
async def test_first_read_looks_across_tenants(tmp_path, monkeypatch, isolated_tenant_filter):
    """A provider in the root tenant counts even when the first read runs in another tenant."""
    engine = _make_db(tmp_path, monkeypatch, tenant_column=True)
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO llm_server (id, name, tenant_id) VALUES (1, 'openai', 1)")
    with tenant_execution_scope(2):
        assert (await OnboardingStateService.get_or_init()).status == "completed"
