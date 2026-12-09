"""F001 decision 10: the guide-state row is written on first read.

A database that already holds a model provider or an app is an upgraded environment
(``completed``, AC-02); otherwise the super admin is sent to the guide (``pending``, AC-01).
Later reads never overwrite the stored status.
"""

from contextlib import asynccontextmanager, contextmanager

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session, create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.onboarding.domain.models import onboarding_state as mod
from bisheng.onboarding.domain.models.onboarding_state import OnboardingState, OnboardingStateDao
from test.fixtures.tenant_filter import isolated_tenant_filter as isolated_tenant_filter

SEEDS = {
    "provider": "INSERT INTO llm_server (id, name) VALUES (1, 'openai')",
    "flow": "INSERT INTO flow (id, name) VALUES ('f1', 'wf')",
    "assistant": "INSERT INTO assistant (id, name) VALUES ('a1', 'helper')",
}


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "onboarding.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE llm_server (id INTEGER PRIMARY KEY, name VARCHAR(255))")
        conn.exec_driver_sql("CREATE TABLE flow (id VARCHAR(32) PRIMARY KEY, name VARCHAR(255))")
        conn.exec_driver_sql("CREATE TABLE assistant (id VARCHAR(32) PRIMARY KEY, name VARCHAR(255))")
    OnboardingState.__table__.create(engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")

    @contextmanager
    def sync_session():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    @asynccontextmanager
    async def async_session():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(mod, "get_sync_db_session", sync_session)
    monkeypatch.setattr(mod, "get_async_db_session", async_session)
    return engine


def _rows(engine):
    with engine.connect() as conn:
        return conn.exec_driver_sql("SELECT status FROM onboarding_state").scalars().all()


def test_empty_database_starts_the_guide(db):
    assert OnboardingStateDao.get_or_init().status == "pending"
    assert _rows(db) == ["pending"]


@pytest.mark.parametrize("seed", SEEDS.values(), ids=SEEDS.keys())
def test_existing_provider_or_app_marks_the_guide_completed(db, seed):
    with db.begin() as conn:
        conn.exec_driver_sql(seed)
    assert OnboardingStateDao.get_or_init().status == "completed"


def test_later_reads_keep_the_stored_status(db):
    OnboardingStateDao.get_or_init()
    OnboardingStateDao.save("skipped", None, 1)
    with db.begin() as conn:
        conn.exec_driver_sql(SEEDS["provider"])
    assert OnboardingStateDao.get_or_init().status == "skipped"
    assert _rows(db) == ["skipped"]


@pytest.mark.asyncio
@pytest.mark.parametrize("seed, expected", [(None, "pending"), (SEEDS["flow"], "completed")])
async def test_async_first_read_matches_sync(db, seed, expected):
    if seed:
        with db.begin() as conn:
            conn.exec_driver_sql(seed)
    assert (await OnboardingStateDao.aget_or_init()).status == expected
    assert (await OnboardingStateDao.aget_or_init()).status == expected
    assert _rows(db) == [expected]


def test_first_read_looks_across_tenants(tmp_path, monkeypatch, isolated_tenant_filter):
    """A provider in the root tenant counts even when the first read runs in another tenant."""
    path = tmp_path / "tenants.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        for name, key in (("llm_server", "INTEGER"), ("flow", "VARCHAR(32)"), ("assistant", "VARCHAR(32)")):
            conn.exec_driver_sql(f"CREATE TABLE {name} (id {key} PRIMARY KEY, name VARCHAR(255), tenant_id INTEGER)")
        conn.exec_driver_sql("INSERT INTO llm_server (id, name, tenant_id) VALUES (1, 'openai', 1)")
    OnboardingState.__table__.create(engine)

    @contextmanager
    def sync_session():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(mod, "get_sync_db_session", sync_session)
    with tenant_execution_scope(2):
        assert OnboardingStateDao.get_or_init().status == "completed"
