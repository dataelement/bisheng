"""Shared pytest fixtures for BiSheng backend tests.

Provides:
- Import chain pre-mocking (module-level, runs at import time)
- mock_settings: controllable settings mock
- db_engine / db_session: SQLite in-memory sync DB with ROLLBACK isolation
- async_db_engine / async_db_session: async equivalents
- tenant_context / bypass_tenant: tenant ContextVar helpers
- mock_redis / mock_minio / mock_openfga: external service mocks
- test_client: FastAPI TestClient with dependency overrides

F001 existing tests (test_tenant_*.py) have their own self-contained
engine/session/pre-mock. These shared fixtures do NOT interfere with them;
they only activate when explicitly requested in function signatures.

Created by F000-test-infrastructure. Expanded from F001 minimal conftest.
"""

# Provide explicit throwaway deployment credentials before application imports.
# Production has no default key; tests must not depend on a developer's secrets.
import json
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

_test_bootstrap = tempfile.TemporaryDirectory(prefix="bisheng-unit-bootstrap-")
_test_root = Path(_test_bootstrap.name)
if "BS_SECRET_KEYS_FILE" not in os.environ:
    _test_key = _test_root / "keyring.json"
    _test_key.write_text(json.dumps({"version": 1, "keys": [Fernet.generate_key().decode()]}))
    _test_key.chmod(0o600)
    os.environ["BS_SECRET_KEYS_FILE"] = str(_test_key)
if "config" not in os.environ:
    _test_config = _test_root / "config.yaml"
    _test_config.write_text(
        "database_url: sqlite://\nredis_url: redis://localhost:6379/1\ncelery_redis_url: redis://localhost:6379/2\n"
    )
    os.environ["config"] = str(_test_config)

# ---------------------------------------------------------------------------
# Module-level pre-mock: must run BEFORE any deep bisheng imports.
# This is idempotent and safe alongside F001's per-file pre-mocking.
# ---------------------------------------------------------------------------
# ruff: noqa: E402 -- dependent imports must follow import-chain pre-mocking
from test.fixtures.mock_services import premock_import_chain

premock_import_chain()

# ---------------------------------------------------------------------------
# Standard imports (safe after pre-mock)
# ---------------------------------------------------------------------------
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session

from bisheng.core.config.multi_tenant import MultiTenantConf
from test.fixtures.table_definitions import create_all_tables

# ---------------------------------------------------------------------------
# Settings mock (preserved from F001, enhanced)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _credential_keys(tmp_path, monkeypatch):
    """Give each test a private keyring without changing runtime admission rules."""
    from bisheng.core.config.secret_crypto import get_keyring

    path = tmp_path / "deployment-keyring.json"
    path.write_text(json.dumps({"version": 1, "keys": [Fernet.generate_key().decode()]}))
    path.chmod(0o600)
    monkeypatch.setenv("BS_SECRET_KEYS_FILE", str(path))
    get_keyring.cache_clear()
    yield
    get_keyring.cache_clear()


@pytest.fixture(autouse=True)
def _local_code_tests_stay_unisolated(monkeypatch, _credential_keys):
    """Product default of local_isolation is uid. Tests that spawn a local
    interpreter were written for the off path; uid-mode tests stub _conf or
    isolation_mode themselves and do not read this attribute.
    """
    try:
        from bisheng.common.services.config_service import settings
    except Exception:
        return
    conf = getattr(settings, "sandbox_conf", None)
    if conf is None or not hasattr(conf, "local_isolation"):
        return
    monkeypatch.setattr(conf, "local_isolation", "off", raising=False)


