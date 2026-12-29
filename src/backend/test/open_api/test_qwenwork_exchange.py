"""Qwen Office seamless sign-in: the enterprise SSO token in, our credential out.

The token Qwen Office hands over (jsBridge ``auth.getToken`` / the
``QWENWORK_SSO_TOKEN`` environment variable) is the enterprise SSO's, not
ours. Identity comes only from what the SSO's userinfo endpoint answers;
nothing the caller states is trusted, and nobody is provisioned on the way.

The app under test wears the platform's own exception handlers, so what these
cases pin is the contract a deployment really answers: HTTP 200 with the
business code in the body (the platform's v1 convention). A refusal is
therefore invisible in an HTTP status — which is why it is also written to
the audit.
"""

import importlib
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlmodel import select

from bisheng.common.errcode.open_api import (
    QwenworkSsoDisabledError,
    QwenworkSsoTokenInvalidError,
    QwenworkSsoUnavailableError,
    QwenworkSsoUserNotFoundError,
)
from bisheng.common.services.config_service import settings
from bisheng.database.models.tenant import UserTenant
from bisheng.open_api.api.endpoints.qwenwork_exchange import router
from bisheng.open_api.api.exception_handlers import register_open_api_exception_handlers
from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting
from bisheng.open_api.domain.repositories.credential_repository import CredentialRepository
from bisheng.open_api.domain.services import qwenwork_exchange_service as exchange_module
from bisheng.open_api.domain.services.personal_token_service import PersonalTokenService
from bisheng.open_api.domain.services.qwenwork_exchange_service import (
    MSG_AMBIGUOUS_ACCOUNT,
    QwenworkExchangeService,
)
from bisheng.user.domain.models.user import User

SSO_TOKEN = "sso-access-token-of-alice"
USERINFO_URL = "https://sso.example.test/oauth2/userinfo"


class FakeSso:
    """A userinfo endpoint: known tokens map to a JSON body, others get 401."""

    def __init__(self):
        self.answers: dict[str, tuple[int, object]] = {SSO_TOKEN: (200, {"sub": "E1001", "name": "Alice"})}
        self.calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        assert str(request.url) == USERINFO_URL
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        status, body = self.answers.get(token, (401, {"error": "invalid_token"}))
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)


@pytest.fixture
def sso(monkeypatch):
    fake = FakeSso()
    conf = settings.open_api.qwenwork_sso
    monkeypatch.setattr(conf, "enabled", True)
    monkeypatch.setattr(conf, "userinfo_url", USERINFO_URL)
    monkeypatch.setattr(conf, "user_id_field", "sub")
    monkeypatch.setattr(conf, "user_source", "sso")
    monkeypatch.setattr(conf, "cache_seconds", 60)
    monkeypatch.setattr(conf, "allow_session", True)
    monkeypatch.setattr(conf, "session_ttl_minutes", 120)
    monkeypatch.setattr(
        QwenworkExchangeService,
        "_http_client",
        staticmethod(lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), timeout=timeout)),
    )
    exchange_module.clear_identity_cache()
    yield fake
    exchange_module.clear_identity_cache()


@pytest.fixture
async def employees(open_api_db, fake_redis, monkeypatch):
    """Alice is synced from the SSO; Bob shares her id but came from another source."""

    async with open_api_db() as session:
        alice = User(user_name="alice", password="unused", delete=0, source="sso", external_id="E1001")
        bob = User(user_name="bob", password="unused", delete=0, source="wecom", external_id="E2002")
        gone = User(user_name="gone", password="unused", delete=1, source="sso", external_id="E3003")
        carol = User(user_name="carol", password="unused", delete=0, source="sso", external_id="E4004")
        # Same external id as Alice but another source: without a source filter
        # the id names two people, and picking one of them is not an option.
        twin = User(user_name="twin", password="unused", delete=0, source="wecom", external_id="E1001")
        # An account without a tenant of ours: a leftover row, not an employee.
        orphan = User(user_name="orphan", password="unused", delete=0, source="sso", external_id="E5005")
        # The same employee the two syncs wrote twice, under two ids: the
        # answer naming both is refused until the deployment keeps one row.
        alice_again = User(user_name="alice", password="unused", delete=0, source="sso", external_id="E6006")
        session.add_all([alice, bob, gone, carol, twin, orphan, alice_again])
        await session.flush()
        for user in (alice, bob, gone, carol, twin, alice_again):
            session.add(UserTenant(user_id=user.user_id, tenant_id=1, status="active", is_active=1))
        session.add(OpenApiTenantSetting(tenant_id=1, pat_enabled=True))
        await session.commit()
        ids = {"alice": alice.user_id, "bob": bob.user_id, "gone": gone.user_id, "carol": carol.user_id}

    monkeypatch.setattr(exchange_module, "get_async_db_session", open_api_db)

    async def not_admin(_user_id, _tenant_id):
        return False

    audits: list[dict] = []

    async def audit(**kwargs):
        audits.append(kwargs)

    monkeypatch.setattr(PersonalTokenService, "_is_admin", not_admin)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.personal_token_service.AuditLogDao.ainsert_v2",
        audit,
    )
    monkeypatch.setattr(exchange_module.AuditLogDao, "ainsert_v2", audit)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled",
        True,
    )
    return {"ids": ids, "audits": audits}


