"""Read admission must not serialize callers or reuse another request's proof."""

import time
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql import Select
from sqlmodel import Session, select
from starlette.requests import Request
from starlette.websockets import WebSocket

from bisheng.common.errcode.platform_auth import PlatformAuthError
from bisheng.user.domain.models.platform_session import PlatformRefreshToken, PlatformSession
from bisheng.user.domain.services.platform_identity import authenticate_platform
from test.platform_auth.test_platform_api import app_for
from test.platform_auth.test_platform_stream import reference
from test.platform_auth.test_platform_wiring import actual_identity_service as _actual_identity_service
from test.platform_auth.test_platform_wiring import settings_env as _settings_env

actual_identity_service = _actual_identity_service
settings_env = _settings_env


@contextmanager
def observe_reads(engine):
    statements = []

    def capture(connection, clause, multiparams, params, execution_options):
        assert isinstance(clause, Select), "Authentication reads must not mutate session state"
        assert clause._for_update_arg is None, "Authentication reads must not take row locks"
        statements.append(clause)

    event.listen(engine, "before_execute", capture)
    try:
        yield statements
    finally:
        event.remove(engine, "before_execute", capture)


async def test_native_and_host_admission_use_two_and_three_nonlocking_queries(actual_identity_service):
    service, engine = actual_identity_service
    parent = await service.issue(701, 901, "bisheng-mobile")
    grant = await service.create_ticket(parent["access_token"], "https://platform.test")
    host = await service.consume_ticket(grant["ticket"], "https://platform.test")
    with observe_reads(engine) as statements:
        assert (await service.inspect(parent["access_token"]))["session_id"] == parent["session_id"]
        assert len(statements) == 2
        statements.clear()
        assert (await service.inspect(host["access_token"]))["refresh_mode"] == "host"
        assert len(statements) == 3
        statements.clear()
        assert (await service.validate_reference(reference(service, parent)))["id"] == 701
        assert len(statements) == 2


async def test_refresh_metadata_and_browser_selection_do_not_lock(actual_identity_service):
    service, engine = actual_identity_service
    first = await service.issue(701, 901, "bisheng-web")
    pending = await service.issue(701, 901, "bisheng-web", pending=True)
    await service.bootstrap(pending["access_token"])
    rotated = await service.refresh(first["refresh_token"])
    with observe_reads(engine):
        assert (await service.refresh_session(first["refresh_token"]))["session_id"] == first["session_id"]
        assert (await service.refresh_session(rotated["refresh_token"]))["session_id"] == first["session_id"]
        assert (
            await service.browser_entry_token(first["access_token"], pending["access_token"]) == pending["access_token"]
        )
        assert (await service.logout_csrf(rotated["refresh_token"], refresh=True))["csrf_token"]


@pytest.mark.parametrize("change", ["no_home", "wrong_home", "disabled_user", "disabled_tenant", "version"])
async def test_nonlocking_identity_reads_still_reject_invalid_identity_without_writes(actual_identity_service, change):
    from bisheng.database.models.tenant import Tenant, UserTenant
    from bisheng.user.domain.models.user import User

    service, engine = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-mobile")
    with Session(engine) as db, db.begin():
        if change in {"no_home", "wrong_home"}:
            member = db.exec(select(UserTenant).where(UserTenant.user_id == 701)).one()
            member.is_active = 0
            db.add(member)
        if change == "wrong_home":
            db.add(Tenant(id=902, tenant_code="another-home", tenant_name="Another home"))
            db.add(UserTenant(user_id=701, tenant_id=902, is_active=1, status="active"))
        elif change == "disabled_tenant":
            row = db.get(Tenant, 901)
            row.status = "disabled"
            db.add(row)
        elif change != "no_home":
            row = db.get(User, 701)
            if change == "disabled_user":
                row.delete = 1
            else:
                row.token_version += 1
            db.add(row)
    with observe_reads(engine), pytest.raises(PlatformAuthError, match="session_revoked"):
        await service.inspect(issued["access_token"])
    with Session(engine) as db:
        assert (
            db.exec(select(PlatformSession).where(PlatformSession.session_id == issued["session_id"])).one().state
            == "ACTIVE"
        )


async def test_refresh_keeps_transaction_row_locks_and_logout_stays_authoritative(actual_identity_service):
    service, engine = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-mobile")
    locked_tables = set()

    def capture(connection, clause, multiparams, params, execution_options):
        if isinstance(clause, Select) and clause._for_update_arg is not None:
            locked_tables.update(table.name for table in clause.get_final_froms())

    event.listen(engine, "before_execute", capture)
    try:
        rotated = await service.refresh(issued["refresh_token"])
    finally:
        event.remove(engine, "before_execute", capture)
    assert {"user", "platform_session", "platform_refresh_token"} <= locked_tables
    await service.logout(rotated["access_token"])
    with observe_reads(engine), pytest.raises(PlatformAuthError, match="session_revoked"):
        await service.inspect(rotated["access_token"])
    with pytest.raises(PlatformAuthError, match="session_revoked"):
        await service.activity(rotated["access_token"])


