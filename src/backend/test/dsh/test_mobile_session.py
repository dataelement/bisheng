"""Phone refresh sessions rotate, expire and revoke without changing web login."""

import hashlib
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlmodel import Session, select

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.dsh import (
    DshMobileLoggedInElsewhereError,
    DshMobileTenantUnavailableError,
    DshMobileTokenVersionError,
    DshMobileUserDisabledError,
    DshRefreshTokenReusedError,
    DshSessionExpiredError,
    DshSessionRevokedError,
)
from bisheng.core.config.dsh import DshSettings
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.dsh.api.endpoints.mobile import router
from bisheng.dsh.domain.models.mobile_session import DshMobileRefreshToken, DshMobileSession
from bisheng.dsh.domain.repositories.mobile_session import MobileSessionRepository
from bisheng.dsh.domain.services.mobile_session import MobileAccount, MobileSessionService
from bisheng.dsh.infrastructure.token_keys import successor_mobile_refresh_token
from bisheng.utils.http_middleware import owns_dsh_credential


class MemoryCurrentSession:
    def __init__(self):
        self.values = {}

    async def get(self, user_id):
        return self.values.get(user_id)

    async def put(self, user_id, token, ttl):
        self.values[user_id] = token

    async def replace(self, user_id, expected, token, ttl):
        if self.values.get(user_id) != expected:
            return False
        self.values[user_id] = token
        return True


@pytest.fixture
def mobile(tmp_path):
    from bisheng.core.database.tenant_filter import register_tenant_filter_events

    register_tenant_filter_events()
    engine = create_engine(
        f"sqlite:///{tmp_path / 'mobile-session.db'}",
        connect_args={"check_same_thread": False},
    )
    DshMobileSession.__table__.create(engine)
    DshMobileRefreshToken.__table__.create(engine)
    lock = threading.Lock()

    @contextmanager
    def scope():
        # SQLite ignores FOR UPDATE. This lock stands in for that row lock.
        with lock, Session(engine) as session, session.begin():
            yield MobileSessionRepository(session)

    accounts = {
        7: MobileAccount(user_id=7, tenant_id=3, user_name="alice", token_version=1),
    }
    issued = []
    flags = {"multi": False}
    clock = {"now": datetime(2026, 1, 1, 8, 0, 0)}
    current = MemoryCurrentSession()

    async def load_account(user_id, tenant_id, user_name):
        account = accounts.get(int(user_id))
        if account is None:
            return MobileAccount(user_id=int(user_id), tenant_id=int(tenant_id), user_active=False)
        return account

    def issue(account):
        token = f"access-{account.user_id}-{len(issued)}-{account.token_version}"
        issued.append(token)
        return token

    async def allow_multi():
        return flags["multi"]

    service = MobileSessionService(
        scope,
        session_seconds=15552000,
        idle_seconds=1209600,
        grace_seconds=86400,
        access_seconds=86400,
        now=lambda: clock["now"],
        load_account=load_account,
        issue_access_token=issue,
        allow_multi_login=allow_multi,
        current_session=current,
        successor_key=b"mobile-test-successor",
    )
    return SimpleNamespace(
        engine=engine,
        service=service,
        accounts=accounts,
        current=current,
        clock=clock,
        flags=flags,
        issued=issued,
    )


def _session_row(engine, session_id=None):
    with bypass_tenant_filter(), Session(engine) as session:
        statement = select(DshMobileSession)
        if session_id is not None:
            statement = statement.where(DshMobileSession.session_id == session_id)
        return session.exec(statement).one()


def _token_states(engine):
    with bypass_tenant_filter(), Session(engine) as session:
        rows = session.exec(select(DshMobileRefreshToken).order_by(DshMobileRefreshToken.generation)).all()
        return [(row.generation, row.state) for row in rows]


def test_mobile_session_ttl_matches_the_desktop_session_default():
    settings = DshSettings()
    assert settings.mobile_session_idle_ttl_seconds == settings.session_idle_ttl_seconds == 1209600
    assert settings.mobile_session_ttl_seconds == 15552000