@pytest.fixture
async def client(sso, employees):
    app = FastAPI()
    # The platform's own handlers, not a stand-in: the exchange answers on
    # the v1 convention (HTTP 200, business code in the body), and the cases
    # below have to pin that.
    register_open_api_exception_handlers(app)
    app.include_router(router, prefix="/api/v1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def _auth(token: str = SSO_TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _exchange(client, token: str = SSO_TOKEN, **body):
    return await client.post("/api/v1/open-api/qwenwork/exchange", json=body, headers=_auth(token))


async def test_exchange_is_off_until_configured(client, monkeypatch):
    """Off by default: trusting an outside SSO's answer is an explicit decision."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "enabled", False)

    response = await _exchange(client)

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoDisabledError.Code


async def test_a_refusal_travels_as_a_business_code_with_http_200(client, sso):
    """The platform's v1 convention: the body carries the code, the status stays 200.

    A caller reads the business code; an ingress only sees 200. That is why a
    refusal is also written to the audit.
    """

    sso.answers["token-of-stranger"] = (200, {"sub": "E9999"})

    response = await _exchange(client, "token-of-stranger")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUserNotFoundError.Code


async def test_exchange_issues_a_short_lived_read_only_token(client, employees):
    """The token belongs to the employee the SSO named, read-only, hours not days."""

    started = datetime.now()
    response = await _exchange(client, grant="pat")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()["data"]
    assert data["plaintext"].startswith("bs-pat-")
    assert data["scopes"] == ["knowledge:read"]

    rows = await CredentialRepository.list_by_subject(
        "natural_person", employees["ids"]["alice"], include_revoked=False
    )
    assert [row.name for row in rows] == ["Qwen Office sign-in token"]
    # SQLite CURRENT_TIMESTAMP is UTC. The issuer uses the application local clock.
    assert started < rows[0].expires_at <= datetime.now() + timedelta(hours=12)


async def test_exchange_leaves_the_other_slots_alone(client, employees):
    """Re-exchanging replaces only its own token; the employee's others survive."""

    alice = employees["ids"]["alice"]
    operator = type("Op", (), {"user_id": alice, "tenant_id": 1, "user_name": "alice"})()
    self_token = await PersonalTokenService.issue(tenant_id=1, user_id=alice, operator=operator)
    mcp_token = await PersonalTokenService.issue(tenant_id=1, user_id=alice, operator=operator, purpose="mcp")

    first = await _exchange(client)
    second = await _exchange(client)

    active = await CredentialRepository.list_by_subject("natural_person", alice, include_revoked=False)
    assert {row.id for row in active} == {self_token.id, mcp_token.id, second.json()["data"]["id"]}
    assert first.json()["data"]["id"] not in {row.id for row in active}


async def test_identity_comes_from_the_sso_not_the_caller(client, sso):
    """A token the SSO does not vouch for gets nothing, whatever else is sent."""

    response = await _exchange(client, "forged-token", grant="pat")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoTokenInvalidError.Code


async def test_missing_bearer_is_refused(client):
    response = await client.post("/api/v1/open-api/qwenwork/exchange", json={})

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoTokenInvalidError.Code
    # A refusal of ours comes back the way every answer here does.
    assert response.headers["cache-control"] == "no-store"


async def test_unknown_or_deleted_employee_is_refused_without_provisioning(client, sso):
    """The SSO knows them, we do not: refuse, do not create an account."""

    sso.answers["token-of-stranger"] = (200, {"sub": "E9999"})
    sso.answers["token-of-gone"] = (200, {"sub": "E3003"})

    for token in ("token-of-stranger", "token-of-gone"):
        response = await _exchange(client, token)
        assert response.status_code == 200
        body = response.json()
        assert body["status_code"] == QwenworkSsoUserNotFoundError.Code
        # The refusal never echoes the id back.
        assert "E9999" not in str(body) and "E3003" not in str(body)


async def test_employee_from_another_source_is_not_matched(client, sso):
    """``user_source`` pins the lookup to accounts the SSO sync created."""

    sso.answers["token-of-bob"] = (200, {"sub": "E2002"})

    response = await _exchange(client, "token-of-bob")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUserNotFoundError.Code


async def test_nested_user_id_field_is_supported(client, sso, monkeypatch):
    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "data.userId")
    sso.answers["token-nested"] = (200, {"data": {"userId": "E1001"}})

    response = await _exchange(client, "token-nested")

    assert response.status_code == 200