async def test_session_http_read_does_not_fail_at_two_seconds(actual_identity_service):
    service, _ = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-mobile")
    original = service.repository_scope

    @contextmanager
    def slow_storage():
        time.sleep(2.1)
        with original() as repo:
            yield repo

    service.repository_scope = slow_storage
    async with AsyncClient(transport=ASGITransport(app=app_for(service)), base_url="https://platform.test") as client:
        response = await client.get(
            "/api/v1/auth/session", headers={"Authorization": f"Bearer {issued['access_token']}"}
        )
    assert response.status_code == 200
    assert response.json()["data"]["session_id"] == issued["session_id"]


@pytest.mark.parametrize("error", [TimeoutError, SQLAlchemyError])
async def test_storage_failures_still_return_retryable_503(actual_identity_service, error):
    service, _ = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-mobile")

    @contextmanager
    def unavailable_storage():
        raise error("isolated storage failure")
        yield  # pragma: no cover

    service.repository_scope = unavailable_storage
    async with AsyncClient(transport=ASGITransport(app=app_for(service)), base_url="https://platform.test") as client:
        response = await client.get(
            "/api/v1/auth/session", headers={"Authorization": f"Bearer {issued['access_token']}"}
        )
    assert response.status_code == 503
    assert response.json()["status_code"] == 10659
    assert response.json()["data"]["retryable"] is True


class Identity:
    @classmethod
    async def init_login_user(cls, **values):
        return SimpleNamespace(**values)


def http_request(service):
    return Request(
        {"type": "http", "headers": [], "app": SimpleNamespace(state=SimpleNamespace(platform_auth_service=service))}
    )


async def test_middleware_and_dependency_share_only_the_same_request_credential(actual_identity_service, monkeypatch):
    from bisheng.utils.http_middleware import _apply_token_version_and_visible

    service, _ = actual_identity_service
    first = await service.issue(701, 901, "bisheng-mobile")
    second = await service.issue(701, 901, "bisheng-mobile")
    inspect = AsyncMock(wraps=service.inspect)
    monkeypatch.setattr(service, "inspect", inspect)
    request = http_request(service)
    assert await _apply_token_version_and_visible(request, first["access_token"]) is None
    user = await authenticate_platform(request, token=first["access_token"], identity_class=Identity)
    assert user._runtime_credential_reference["session_id"] == first["session_id"]
    assert inspect.await_count == 1
    other = await authenticate_platform(request, token=second["access_token"], identity_class=Identity)
    assert other._runtime_credential_reference["session_id"] == second["session_id"]
    assert inspect.await_count == 2
    await service.logout(second["access_token"])
    with pytest.raises(PlatformAuthError, match="session_revoked"):
        await authenticate_platform(http_request(service), token=second["access_token"], identity_class=Identity)


async def test_cookie_signature_verified_once_per_http_request(actual_identity_service, monkeypatch):
    import jwt

    from bisheng.user.domain.services.platform_transport import access_credential
    from bisheng.utils.http_middleware import _apply_token_version_and_visible, _extract_http_access_token

    service, _ = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-web")
    sid, token = issued["session_id"], issued["access_token"]
    cookie = f"platform_session_hint={sid}; platform_access_{sid}={token}".encode()
    decode = Mock(wraps=jwt.decode)
    monkeypatch.setattr(jwt, "decode", decode)
    for count in (1, 2):
        request = http_request(service)
        request.scope["headers"] = [(b"cookie", cookie)]
        assert _extract_http_access_token(request) == token
        assert await _apply_token_version_and_visible(request, token) is None
        assert access_credential(request) == token
        await authenticate_platform(request, identity_class=Identity)
        await request.state.authenticated_activity.record()
        assert decode.call_count == count
        assert decode.call_args.kwargs["options"].get("verify_signature", True)