def test_refresh_and_logout_routes_own_their_credential():
    assert owns_dsh_credential("POST", "/api/v1/dsh/mobile/session/refresh")
    assert owns_dsh_credential("DELETE", "/api/v1/dsh/mobile/session")
    assert not owns_dsh_credential("POST", "/api/v1/dsh/mobile/session")


async def test_open_stores_only_the_refresh_hash_and_current_access_token(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    row = _session_row(mobile.engine)
    assert opened["refresh_token"] not in str(row)
    assert row.last_access_token_hash == hashlib.sha256(opened["access_token"].encode()).hexdigest()
    assert row.expires_at - row.created_at == timedelta(seconds=1209600)
    assert mobile.current.values[7] == opened["access_token"]
    assert _token_states(mobile.engine) == [(1, "ACTIVE")]


async def test_refresh_slides_idle_expiry_and_stops_at_the_absolute_cap(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    created_at = _session_row(mobile.engine).created_at
    mobile.clock["now"] += timedelta(days=10)
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    row = _session_row(mobile.engine)
    assert refreshed["refresh_token"] == successor_mobile_refresh_token(
        b"mobile-test-successor", opened["refresh_token"]
    )
    assert refreshed["access_token"] != opened["access_token"]
    assert row.expires_at == mobile.clock["now"] + timedelta(days=14)
    assert row.last_access_token_hash == hashlib.sha256(refreshed["access_token"].encode()).hexdigest()
    assert mobile.current.values[7] == refreshed["access_token"]
    assert _token_states(mobile.engine) == [(1, "USED"), (2, "ACTIVE")]

    token = refreshed["refresh_token"]
    while mobile.clock["now"] + timedelta(days=14) < created_at + timedelta(days=180):
        mobile.clock["now"] += timedelta(days=10)
        stepped = await mobile.service.refresh(token)
        token = stepped["refresh_token"]
    mobile.clock["now"] = created_at + timedelta(days=170)
    again = await mobile.service.refresh(token)
    assert _session_row(mobile.engine).expires_at == created_at + timedelta(days=180)
    assert again["refresh_token"] != token


async def test_replaying_a_used_refresh_token_returns_the_same_successor_inside_grace(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    expiry_before_replay = _session_row(mobile.engine).expires_at
    replayed = await mobile.service.refresh(opened["refresh_token"])
    assert replayed["refresh_token"] == refreshed["refresh_token"]
    assert _session_row(mobile.engine).state == "ACTIVE"
    assert _session_row(mobile.engine).expires_at == expiry_before_replay
    assert _token_states(mobile.engine) == [(1, "USED"), (2, "ACTIVE")]

    followed = await mobile.service.refresh(refreshed["refresh_token"])
    with pytest.raises(DshRefreshTokenReusedError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _session_row(mobile.engine).state == "REVOKED"
    with pytest.raises(DshSessionRevokedError):
        await mobile.service.refresh(followed["refresh_token"])


@pytest.mark.parametrize("multi_login", [False, True])
@pytest.mark.parametrize("retry_seconds", [30, 60])
async def test_grace_replay_survives_the_consumed_token_expiry(mobile, multi_login, retry_seconds):
    mobile.flags["multi"] = multi_login
    opened = await mobile.service.open(7, 3, "alice")
    old_expiry = _session_row(mobile.engine).expires_at
    mobile.clock["now"] = old_expiry - timedelta(seconds=30)
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    renewed_expiry = _session_row(mobile.engine).expires_at

    # A lost response may be retried at or after the consumed token's deadline.
    mobile.clock["now"] += timedelta(seconds=retry_seconds)
    replayed = await mobile.service.refresh(opened["refresh_token"])

    assert replayed["refresh_token"] == refreshed["refresh_token"]
    assert mobile.current.values[7] == replayed["access_token"]
    assert _session_row(mobile.engine).state == "ACTIVE"
    assert _session_row(mobile.engine).expires_at == renewed_expiry
    assert _token_states(mobile.engine) == [(1, "USED"), (2, "ACTIVE")]
    await mobile.service.refresh(replayed["refresh_token"])


@pytest.mark.parametrize("deadline", ["idle", "absolute"])
async def test_grace_replay_still_rejects_an_expired_session(mobile, deadline):
    mobile.service.idle_seconds = 600
    if deadline == "absolute":
        mobile.service.session_seconds = 600
    opened = await mobile.service.open(7, 3, "alice")
    mobile.clock["now"] += timedelta(seconds=570)
    await mobile.service.refresh(opened["refresh_token"])

    # Both session limits outrank grace, even with an unspent successor.
    mobile.clock["now"] = _session_row(mobile.engine).expires_at
    with pytest.raises(DshSessionExpiredError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _session_row(mobile.engine).state == "REVOKED"


async def test_replaying_after_grace_or_while_disabled_revokes(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    mobile.clock["now"] += timedelta(seconds=mobile.service.grace_seconds + 1)
    with pytest.raises(DshRefreshTokenReusedError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _session_row(mobile.engine).state == "REVOKED"
    with pytest.raises(DshSessionRevokedError):
        await mobile.service.refresh(refreshed["refresh_token"])

    mobile.accounts[7].user_active = True
    second = await mobile.service.open(7, 3, "alice")
    await mobile.service.refresh(second["refresh_token"])
    mobile.accounts[7].user_active = False
    with pytest.raises(DshMobileUserDisabledError):
        await mobile.service.refresh(second["refresh_token"])
    assert _session_row(mobile.engine, second["session_id"]).state == "REVOKED"


async def test_stale_single_login_replay_keeps_the_successor(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    mobile.current.values[7] = opened["access_token"]
    with pytest.raises(DshMobileLoggedInElsewhereError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _session_row(mobile.engine).state == "ACTIVE"
    mobile.current.values[7] = refreshed["access_token"]
    followed = await mobile.service.refresh(refreshed["refresh_token"])
    assert followed["access_token"] != refreshed["access_token"]
    assert _session_row(mobile.engine).state == "ACTIVE"


async def test_grace_replay_keeps_the_session_when_redis_publication_fails(mobile):
    from redis.exceptions import RedisError

    from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError

    opened = await mobile.service.open(7, 3, "alice")
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    published = mobile.current.values[7]

    async def unavailable(*args):
        raise RedisError("publication unavailable")

    mobile.current.replace = unavailable
    with pytest.raises(DshAuthorizationUnavailableError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _session_row(mobile.engine).state == "ACTIVE"
    assert mobile.current.values[7] == published
    assert _session_row(mobile.engine).last_access_token_hash == hashlib.sha256(published.encode()).hexdigest()
    mobile.current.replace = MemoryCurrentSession.replace.__get__(mobile.current, MemoryCurrentSession)
    followed = await mobile.service.refresh(refreshed["refresh_token"])
    assert mobile.current.values[7] == followed["access_token"]


async def test_grace_replay_restores_the_hash_a_later_rotation_published(mobile):
    """The restored hash must be the one the replay overwrote, not a stale read."""
    from redis.exceptions import RedisError

    from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError

    opened = await mobile.service.open(7, 3, "alice")
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    published = mobile.current.values[7]
    original_locate = MobileSessionRepository.locate_refresh

    # Report the hash from before that rotation, as a locate racing the commit would.
    def stale_locate(self, digest):
        located = original_locate(self, digest)
        if located is not None:
            located["last_access_token_hash"] = hashlib.sha256(b"older-token").hexdigest()
        return located

    async def unavailable(*args):
        raise RedisError("publication unavailable")

    MobileSessionRepository.locate_refresh = stale_locate
    mobile.current.replace = unavailable
    try:
        with pytest.raises(DshAuthorizationUnavailableError):
            await mobile.service.refresh(opened["refresh_token"])
    finally:
        MobileSessionRepository.locate_refresh = original_locate
        mobile.current.replace = MemoryCurrentSession.replace.__get__(mobile.current, MemoryCurrentSession)

    row = _session_row(mobile.engine)
    assert row.state == "ACTIVE"
    assert row.last_access_token_hash == hashlib.sha256(published.encode()).hexdigest()
    followed = await mobile.service.refresh(refreshed["refresh_token"])
    assert mobile.current.values[7] == followed["access_token"]


async def test_idle_expiry_rejects_refresh_without_moving_the_deadline(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    original_expiry = _session_row(mobile.engine).expires_at
    mobile.clock["now"] += timedelta(days=14, seconds=1)
    with pytest.raises(DshSessionExpiredError):
        await mobile.service.refresh(opened["refresh_token"])
    row = _session_row(mobile.engine)
    assert row.expires_at == original_expiry
    assert row.state == "REVOKED"


async def test_multi_login_replay_returns_the_same_refresh_token(mobile):
    mobile.flags["multi"] = True
    opened = await mobile.service.open(7, 3, "alice")
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    replayed = await mobile.service.refresh(opened["refresh_token"])
    assert replayed["refresh_token"] == refreshed["refresh_token"]
    assert _session_row(mobile.engine).state == "ACTIVE"


async def test_absolute_expiry_rejects_refresh_without_moving_the_deadline(mobile):
    mobile.service.session_seconds = 30
    opened = await mobile.service.open(7, 3, "alice")
    original_expiry = _session_row(mobile.engine).expires_at
    mobile.clock["now"] += timedelta(seconds=31)
    with pytest.raises(DshSessionExpiredError):
        await mobile.service.refresh(opened["refresh_token"])
    row = _session_row(mobile.engine)
    assert row.expires_at == original_expiry
    assert row.state == "REVOKED"


async def test_logout_revokes_the_refresh_session(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    await mobile.service.revoke(opened["refresh_token"])
    assert _session_row(mobile.engine).state == "REVOKED"
    with pytest.raises(DshSessionRevokedError):
        await mobile.service.refresh(opened["refresh_token"])
    await mobile.service.revoke("not-a-token")
    await mobile.service.revoke(opened["refresh_token"])


async def test_disabled_user_or_tenant_or_token_version_revokes(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    mobile.accounts[7].user_active = False
    with pytest.raises(DshMobileUserDisabledError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _session_row(mobile.engine).state == "REVOKED"

    mobile.accounts[7].user_active = True
    second = await mobile.service.open(7, 3, "alice")
    mobile.accounts[7].tenant_active = False
    with pytest.raises(DshMobileTenantUnavailableError):
        await mobile.service.refresh(second["refresh_token"])

    mobile.accounts[7].tenant_active = True
    third = await mobile.service.open(7, 3, "alice")
    mobile.accounts[7].token_version = 9
    with pytest.raises(DshMobileTokenVersionError):
        await mobile.service.refresh(third["refresh_token"])
    assert _session_row(mobile.engine, third["session_id"]).state == "REVOKED"


async def test_single_login_cannot_be_taken_back_and_multi_login_can_refresh(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    mobile.current.values[7] = "someone-else"
    with pytest.raises(DshMobileLoggedInElsewhereError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _token_states(mobile.engine) == [(1, "ACTIVE")]
    assert mobile.current.values[7] == "someone-else"

    mobile.current.values[7] = opened["access_token"]
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    assert refreshed["access_token"] != opened["access_token"]

    mobile.flags["multi"] = True
    mobile.current.values[7] = "another-device"
    followed = await mobile.service.refresh(refreshed["refresh_token"])
    assert mobile.current.values[7] == followed["access_token"]


@pytest.mark.parametrize("missing", [False, True])
async def test_refresh_cannot_overwrite_login_during_publication(mobile, missing):
    opened = await mobile.service.open(7, 3, "alice")
    if missing:
        mobile.current.values.clear()
    original_replace = mobile.current.replace
    newer = {}

    async def interleaved_replace(user_id, expected, token, ttl):
        newer.update(await mobile.service.open(7, 3, "alice"))
        return await original_replace(user_id, expected, token, ttl)

    mobile.current.replace = interleaved_replace
    with pytest.raises(DshMobileLoggedInElsewhereError):
        await mobile.service.refresh(opened["refresh_token"])
    assert mobile.current.values[7] == newer["access_token"]
    assert _session_row(mobile.engine, opened["session_id"]).state == "REVOKED"
    assert _session_row(mobile.engine, newer["session_id"]).state == "ACTIVE"
    with pytest.raises(DshSessionRevokedError):
        await mobile.service.refresh(opened["refresh_token"])


async def test_redis_publication_failure_revokes_rotated_phone(mobile):
    from redis.exceptions import RedisError

    from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError

    opened = await mobile.service.open(7, 3, "alice")

    async def unavailable(*args):
        raise RedisError("publication unavailable")

    mobile.current.replace = unavailable
    with pytest.raises(DshAuthorizationUnavailableError):
        await mobile.service.refresh(opened["refresh_token"])
    assert _session_row(mobile.engine, opened["session_id"]).state == "REVOKED"
    assert mobile.current.values[7] == opened["access_token"]


async def test_missing_current_key_can_be_published_if_still_missing(mobile):
    opened = await mobile.service.open(7, 3, "alice")
    mobile.current.values.clear()
    refreshed = await mobile.service.refresh(opened["refresh_token"])
    assert mobile.current.values[7] == refreshed["access_token"]


async def test_current_session_cas_uses_real_redis_cache_serialization(monkeypatch):
    import importlib
    from unittest.mock import AsyncMock

    import fakeredis.aioredis

    from bisheng.core.cache.serialization import decode_redis_value
    from bisheng.dsh.domain.services.mobile_session import RedisCurrentSession
    from bisheng.user.domain.const import USER_CURRENT_SESSION

    redis = fakeredis.aioredis.FakeRedis()
    wrapper = SimpleNamespace(async_connection=redis, acluster_nodes=AsyncMock())
    redis_manager = importlib.import_module("bisheng.core.cache.redis_manager")
    monkeypatch.setattr(redis_manager, "get_redis_client", AsyncMock(return_value=wrapper))
    current = RedisCurrentSession()
    key = USER_CURRENT_SESSION.format(7)
    try:
        assert await current.replace(7, None, "first", 100)
        assert decode_redis_value(key, await redis.get(key)) == "first"
        assert 0 < await redis.ttl(key) <= 100
        assert not await current.replace(7, None, "stale", 100)
        assert not await current.replace(7, "other", "stale", 100)
        assert await current.replace(7, "first", "second", 200)
        assert decode_redis_value(key, await redis.get(key)) == "second"
        assert 100 < await redis.ttl(key) <= 200
        await redis.delete(key)
        assert not await current.replace(7, "second", "stale", 100)
    finally:
        await redis.aclose()


def test_retired_two_step_login_is_still_gated(mobile, monkeypatch):
    from bisheng.common.errcode.platform_auth import PlatformAuthError
    from bisheng.common.services.config_service import settings

    monkeypatch.setattr(settings.platform_auth, "mobile_cutover_ready", True)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.mobile_sessions = mobile.service
    app.dependency_overrides[UserPayload.get_login_user] = lambda: SimpleNamespace(
        user_id=7, tenant_id=3, user_name="alice"
    )
    with TestClient(app) as client, pytest.raises(PlatformAuthError, match="client_upgrade_required"):
        client.post("/api/v1/dsh/mobile/session")


def test_http_refresh_does_not_require_an_access_token(mobile, monkeypatch):
    from bisheng.common.services.config_service import settings

    monkeypatch.setattr(settings.platform_auth, "mobile_cutover_ready", False)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.mobile_sessions = mobile.service

    async def fake_user():
        return SimpleNamespace(user_id=7, tenant_id=3, user_name="alice")

    app.dependency_overrides[UserPayload.get_login_user] = fake_user
    client = TestClient(app)
    created = client.post("/api/v1/dsh/mobile/session")
    assert created.status_code == 200
    refresh_token = created.json()["data"]["refresh_token"]
    assert created.json()["data"]["access_token"]
    refreshed = client.post(
        "/api/v1/dsh/mobile/session/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["data"]["refresh_token"] != refresh_token
    deleted = client.request(
        "DELETE",
        "/api/v1/dsh/mobile/session",
        json={"refresh_token": refreshed.json()["data"]["refresh_token"]},
    )
    assert deleted.status_code == 204
    rejected = client.post(
        "/api/v1/dsh/mobile/session/refresh",
        json={"refresh_token": refreshed.json()["data"]["refresh_token"]},
    )
    assert rejected.status_code == 401
    assert rejected.json()["error"] == "session_revoked"