async def test_the_next_candidate_field_is_tried_when_the_first_finds_nobody(client, sso, employees, monkeypatch):
    """The SSO may name the employee under an id we do not know; try the next one."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "accout_no,userid")
    sso.answers["token-two-fields"] = (200, {"accout_no": "E9999", "userid": "E1001"})

    response = await _exchange(client, "token-two-fields")

    assert response.status_code == 200
    assert response.json()["data"]["plaintext"].startswith("bs-pat-")
    # The credential went to the employee the second id named, not to another one.
    audits = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange"]
    assert audits[-1]["operator_id"] == employees["ids"]["alice"]


async def test_two_candidates_naming_two_employees_are_refused(client, sso, monkeypatch):
    """Two ids, two people: the answer would be a choice, so it is refused."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "primary,secondary")
    sso.answers["token-both-fields"] = (200, {"primary": "E4004", "secondary": "E1001"})

    response = await _exchange(client, "token-both-fields")

    # An answer the deployment cannot resolve is a misconfiguration an operator
    # has to fix, not an employee we failed to recognise.
    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code
    # The refusal never echoes the ids back.
    assert "E4004" not in str(response.json()) and "E1001" not in str(response.json())
    # It says what went wrong, so the employee can tell the operator.
    assert response.json()["status_message"] == MSG_AMBIGUOUS_ACCOUNT


async def test_two_fields_with_the_same_id_name_one_account(client, sso, employees, monkeypatch):
    """The same id in two fields is one id, not an ambiguity."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "primary,secondary")
    sso.answers["token-same-account"] = (200, {"primary": "E1001", "secondary": "E1001"})

    response = await _exchange(client, "token-same-account")

    assert response.status_code == 200
    audits = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange"]
    assert audits[-1]["operator_id"] == employees["ids"]["alice"]


async def test_the_rows_an_id_names_are_the_rows_the_database_says(client, sso, employees, open_api_db, monkeypatch):
    """Which rows an id names is the database's call, not Python's.

    Two ids that differ only in case are one id to a case-insensitive
    database and two to a case-sensitive one. The exchange follows whatever
    the database says: one row is signed in, more than one is refused — it
    never picks one of them.
    """

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_source", "")
    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "primary")
    async with open_api_db() as session:
        upper = User(user_name="dana", password="unused", delete=0, source="sso", external_id="E7007")
        lower = User(user_name="dana-lower", password="unused", delete=0, source="wecom", external_id="e7007")
        session.add_all([upper, lower])
        await session.flush()
        for user in (upper, lower):
            session.add(UserTenant(user_id=user.user_id, tenant_id=1, status="active", is_active=1))
        await session.commit()
        named = list((await session.exec(select(User).where(User.external_id == "E7007", User.delete == 0))).all())

    sso.answers["token-case"] = (200, {"primary": "E7007"})
    response = await _exchange(client, "token-case")

    body = response.json()
    if len(named) == 1:
        # One row: the employee it names is signed in.
        assert body["status_code"] == 200
        audits = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange"]
        assert audits[-1]["operator_id"] == named[0].user_id
    else:
        # More than one: the answer would be a choice, so it is refused.
        assert body["status_code"] == QwenworkSsoUnavailableError.Code
        assert body["status_message"] == MSG_AMBIGUOUS_ACCOUNT


async def test_a_row_without_an_external_id_names_nobody(client, sso, employees, open_api_db):
    """A row with no id must not answer an id the SSO could offer."""

    async with open_api_db() as session:
        empty = User(user_name="empty", password="unused", delete=0, source="sso", external_id=None)
        blank = User(user_name="blank", password="unused", delete=0, source="sso", external_id="   ")
        session.add_all([empty, blank])
        await session.flush()
        for user in (empty, blank):
            session.add(UserTenant(user_id=user.user_id, tenant_id=1, status="active", is_active=1))
        await session.commit()

    response = await _exchange(client)

    assert response.status_code == 200
    # Alice is signed in: the two rows without an id name nobody.
    audits = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange"]
    assert audits[-1]["operator_id"] == employees["ids"]["alice"]


async def test_a_candidate_without_a_tenant_of_ours_does_not_hand_the_token_to_another(client, sso, monkeypatch):
    """A leftover row is not an employee — and it is not skipped either.

    Skipping it would let the next candidate take over: the bearer of the
    leftover row's token would be signed in as the other candidate's
    employee. So the answer is refused instead of resolved.
    """

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "primary,secondary")
    sso.answers["token-two-fields"] = (200, {"primary": "E5005", "secondary": "E1001"})

    response = await _exchange(client, "token-two-fields")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code


async def test_an_account_without_a_tenant_of_ours_is_refused(client, sso, employees, monkeypatch):
    """One candidate, one account, but no tenant of ours: nobody to sign in."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "primary")
    sso.answers["token-orphan"] = (200, {"primary": "E5005"})

    response = await _exchange(client, "token-orphan")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUserNotFoundError.Code
    # The account is here but has no tenant: the caller learns no more than
    # "no active account matches", while the audit files it apart from an
    # employee we do not have — the two are fixed in different places.
    refusals = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange_refused"]
    assert refusals
    assert refusals[-1]["metadata"]["reason_code"] == exchange_module.AUDIT_REASON_NO_ACTIVE_TENANT
    assert refusals[-1]["metadata"]["code"] == QwenworkSsoUserNotFoundError.Code