@pytest.mark.parametrize("business", [False, True])
async def test_desktop_reuses_verified_identity_and_signature_only_within_one_request(
    actual_identity_service, monkeypatch, business
):
    from bisheng.core.session_activity import business_activity
    from bisheng.dsh.api.dependencies import desktop_principal
    from bisheng.dsh.domain.services.access import DshAccessService

    service, engine = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-desktop")
    legacy = SimpleNamespace(check=AsyncMock(side_effect=AssertionError("duplicate identity lookup")))
    runtime = SimpleNamespace(
        access=DshAccessService("bisheng-dsh", None, legacy, None, platform_auth=service), platform_sessions=service
    )
    verify = Mock(wraps=service._verify_access)
    monkeypatch.setattr(service, "_verify_access", verify)
    statements = []

    def capture(connection, clause, multiparams, params, execution_options):
        if isinstance(clause, Select):
            statements.append(clause)

    event.listen(engine, "before_execute", capture)
    try:
        for count in (1, 2):
            request = http_request(service)
            request.scope["headers"] = [(b"authorization", f"Bearer {issued['access_token']}".encode())]
            request.scope["endpoint"] = business_activity(http=business)(lambda: None)
            statements.clear()
            principal = await desktop_principal(request, runtime)
            assert principal.session_id == issued["session_id"]
            assert verify.call_count == count
            assert len(statements) == (6 if business else 2)
            locked = [s for s in statements if s._for_update_arg is not None]
            assert [s.get_final_froms()[0].name for s in locked] == (
                ["user", "tenant", "user_tenant", "platform_session"] if business else []
            )
    finally:
        event.remove(engine, "before_execute", capture)


async def test_desktop_platform_rejects_blank_current_username(actual_identity_service):
    from bisheng.common.errcode.dsh import DshUserDisabledError
    from bisheng.dsh.domain.services.access import DshAccessService
    from bisheng.user.domain.models.user import User

    service, engine = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-desktop")
    with Session(engine) as db, db.begin():
        db.get(User, 701).user_name = "   "
    access = DshAccessService("bisheng-dsh", None, None, None, platform_auth=service)
    with pytest.raises(DshUserDisabledError):
        await access.authenticate("Bearer " + issued["access_token"])


async def test_activity_extends_only_current_refresh_and_rechecks_identity(actual_identity_service):
    from bisheng.user.domain.models.user import User

    service, engine = actual_identity_service
    now = service.now()
    service.now = lambda: now
    first = await service.issue(701, 901, "bisheng-mobile")
    rotated = await service.refresh(first["refresh_token"])
    cache = {}
    await service.inspect(rotated["access_token"], cache=cache)
    for _ in range(2):
        now += timedelta(seconds=1)
        await service.activity(rotated["access_token"], cache=cache)
        with Session(engine) as db:
            used, active = db.exec(select(PlatformRefreshToken).order_by(PlatformRefreshToken.generation)).all()
            session = db.exec(select(PlatformSession)).one()
            assert used.state == "USED" and used.expires_at < session.expires_at
            assert active.state == "ACTIVE" and active.expires_at == session.expires_at
            assert session.last_activity_at == now
            assert session.expires_at == now + timedelta(seconds=service.idle_seconds)
    with Session(engine) as db, db.begin():
        db.get(User, 701).delete = 1
    with pytest.raises(PlatformAuthError, match="session_revoked"):
        await service.activity(rotated["access_token"], cache=cache)
    with Session(engine) as db:
        assert db.exec(select(PlatformSession)).one().state == "REVOKED"


async def test_activity_does_not_renew_if_access_expires_waiting_for_lock(actual_identity_service, monkeypatch):
    from bisheng.user.domain.repositories.platform_session import PlatformSessionRepository

    service, engine = actual_identity_service
    issued_at = service.now().replace(microsecond=0)
    now = issued_at
    service.now = lambda: now
    issued = await service.issue(701, 901, "bisheng-desktop")
    cache = {}
    await service.inspect(issued["access_token"], cache=cache)
    original = PlatformSessionRepository.get

    def wait_for_lock(repo, sid, *, lock=False):
        nonlocal now
        if lock:
            now = issued_at + timedelta(seconds=service.access_seconds)
        return original(repo, sid, lock=lock)

    monkeypatch.setattr(PlatformSessionRepository, "get", wait_for_lock)
    with pytest.raises(PlatformAuthError, match="access_expired"):
        await service.activity(issued["access_token"], cache=cache)
    with Session(engine) as db:
        assert db.exec(select(PlatformSession)).one().last_activity_at == issued_at
        assert db.exec(select(PlatformRefreshToken)).one().expires_at == issued_at + timedelta(
            seconds=service.idle_seconds
        )


async def test_websocket_rechecks_the_same_credential_after_logout(actual_identity_service):
    service, _ = actual_identity_service
    issued = await service.issue(701, 901, "bisheng-mobile")
    websocket = WebSocket(
        {
            "type": "websocket",
            "headers": [],
            "app": SimpleNamespace(state=SimpleNamespace(platform_auth_service=service)),
        },
        receive=AsyncMock(),
        send=AsyncMock(),
    )
    await authenticate_platform(websocket, token=issued["access_token"], identity_class=Identity)
    await service.logout(issued["access_token"])
    with pytest.raises(PlatformAuthError, match="session_revoked"):
        await authenticate_platform(websocket, token=issued["access_token"], identity_class=Identity)