@pytest.fixture(autouse=True)
def _direct_run_outside_services(monkeypatch):
    """Both runtimes read the workbench custom system prompt (database) and a direct
    run logs telemetry (Elasticsearch) by default. Unit tests have neither; a test
    that checks them injects its own ``custom_prompt`` / ``log_telemetry`` into
    ``DirectRunner`` or calls the real function it saved at import time.
    """
    import sys

    async def no_prompt():
        return None

    persona = sys.modules.get("bisheng.workstation.domain.services.custom_system_prompt")
    if persona is not None:
        monkeypatch.setattr(persona, "custom_system_prompt", no_prompt)

    module = sys.modules.get("bisheng.workstation.domain.services.direct_run")
    if module is None:
        return

    async def no_telemetry(_ctx, _started_at):
        return None

    monkeypatch.setattr(module, "custom_system_prompt", no_prompt)
    monkeypatch.setattr(module, "log_daily_chat_telemetry", no_telemetry)


@pytest.fixture(autouse=True)
def _no_auto_enabled_capabilities(request, monkeypatch):
    """F005 reads the auto-enabled tools from the tenant config (on every
    workbench send, in the capability center and on a personal opt-out) and
    mounts the user's skills on every direct run. Tests that do not cover F005
    have neither a database nor a skill store, so all of it defaults to
    "nothing". A test that exercises the real path opts out with
    ``@pytest.mark.real_auto_enabled``.
    """
    if request.node.get_closest_marker("real_auto_enabled"):
        return
    from types import SimpleNamespace

    from bisheng.workstation.domain.services.direct_run import DirectRunner
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    async def _unchanged(cls, data, login_user):
        return data

    async def _no_skills(self, ctx, backend):
        return SimpleNamespace(copied=[], failed=[], snapshot=[])

    async def _no_ids(cls):
        return set()

    monkeypatch.setattr(WorkStationService, "awith_auto_enabled_tools", classmethod(_unchanged))
    monkeypatch.setattr(WorkStationService, "aauto_enabled_tool_ids", classmethod(_no_ids))
    monkeypatch.setattr(WorkStationService, "auto_enabled_tool_ids", classmethod(lambda cls: set()))
    monkeypatch.setattr(DirectRunner, "_default_provision_skills", _no_skills)


@pytest.fixture()
def mock_settings(monkeypatch):
    """Mock the global settings object with controllable multi_tenant config.

    Returns a MagicMock with multi_tenant set to a real MultiTenantConf instance.
    """
    mock = MagicMock()
    mock.multi_tenant = MultiTenantConf(enabled=False)
    mock.jwt_secret = "test-secret"
    mock.cookie_conf = MagicMock()
    mock.cookie_conf.jwt_token_expire_time = 86400
    mock.cookie_conf.jwt_iss = "bisheng"

    monkeypatch.setattr("bisheng.common.services.config_service.settings", mock)
    return mock


# ---------------------------------------------------------------------------
# Synchronous DB fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def db_engine():
    """Session-scoped SQLite in-memory engine with all test tables created.

    Shared across all tests in the session for efficiency.
    Individual test isolation is provided by db_session's ROLLBACK.
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_all_tables(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(db_engine):
    """Function-scoped transactional session that rolls back after each test.

    Every test gets a clean slate — INSERTs within a test are invisible
    to other tests.
    """
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    yield session
    session.close()
    if transaction.is_active:
        transaction.rollback()
    connection.close()


# ---------------------------------------------------------------------------
# Asynchronous DB fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
async def async_db_engine():
    """Function-scoped async SQLite engine with all test tables created.

    Each test gets a fresh in-memory DB so committed writes from repo methods
    (e.g. update_primary_version_id) do not bleed between tests. StaticPool +
    aiosqlite makes this effectively microsecond-cost per test.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        from sqlalchemy import text

        from test.fixtures.table_definitions import (
            INDEX_DEFINITIONS,
            TABLE_DEFINITIONS,
        )

        for ddl in TABLE_DEFINITIONS.values():
            await conn.execute(text(ddl))
        for idx in INDEX_DEFINITIONS:
            await conn.execute(text(idx))
    yield engine
    await engine.dispose()


