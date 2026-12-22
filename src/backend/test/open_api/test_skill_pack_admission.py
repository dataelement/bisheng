"""Exercise the assembled routes, including request admission and the 401 handler."""

from io import BytesIO
from secrets import token_hex
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from bisheng.main import app
from bisheng.user.domain.services import jwt_secret
from bisheng.user.domain.services.auth import AuthJwt


@pytest.fixture
def client(monkeypatch):
    secret = token_hex(32)
    monkeypatch.setattr(jwt_secret, "resolve_jwt_secret", lambda: secret)
    return TestClient(app)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer example-pat"}])
def test_skill_pack_download_needs_no_session(client, headers):
    response = client.get("/api/v1/open-api/skill-packs/knowledge-search", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(response.content)) as pack:
        assert "knowledge-search/SKILL.md" in pack.namelist()


def test_unknown_pack_still_rejected(client):
    response = client.get("/api/v1/open-api/skill-packs/unknown")
    assert response.json()["status_code"] == 26026


@pytest.mark.parametrize(
    ("case", "detail"),
    [
        ("missing", "Authentication required"),
        ("expired", "Token expired"),
        ("signature", "Invalid token signature"),
        ("malformed", "Invalid token"),
    ],
)
def test_personal_token_route_stays_protected(client, case, detail):
    auth = AuthJwt()
    headers = {}
    if case == "signature":
        auth.jwt_secret = token_hex(32)
    if case != "missing":
        token = auth.create_access_token({}, expires_in=-60 if case == "expired" else 60)
        headers["Authorization"] = "Bearer malformed" if case == "malformed" else f"Bearer {token}"

    response = client.get("/api/v1/me/api-token", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": detail}