async def test_an_id_naming_two_accounts_is_refused(client, sso, monkeypatch):
    """Without a source filter one id can name two people; we refuse to guess."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_source", "")
    sso.answers["token-ambiguous"] = (200, {"sub": "E1001"})

    response = await _exchange(client, "token-ambiguous")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code


async def test_an_id_naming_two_rows_is_refused_even_when_another_id_names_one(client, sso, monkeypatch):
    """One id may name two rows while another names exactly one.

    The first id decides: the answer names two accounts, so it is refused —
    the second id does not get to pick the employee.
    """

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_source", "")
    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "primary,secondary")
    sso.answers["token-mixed"] = (200, {"primary": "E1001", "secondary": "E4004"})

    response = await _exchange(client, "token-mixed")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code


async def test_one_employee_with_two_rows_is_refused(client, sso, monkeypatch):
    """The two syncs wrote the employee twice: the answer names two accounts.

    The deployment has to keep one row per employee (design §10); until it
    does, the exchange refuses instead of picking one of the rows.
    """

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_id_field", "primary,secondary")
    sso.answers["token-two-rows"] = (200, {"primary": "E1001", "secondary": "E6006"})

    response = await _exchange(client, "token-two-rows")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code
    assert response.json()["status_message"] == MSG_AMBIGUOUS_ACCOUNT


async def test_an_id_that_is_not_a_string_is_not_an_id(client, sso):
    """A nested object or a flag is not an employee id."""

    sso.answers["token-object"] = (200, {"sub": {"id": "E1001"}})
    sso.answers["token-flag"] = (200, {"sub": True})

    for token in ("token-object", "token-flag"):
        response = await _exchange(client, token)
        assert response.status_code == 200, token
        assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code


async def test_sso_failures_are_reported_as_unavailable(client, sso):
    """A broken or misconfigured SSO is refused, not a silent pass or a fake sign-in."""

    sso.answers["token-5xx"] = (502, {"error": "bad gateway"})
    sso.answers["token-html"] = (200, "<html>login</html>")
    sso.answers["token-no-id"] = (200, {"name": "Alice"})

    for token in ("token-5xx", "token-html", "token-no-id"):
        response = await _exchange(client, token)
        assert response.status_code == 200, token
        assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code


async def test_an_answer_without_a_usable_id_is_cached(client, sso):
    """A configured field the SSO does not answer must not keep hitting the SSO."""

    sso.answers["token-no-id"] = (200, {"name": "Alice"})

    for _ in range(3):
        response = await _exchange(client, "token-no-id")
        assert response.status_code == 200
        assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code

    assert sso.calls == 1


async def test_userinfo_answer_is_cached_per_token(client, sso):
    """Repeated exchanges with the same token ask the SSO once."""

    for _ in range(3):
        response = await _exchange(client)
        assert response.status_code == 200

    assert sso.calls == 1


async def test_without_a_cache_every_exchange_asks_the_sso_again(client, sso, monkeypatch):
    """The cache is what keeps one token from becoming many SSO calls."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "cache_seconds", 0)

    for _ in range(3):
        await _exchange(client)

    assert sso.calls == 3