@pytest.fixture()
async def async_db_session(async_db_engine):
    """Function-scoped async session.

    Isolation is provided by the function-scoped engine (fresh in-memory DB per
    test), so no explicit rollback is needed — the DB is discarded after yield.
    """
    from sqlmodel.ext.asyncio.session import AsyncSession

    # expire_on_commit=False prevents SQLAlchemy from marking objects as expired
    # after commit(), which would otherwise trigger sync lazy-loads in async
    # context (MissingGreenlet). In tests we never reuse objects across
    # transaction boundaries, so this is safe.
    session = AsyncSession(bind=async_db_engine, expire_on_commit=False)
    yield session
    await session.close()


# ---------------------------------------------------------------------------
# Tenant context helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def tenant_context():
    """Set current_tenant_id ContextVar for the duration of a test.

    Usage:
        def test_something(db_session, tenant_context):
            tenant_context(2)  # set tenant_id=2
            ...
    """
    from bisheng.core.context.tenant import set_current_tenant_id

    tokens = []

    def _set(tenant_id: int = 1):
        token = set_current_tenant_id(tenant_id)
        tokens.append(token)

    yield _set

    # Reset all tokens in reverse order
    from bisheng.core.context.tenant import current_tenant_id as _ctx_var

    for token in reversed(tokens):
        _ctx_var.reset(token)


@pytest.fixture
def isolated_tenant_events(monkeypatch):
    """Apply the ORM tenant filter for this test without relying on database startup."""
    from sqlalchemy import event

    from bisheng.core.database import tenant_filter

    listeners = []
    original = event.listens_for

    def record_listener(target, identifier, **kwargs):
        def decorate(callback):
            listeners.append((target, identifier, callback))
            return original(target, identifier, **kwargs)(callback)

        return decorate

    monkeypatch.setattr(tenant_filter, "_initialized", False)
    monkeypatch.setattr(tenant_filter, "_tenant_aware_tables", set())
    monkeypatch.setattr(tenant_filter, "_force_import_all_models", lambda: None)
    try:
        with monkeypatch.context() as registration:
            registration.setattr(event, "listens_for", record_listener)
            tenant_filter.register_tenant_filter_events()
        yield
    finally:
        for target, identifier, callback in reversed(listeners):
            event.remove(target, identifier, callback)


@pytest.fixture()
def bypass_tenant():
    """Enter bypass_tenant_filter() for the duration of a test.

    Useful for setup/teardown data insertion without tenant filtering.
    """
    from bisheng.core.context.tenant import bypass_tenant_filter

    with bypass_tenant_filter():
        yield


# ---------------------------------------------------------------------------
# External service mocks
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_redis():
    """Function-scoped fakeredis instance, flushed after each test."""
    import fakeredis

    r = fakeredis.FakeRedis()
    yield r
    r.flushall()


@pytest.fixture()
def mock_minio():
    """Function-scoped MagicMock mimicking MinIO client operations."""
    mock = MagicMock()
    mock.put_object.return_value = None
    mock.get_object.return_value = MagicMock(read=MagicMock(return_value=b"test-data"))
    mock.remove_object.return_value = None
    return mock


@pytest.fixture()
def mock_openfga():
    """Function-scoped InMemoryOpenFGAClient, reset after each test."""
    from test.fixtures.mock_openfga import InMemoryOpenFGAClient

    client = InMemoryOpenFGAClient()
    yield client
    client.reset()


# ---------------------------------------------------------------------------
# TestClient
# ---------------------------------------------------------------------------


@pytest.fixture()
def test_client(monkeypatch):
    """FastAPI TestClient with lifespan disabled.

    Uses the real app routes but replaces the lifespan with a no-op to
    avoid initializing real DB/Redis/MinIO connections. If importing the
    real app fails (import chain issues), falls back to a minimal app
    with just /health.
    """
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _noop_lifespan(app):
        yield

    try:
        monkeypatch.setattr("bisheng.main.lifespan", _noop_lifespan)
        from bisheng.main import create_app

        app = create_app()
    except Exception:
        # Fallback: minimal app with /health only
        from fastapi import FastAPI

        app = FastAPI()

        @app.get("/health")
        def health():
            return {"status": "OK"}

    from starlette.testclient import TestClient

    with TestClient(app) as client:
        yield client
