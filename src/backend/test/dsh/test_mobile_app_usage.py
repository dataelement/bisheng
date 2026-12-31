"""Mobile guide AC-01 through AC-04. Exercise the desktop route against isolated SQL history."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core import database
from bisheng.core.context.tenant import get_current_tenant_id, is_strict_tenant_filter
from bisheng.dsh.domain.models.mobile_session import DshMobileSession
from bisheng.dsh.domain.repositories.identities import read_mobile_app_used
from bisheng.user.domain.models.platform_session import PlatformSession
from test.dsh.test_access import token
from test.dsh.test_profile_avatar import profile_runtime as _profile_runtime

profile_runtime = _profile_runtime
PAST = datetime(2020, 1, 1)


def login(*, tenant=2, user=1001, client="bisheng-mobile", delivery="BOUND", legacy=False):
    fields = {
        "session_id": uuid4().hex,
        "tenant_id": tenant,
        "user_id": user,
        "created_at": PAST,
        "expires_at": PAST + timedelta(days=1),
        "state": "REVOKED",
    }
    if legacy:
        return DshMobileSession(**fields)
    return PlatformSession(**fields, client_id=client, delivery_state=delivery, last_activity_at=PAST)


@pytest.fixture
async def history(async_db_engine, monkeypatch):
    async with async_db_engine.begin() as conn:
        for model in (PlatformSession, DshMobileSession):
            await conn.run_sync(model.__table__.create, checkfirst=True)

    @asynccontextmanager
    async def read_session():
        assert get_current_tenant_id() == 2
        assert is_strict_tenant_filter()
        async with AsyncSession(async_db_engine) as session:
            yield session

    monkeypatch.setattr(database, "get_async_db_session", read_session)
    async with AsyncSession(async_db_engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture
async def desktop(profile_runtime):
    app, runtime, _records, _avatar = profile_runtime
    runtime.identity.mobile_usage_reader = read_mobile_app_used
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://bisheng.example",
        headers={"Authorization": "Bearer " + token()},
    ) as client:
        yield client
    runtime.sessions.record_activity.assert_not_awaited()


async def check_profile(client, expected):
    response = await client.get("/api/v1/dsh/profile?user_id=999&tenant_id=999")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["tenant"]["id"] == "2" and data["user"]["id"] == "1001"
    assert data["mobile_app"] == {"used": expected}


async def test_only_completed_mobile_logins_for_the_current_account_count(desktop, history):
    await check_profile(desktop, False)
    history.add_all(
        [
            login(client="bisheng-web"),
            login(client="bisheng-desktop"),
            login(delivery="PENDING_WEB_BIND"),
            login(tenant=999),
            login(user=999),
            login(tenant=999, legacy=True),
            login(user=999, legacy=True),
        ]
    )
    await history.commit()
    await check_profile(desktop, False)
    row = login()
    row.state = "ACTIVE"
    row.expires_at = datetime(2099, 1, 1)
    history.add(row)
    await history.commit()
    await check_profile(desktop, True)
    row.state = "REVOKED"
    row.expires_at = PAST + timedelta(days=1)
    await history.commit()
    await check_profile(desktop, True)


async def test_old_phone_login_still_counts_after_expiry(desktop, history):
    history.add(login(legacy=True))
    await history.commit()
    await check_profile(desktop, True)


async def test_unavailable_history_is_unknown_and_does_not_block_profile(desktop, history):
    await (await history.connection()).run_sync(DshMobileSession.__table__.drop)
    await history.commit()
    await check_profile(desktop, None)
    history.add(login())
    await history.commit()
    await check_profile(desktop, True)