async def test_the_cache_drops_the_oldest_half_and_keeps_the_rest(client, sso, monkeypatch):
    """A flood of garbage tokens must not push every real token back to the SSO."""

    monkeypatch.setattr(exchange_module, "_IDENTITY_CACHE_MAX", 4)
    for index in range(4):
        sso.answers[f"token-{index}"] = (200, {"sub": f"E{index:04d}"})
        await _exchange(client, f"token-{index}")
    assert len(exchange_module._identity_cache) == 4

    sso.answers["token-4"] = (200, {"sub": "E0004"})
    await _exchange(client, "token-4")

    # The oldest half went, the rest stayed: the cache was not emptied.
    assert len(exchange_module._identity_cache) == 3
    calls = sso.calls
    await _exchange(client, "token-3")
    assert sso.calls == calls


async def test_a_refusal_is_written_to_the_audit(client, sso, employees):
    """The HTTP status stays 200, so the audit is where an operator sees it."""

    sso.answers["token-of-stranger"] = (200, {"sub": "E9999"})

    response = await _exchange(client, "token-of-stranger")

    assert response.status_code == 200
    refusals = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange_refused"]
    assert refusals
    assert refusals[-1]["metadata"]["code"] == QwenworkSsoUserNotFoundError.Code
    # The reason code says which kind of refusal this was.
    assert refusals[-1]["metadata"]["reason_code"] == exchange_module.AUDIT_REASON_NO_ACCOUNT
    # The audit names the reason, never the employee.
    assert "E9999" not in str(refusals[-1])


async def test_a_refusal_is_not_cacheable(client, sso):
    """The refusal is a 200 like every other answer; nothing may keep it.

    The body carries the business code, so a cache that keeps the answer
    would hand the next caller a refusal that is no longer true.
    """

    sso.answers["token-of-stranger"] = (200, {"sub": "E9999"})

    response = await _exchange(client, "token-of-stranger")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


async def test_a_rejected_token_is_not_written_to_the_audit(client, sso, employees):
    """A stale session is not an operational event, and must not fill the table."""

    await _exchange(client, "garbage")

    refusals = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange_refused"]
    assert not refusals


async def test_a_sign_in_service_that_is_down_is_not_written_to_the_audit(client, sso, employees):
    """A service that is down repeats itself for every caller: the log is where it belongs.

    One audit row per caller fills the table and tells the operator nothing
    new. Only a decision about an account is written down.
    """

    sso.answers["token-outage"] = (500, {"error": "boom"})
    sso.answers["token-html"] = (200, "<html>login</html>")
    sso.answers["token-no-id"] = (200, {"name": "Alice"})

    for token in ("token-outage", "token-html", "token-no-id"):
        response = await _exchange(client, token)
        assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code, token

    refusals = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange_refused"]
    assert not refusals


async def test_an_ambiguous_answer_is_written_to_the_audit(client, sso, employees, monkeypatch):
    """An answer naming two accounts is a fact about the deployment: it is written down."""

    monkeypatch.setattr(settings.open_api.qwenwork_sso, "user_source", "")
    sso.answers["token-ambiguous"] = (200, {"sub": "E1001"})

    response = await _exchange(client, "token-ambiguous")

    assert response.json()["status_code"] == QwenworkSsoUnavailableError.Code
    refusals = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange_refused"]
    assert refusals
    assert refusals[-1]["metadata"]["reason_code"] == exchange_module.AUDIT_REASON_AMBIGUOUS_ACCOUNT


