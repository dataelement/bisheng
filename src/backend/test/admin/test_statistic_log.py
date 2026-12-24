"""HTTP boundary tests for the platform-only statistic log."""

import secrets
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient

from bisheng.admin.api.endpoints.statistic_log import router
from bisheng.admin.application import request_admission
from bisheng.admin.domain.services import statistic_log
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.exceptions.auth import AuthJWTException

URL = "/api/v1/admin/statistic-log"


@pytest.fixture
def log(tmp_path, monkeypatch):
    path = tmp_path / "statistic.log"
    monkeypatch.setattr(statistic_log, "STATISTIC_LOG", path)
    return path


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr("bisheng.user.domain.services.jwt_secret.resolve_jwt_secret", lambda: secrets.token_hex(32))
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(router, prefix="/api/v1")
    request_admission.install_request_admission(app)

    @app.exception_handler(AuthJWTException)
    def unauthorized(request, exc):
        return JSONResponse({}, status_code=401)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def login(monkeypatch, *, platform=False, roles=None):
    user = UserPayload(user_id=7, user_name="fixture", tenant_id=1, user_role=roles or [], is_global_super=platform)
    monkeypatch.setattr(request_admission, "authenticate_browser", AsyncMock(return_value=user))


@pytest.mark.parametrize("roles", [[], [1]])
async def test_non_platform_users_are_denied(client, log, monkeypatch, roles):
    login(monkeypatch, roles=roles)
    log.write_bytes(b"private")
    response = await client.get(URL)
    assert response.status_code == 403
    assert b"private" not in response.content


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer fixture"}, {"X-API-Key": "fixture"}])
async def test_no_browser_session(client, log, headers):
    log.write_bytes(b"private")
    response = await client.get(URL, headers=headers)
    assert response.status_code in (401, 403)
    assert b"private" not in response.content


async def test_super_admin_downloads_only_current_file(client, log, monkeypatch):
    login(monkeypatch, platform=True)
    log.write_bytes(b"log line\n" * 10000)
    other = log.with_name("other.log")
    other.write_bytes(b"other")
    response = await client.get(URL)
    assert response.status_code == 200
    assert response.content == log.read_bytes()
    assert "no-store" in response.headers["cache-control"]
    assert "statistic.log" in response.headers["content-disposition"]
    assert (await client.get(URL, params={"file_path": str(other)})).status_code == 400


async def test_missing_or_linked_log_is_unavailable(client, log, monkeypatch):
    login(monkeypatch, platform=True)
    assert (await client.get(URL)).status_code == 404
    other = log.with_name("other.log")
    other.write_bytes(b"private")
    log.symlink_to(other)
    assert (await client.get(URL)).status_code == 404


def test_rotation_and_appends_do_not_change_download_boundary(log):
    log.write_bytes(b"start")
    stream, length = statistic_log.open_statistic_log()
    with log.open("ab") as writer:
        writer.write(b"later")
    log.rename(log.with_suffix(".old"))
    log.write_bytes(b"replacement")
    assert b"".join(statistic_log.read_snapshot(stream, length)) == b"start"
    assert stream.closed