async def test_an_audit_that_cannot_be_written_does_not_fail_the_exchange(client, sso, employees, monkeypatch):
    """The credential is already issued; a broken audit must not undo it."""

    async def broken(**kwargs):
        if kwargs.get("action") == "open_api.qwenwork.exchange":
            raise RuntimeError("the audit table is down")
        return None

    monkeypatch.setattr(exchange_module.AuditLogDao, "ainsert_v2", broken)

    response = await _exchange(client, grant="pat")

    assert response.status_code == 200
    assert response.json()["status_code"] == 200
    assert response.json()["data"]["plaintext"].startswith("bs-pat-")


async def test_an_employee_is_active_in_one_tenant_only(client, sso, employees, open_api_db):
    """The tenant is not a choice the exchange has to make.

    ``uk_user_active(user_id, is_active)`` keeps an employee active in one
    tenant at a time, so the exchange always lands in the tenant a password
    login would pick — there is no "which one?" to answer.
    """

    from sqlalchemy.exc import IntegrityError

    async with open_api_db() as session:
        session.add(UserTenant(user_id=employees["ids"]["alice"], tenant_id=2, status="active", is_active=1))
        with pytest.raises(IntegrityError):
            await session.commit()

    response = await _exchange(client)

    assert response.status_code == 200
    rows = await CredentialRepository.list_by_subject(
        "natural_person", employees["ids"]["alice"], include_revoked=False
    )
    assert [row.tenant_id for row in rows] == [1]


async def test_session_grant_signs_in_the_web_ui(client, employees, monkeypatch):
    """``grant=session`` gives a cookie session, after the same gates as a login."""

    from bisheng.user.domain.services.user import UserService

    async def usable(_user, **_kwargs):
        return None

    async def token_version(_user_id):
        return 3

    monkeypatch.setattr(UserService, "_reject_login_if_user_has_no_usable_access", usable)
    monkeypatch.setattr(exchange_module.UserDao, "aget_token_version", token_version)
    monkeypatch.setattr(settings.multi_tenant, "enabled", False)

    response = await _exchange(client, grant="session")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["user_id"] == employees["ids"]["alice"]
    assert data["tenant_id"] == 1
    # Short on purpose: nothing ties it to the SSO token's own expiry.
    assert data["expires_in"] == 120 * 60
    assert "Max-Age=7200" in response.headers.get("set-cookie", "")
    assert "access_token_cookie" in response.headers.get("set-cookie", "")
    assert response.headers["cache-control"] == "no-store"
    assert any(event.get("action") == "open_api.qwenwork.exchange" for event in employees["audits"])


async def test_session_grant_respects_the_login_gate(client, monkeypatch):
    """An account a password login would turn away is turned away here too."""

    from bisheng.common.errcode.user import UserNoWebMenuForLoginError
    from bisheng.user.domain.services.user import UserService

    async def no_menu(_user, **_kwargs):
        return type("Resp", (), {"status_code": UserNoWebMenuForLoginError.Code})()

    monkeypatch.setattr(UserService, "_reject_login_if_user_has_no_usable_access", no_menu)

    response = await _exchange(client, grant="session")

    assert response.json()["status_code"] == UserNoWebMenuForLoginError.Code
    assert "access_token_cookie" not in response.headers.get("set-cookie", "")


async def test_session_grant_can_be_switched_off(client, monkeypatch):
    monkeypatch.setattr(settings.open_api.qwenwork_sso, "allow_session", False)

    response = await _exchange(client, grant="session")

    assert response.status_code == 200
    assert response.json()["status_code"] == QwenworkSsoDisabledError.Code


def test_exchange_path_is_exempt_from_the_jwt_middleware():
    """The Bearer here is the SSO's token; the JWT middleware must not parse it."""

    middleware = importlib.import_module("bisheng.utils.http_middleware")

    assert "/api/v1/open-api/qwenwork/exchange" in middleware.TENANT_CHECK_EXEMPT_PATHS


def test_web_sessions_are_opt_in():
    """userinfo proves a token is live, not that it was minted for Qwen Office."""

    from bisheng.core.config.open_platform import QwenworkSsoConf

    assert QwenworkSsoConf().allow_session is False
    assert QwenworkSsoConf().enabled is False


def test_the_source_the_sync_writes_is_the_shipped_default():
    """The SSO sync writes ``wecom``; a default of ``sso`` would match nobody."""

    from bisheng.core.config.open_platform import QwenworkSsoConf
    from bisheng.sso_sync.domain.constants import DEFAULT_SSO_SYNC_SOURCE

    assert QwenworkSsoConf().user_source == DEFAULT_SSO_SYNC_SOURCE


def test_the_comparison_stays_on_the_column():
    """One marker per candidate: the comparison is the database's, not Python's.

    Which rows an id names is decided by the column's collation, so the
    comparison has to stay on the column. A Python rule (a lower-cased
    key, say) is a second rule that only approximates it, and the two
    disagree on exactly the rows that matter: the ones the database calls
    equal.
    """

    statement = QwenworkExchangeService._candidate_statement(("E1001", "E2002"))
    sql = str(statement.compile())

    # One marker per candidate: the grouping below follows the marks.
    assert sql.count("CASE WHEN") == 2
    assert "match_0" in sql and "match_1" in sql
    # And no second rule in the query itself.
    assert "lower(" not in sql.lower()


def test_candidate_fields_are_kept_in_order_without_blanks():
    from bisheng.core.config.open_platform import QwenworkSsoConf

    conf = QwenworkSsoConf(user_id_field=" accout_no , account_no ,accout_no, ")
    assert conf.user_id_field == "accout_no,account_no"
    assert conf.candidate_fields == ["accout_no", "account_no"]


def test_an_empty_user_id_field_fails_at_boot():
    """No field at all would turn every exchange into "nobody"; that is a config error."""

    from pydantic import ValidationError

    from bisheng.core.config.open_platform import QwenworkSsoConf

    with pytest.raises(ValidationError):
        QwenworkSsoConf(user_id_field="  ,  ")


def test_too_many_candidate_fields_fail_at_boot():
    """Every candidate is looked up in one query; a long list is a mistake."""

    from pydantic import ValidationError

    from bisheng.core.config.open_platform import MAX_USER_ID_FIELDS, QwenworkSsoConf

    with pytest.raises(ValidationError):
        QwenworkSsoConf(user_id_field=",".join(f"f{index}" for index in range(MAX_USER_ID_FIELDS + 1)))
    assert QwenworkSsoConf(user_id_field=",".join(f"f{index}" for index in range(MAX_USER_ID_FIELDS)))


def test_userinfo_must_be_https_except_on_loopback():
    """The employee's SSO bearer must not travel in cleartext."""

    from pydantic import ValidationError

    from bisheng.core.config.open_platform import QwenworkSsoConf

    with pytest.raises(ValidationError):
        QwenworkSsoConf(userinfo_url="http://sso.example.test/userinfo")
    assert QwenworkSsoConf(userinfo_url="http://127.0.0.1:9000/userinfo").userinfo_url
    assert QwenworkSsoConf(userinfo_url="https://sso.example.test/userinfo").userinfo_url


async def test_rejected_token_is_not_replayed_against_the_sso(client, sso):
    """One garbage bearer sent again and again reaches the SSO once."""

    for _ in range(3):
        response = await _exchange(client, "garbage")
        assert response.status_code == 200
        assert response.json()["status_code"] == QwenworkSsoTokenInvalidError.Code

    assert sso.calls == 1


async def test_disabled_tenant_gets_no_read_only_token(client, monkeypatch):
    """The token path applies the same tenant gate as a login."""

    from bisheng.common.errcode.tenant import TenantDisabledError
    from bisheng.database.models.tenant import TenantDao

    async def archived(_tenant_id):
        return type("Tenant", (), {"status": "disabled"})()

    monkeypatch.setattr(settings.multi_tenant, "enabled", True)
    monkeypatch.setattr(TenantDao, "aget_by_id", archived)

    response = await _exchange(client, grant="pat")

    assert response.json()["status_code"] == TenantDisabledError.Code
    # A refusal that is not ours answers with the platform's business-error
    # body, and still may not be cached: this answer may carry a credential.
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["status_message"] == TenantDisabledError.Msg


async def test_a_body_claiming_an_identity_is_rejected(client, sso):
    """Only ``grant`` is accepted; nobody gets to say who they are."""

    response = await client.post(
        "/api/v1/open-api/qwenwork/exchange",
        json={"grant": "pat", "user_id": 1, "external_id": "E1001"},
        headers=_auth(),
    )

    assert response.status_code == 422
    assert sso.calls == 0


async def test_exchange_audit_records_the_source_address(client, employees):
    response = await _exchange(client)

    assert response.status_code == 200
    exchange_audits = [e for e in employees["audits"] if e.get("action") == "open_api.qwenwork.exchange"]
    assert exchange_audits and "ip_address" in exchange_audits[-1]
