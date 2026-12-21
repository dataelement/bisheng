"""T032 — the five-step entry verdict, in the order that defines what leaks.

Every test here is a statement about what a *stranger* can learn from
``/apps/{slug}``. The ordering assertions are as load bearing as the allow
path: a correct verdict reached in the wrong order still tells an unauthenticated
visitor which application names exist.
"""

from __future__ import annotations

import json
from urllib.parse import unquote

import jwt
import pytest

from bisheng.app_runtime.domain.constants import AppState

pytestmark = pytest.mark.usefixtures("app_db")

OBO_SECRET = "f054-obo-secret-not-the-session-one"


@pytest.fixture(autouse=True)
def private_entry_signing_key(monkeypatch):
    import secrets

    from bisheng.common.services.config_service import settings

    monkeypatch.setattr(settings, "jwt_secret", secrets.token_urlsafe(32))


@pytest.fixture()
def runtime_enabled(monkeypatch):
    # The service's own ``settings`` reference: an earlier test module may have replaced
    # ``config_service.settings`` for good (test/permission/test_middleware_token_version.py).
    from bisheng.app_runtime.domain.services.entry_authz_service import settings

    monkeypatch.setattr(settings.app_runtime, "enabled", True, raising=False)
    monkeypatch.setattr(settings.app_runtime, "runtime_protocol_version", 1)
    monkeypatch.setattr(settings.app_runtime, "obo_secret", OBO_SECRET, raising=False)
    monkeypatch.setattr(settings.app_runtime, "obo_ttl_seconds", 900, raising=False)
    return settings


@pytest.fixture()
def visible(monkeypatch):
    """``visible.allow = False`` flips the visible-scope answer.

    The F048 runtime itself is covered by ``test_app_permission_registration``;
    what this module owns is what the entry path *does* with each answer.
    """
    from bisheng.app_runtime.domain.services import entry_authz_service

    state = {"allow": True, "calls": []}

    async def _check(actor, *, resource_type, resource_id, action):
        state["calls"].append((resource_type, resource_id, action))
        return state["allow"]

    monkeypatch.setattr(entry_authz_service, "check_business_action", _check)
    return state


@pytest.fixture()
def no_tenant_blacklist(monkeypatch):
    """Legacy JWT cases only: enable pre-cutover validation and replace the Redis blacklist."""
    from bisheng.app_runtime.domain.services import entry_authz_service

    # These cases exercise legacy session checks using _token(), not a platform session.
    monkeypatch.setattr(entry_authz_service.settings.platform_auth, "reject_legacy_web_tokens", False)
    disabled: set[int] = set()

    async def _disabled(tenant_id: int) -> bool:
        return int(tenant_id) in disabled

    monkeypatch.setattr(entry_authz_service, "_tenant_disabled", _disabled)
    return disabled


@pytest.fixture()
def single_login(monkeypatch):
    """``allow_multi_login`` off, with a controllable current-session record.

    Patches the two collaborators ``_validate_current_session_token`` reads, not
    the helper itself, so the real single-login rule is what runs.
    """
    from types import SimpleNamespace

    from bisheng.common.services.config_service import settings
    from bisheng.core.cache import redis_manager

    state = {"current": None}

    async def _login_method(self):
        return SimpleNamespace(allow_multi_login=False)

    class _Redis:
        async def aget(self, key):
            return state["current"]

    async def _client():
        return _Redis()

    monkeypatch.setattr(type(settings), "aget_system_login_method", _login_method)
    monkeypatch.setattr(redis_manager, "get_redis_client", _client)
    return state


def _token(user_id: int, user_name: str = "u", tenant_id: int = 1, token_version: int = 0) -> str:
    from bisheng.user.domain.services.auth import AuthJwt

    return AuthJwt().create_access_token(
        {"user_id": user_id, "user_name": user_name, "tenant_id": tenant_id, "token_version": token_version}
    )


async def _verdict(slug, token, **kwargs):
    from bisheng.app_runtime.domain.services.entry_authz_service import authorize_entry

    return await authorize_entry(slug=slug, access_token=token, request_id="req-1", **kwargs)


@pytest.fixture()
def platform_session_runtime(tmp_path, monkeypatch, normal_user):
    """Real session lifecycle, with only identity storage isolated from middleware."""
    from contextlib import contextmanager
    from datetime import datetime

    from sqlmodel import Session, SQLModel, create_engine

    from bisheng.user import platform_auth_runtime
    from bisheng.user.domain.models.platform_session import PlatformRefreshToken, PlatformSession, PlatformWebTicket
    from bisheng.user.domain.repositories.platform_session import PlatformSessionRepository
    from bisheng.user.domain.services.platform_session import PlatformSessionService

    engine = create_engine(f"sqlite:///{tmp_path}/platform.db")
    SQLModel.metadata.create_all(
        engine, tables=[m.__table__ for m in (PlatformSession, PlatformRefreshToken, PlatformWebTicket)]
    )
    identity = {
        "id": normal_user.user_id,
        "user_name": normal_user.user_name,
        "tenant_id": 1,
        "tenant_name": "root",
        "token_version": 0,
    }

    class Repository(PlatformSessionRepository):
        def identity(self, user_id, tenant_id, **kwargs):
            return dict(identity) if user_id == identity["id"] and tenant_id == 1 else None

    @contextmanager
    def scope():
        with Session(engine) as db, db.begin():
            yield Repository(db)

    clock = [datetime(2026, 11, 30)]
    service = PlatformSessionService(scope, secret="unit-platform-entry-signing", now=lambda: clock[0])
    monkeypatch.setattr(platform_auth_runtime, "platform_auth_service", lambda: service)
    yield service, clock, identity
    engine.dispose()


async def test_platform_session_enters_with_stale_legacy_single_login_record(
    app_factory, normal_user, runtime_enabled, visible, single_login, platform_session_runtime, monkeypatch
):
    from bisheng.app_runtime.domain.services import entry_authz_service as entry

    # Entry analytics are asynchronous and outside the credential regression.
    monkeypatch.setattr(entry, "schedule_access_record", lambda **kwargs: None)
    service, _, _ = platform_session_runtime
    issued = await service.issue(normal_user.user_id, 1, "bisheng-web")
    single_login["current"] = "obsolete-legacy-session"
    app, _ = await app_factory(slug="platform-session-app", state=AppState.ONLINE.value)

    verdict = await _verdict(app.slug, issued["access_token"])
    assert verdict["decision"] == "allow"
    assert verdict["headers"]["X-BiSheng-User-Id"] == str(normal_user.user_id)
    assert visible["calls"] == [("app", app.id, "visible")]

    visible["allow"] = False
    assert (await _verdict(app.slug, issued["access_token"]))["decision"] == "forbidden"
    assert visible["calls"] == [("app", app.id, "visible")] * 2


async def test_shared_entry_rejects_legacy_session_after_cutover(runtime_enabled, normal_user, visible, monkeypatch):
    """AC-08: a shared URL does not make a retired web session valid again."""
    monkeypatch.setattr(runtime_enabled.platform_auth, "reject_legacy_web_tokens", True)
    monkeypatch.setattr(runtime_enabled.platform_auth, "mobile_cutover_ready", True)
    assert await _verdict("shared-app", _token(normal_user.user_id)) == {"decision": "login", "reason": "no_session"}
    assert not visible["calls"]


@pytest.mark.parametrize("state,expected", [("stopped", "stopped"), ("deleted", "not_found")])
async def test_shared_entry_current_state(
    app_factory, normal_user, runtime_enabled, visible, platform_session_runtime, state, expected
):
    """AC-10: links always reflect the current state, not the state when copied."""
    service, _, _ = platform_session_runtime
    issued = await service.issue(normal_user.user_id, 1, "bisheng-web")
    app, _ = await app_factory(slug="shared-app", state=state)
    verdict = await _verdict(app.slug, issued["access_token"])
    assert verdict["decision"] == expected
    assert "headers" not in verdict


@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize(
    "failure",
    [
        "session_revoked",
        "session_expired",
        "token_version_changed",
        "web_bootstrap_required",
        "auth_service_unavailable",
    ],
)
async def test_platform_session_refusal_uses_authoritative_state_before_app_lookup(
    monkeypatch, normal_user, runtime_enabled, platform_session_runtime, preview, failure
):
    from datetime import timedelta

    from bisheng.app_runtime.domain.services import entry_authz_service as entry
    from bisheng.common.errcode.platform_auth import PlatformAuthError

    service, clock, identity = platform_session_runtime
    issued = await service.issue(normal_user.user_id, 1, "bisheng-web", pending=failure == "web_bootstrap_required")
    if failure == "session_revoked":
        await service.logout(issued["access_token"])
    elif failure == "session_expired":
        # Keep Access valid while the underlying idle session expires.
        def expire(repo):
            row = repo.get(issued["session_id"])
            row.expires_at = clock[0] - timedelta(seconds=1)
            repo.add(row)

        await service.run(expire)
    elif failure == "token_version_changed":
        identity["token_version"] += 1
    elif failure == "web_bootstrap_required":
        # A gateway entry proof must be bound before opening business apps.
        assert issued["delivery_state"] == "PENDING_WEB_BIND"
    else:

        async def unavailable(token):
            raise PlatformAuthError("auth_service_unavailable")

        monkeypatch.setattr(service, "inspect", unavailable)

    async def unexpected_lookup(*args):
        pytest.fail("An invalid session must not resolve application or preview data")

    monkeypatch.setattr(entry, "_load_app_by_slug", unexpected_lookup)
    monkeypatch.setattr(entry, "_resolve_preview_session", unexpected_lookup)
    if preview:
        verdict = await entry.authorize_preview_entry(session="preview", access_token=issued["access_token"])
    else:
        verdict = await _verdict("protected-app", issued["access_token"])
    assert verdict == {
        "decision": "unavailable" if failure == "auth_service_unavailable" else "login",
        "reason": "session_revoked" if failure == "token_version_changed" else failure,
    }


async def test_valid_platform_session_reaches_preview_lookup(
    monkeypatch, normal_user, runtime_enabled, single_login, platform_session_runtime
):
    from bisheng.app_runtime.domain.services import entry_authz_service as entry

    service, _, _ = platform_session_runtime
    issued = await service.issue(normal_user.user_id, 1, "bisheng-web")
    single_login["current"] = "obsolete-legacy-session"
    seen = []

    async def missing_preview(session):
        seen.append(session)
        return None

    monkeypatch.setattr(entry, "_resolve_preview_session", missing_preview)
    verdict = await entry.authorize_preview_entry(session="preview", access_token=issued["access_token"])
    assert verdict == {"decision": "not_found"}
    assert seen == ["preview"]


class TestStepOrder:
    async def test_layer_not_deployed_short_circuits(self, app_db, app_factory, monkeypatch):
        """AC-30 — answered before the session check, so a visitor to an
        environment without the factory is never bounced through a login."""
        from bisheng.common.services.config_service import settings

        monkeypatch.setattr(settings.app_runtime, "enabled", False, raising=False)
        _app, _ = await app_factory(slug="any-app", state=AppState.ONLINE.value)

        verdict = await _verdict("any-app", None)
        assert verdict["decision"] == "not_enabled"
        assert "app_id" not in verdict, "an undeployed layer must not confirm that the app exists"

    async def test_no_token_returns_login_handoff(self, app_db, app_factory, runtime_enabled):
        """AC-27 — no session is a hand-off to login, not a 401 page."""
        _app, _ = await app_factory(slug="needs-login", state=AppState.ONLINE.value)
        verdict = await _verdict("needs-login", None)
        assert verdict["decision"] == "login"

    async def test_retired_desktop_view_session_is_not_a_session(self, app_db, app_factory, runtime_enabled):
        """v3.1.0-alpha1 F001 — the ``bs-view-`` session Desktop 1.3.0 obtained by ticket
        is no longer an identity; only the platform web session opens an app."""
        _app, _ = await app_factory(slug="desktop-view", state=AppState.ONLINE.value)
        verdict = await _verdict("desktop-view", "bs-view-" + "s" * 43)
        assert verdict == {"decision": "login", "reason": "no_session"}

    async def test_token_version_mismatch_denied(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist
    ):
        """K7 — a local JWT decode would accept this token forever. The platform
        invalidated it, and the entry path must consult the same counter."""
        _app, _ = await app_factory(slug="tv-app", state=AppState.ONLINE.value)
        stale = _token(app_owner.user_id, token_version=9)

        assert (await _verdict("tv-app", stale))["decision"] == "login"

    async def test_disabled_account_denied(self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist):
        """A disabled account keeps a syntactically valid JWT until it expires."""
        from bisheng.user.domain.models.user import User

        _app, _ = await app_factory(slug="disabled-user-app", state=AppState.ONLINE.value)
        async with app_db() as session:
            row = await session.get(User, app_owner.user_id)
            row.delete = 1
            session.add(row)
            await session.commit()

        assert (await _verdict("disabled-user-app", _token(app_owner.user_id)))["decision"] == "login"

    async def test_disabled_tenant_denied(self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist):
        """Tenant disable is a Redis blacklist the middleware reads; the entry
        path reads the same one rather than trusting the token's tenant claim."""
        _app, _ = await app_factory(slug="disabled-tenant-app", state=AppState.ONLINE.value)
        no_tenant_blacklist.add(1)

        assert (await _verdict("disabled-tenant-app", _token(app_owner.user_id)))["decision"] == "login"

    async def test_superseded_session_denied_when_multi_login_off(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, single_login
    ):
        """With ``allow_multi_login`` off the platform signs the older session out
        (``CustomMiddleware._validate_current_session_token``). The entry path
        consults the same current-session record, so that session cannot keep
        opening hosted apps after ``/api/v1`` already refuses it."""
        _app, _ = await app_factory(slug="kicked-app", state=AppState.ONLINE.value)
        older = _token(app_owner.user_id)
        single_login["current"] = "a-newer-login-elsewhere"

        verdict = await _verdict("kicked-app", older)
        assert verdict == {"decision": "login", "reason": "session_superseded"}

    async def test_current_session_passes_when_multi_login_off(
        self, app_db, app_factory, app_owner, runtime_enabled, visible, no_tenant_blacklist, single_login
    ):
        _app, _ = await app_factory(slug="current-session-app", state=AppState.ONLINE.value)
        token = _token(app_owner.user_id)
        single_login["current"] = token

        assert (await _verdict("current-session-app", token))["decision"] == "allow"

    @pytest.mark.parametrize("state", (AppState.DRAFT.value, AppState.PENDING_CAPACITY.value, AppState.DELETED.value))
    async def test_draft_pending_deleted_and_nonexistent_return_same_page(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible, state
    ):
        """AC-29 — four different truths, one answer. Any difference between them
        turns the entry path into an application-name oracle."""
        _app, _ = await app_factory(slug=f"hidden-{state}", state=state)
        token = _token(app_owner.user_id)

        hidden = await _verdict(f"hidden-{state}", token)
        missing = await _verdict("no-such-app-at-all", token)

        assert hidden == missing == {"decision": "not_found"}
        assert visible["calls"] == [], "a not-yet-online app is never even resolved for permissions"


class TestVisibleScope:
    async def test_not_visible_returns_forbidden_with_app_name_and_owner(
        self, app_db, app_factory, app_owner, normal_user, runtime_enabled, no_tenant_blacklist, visible
    ):
        """AC-28 — the visitor already has the link; the useful answer is who to ask."""
        _app, _ = await app_factory(slug="private-app", state=AppState.ONLINE.value, name="Private App")
        visible["allow"] = False

        verdict = await _verdict("private-app", _token(normal_user.user_id))

        assert verdict["decision"] == "forbidden"
        assert verdict["app_name"] == "Private App"
        assert verdict["owner_name"] == app_owner.user_name
        assert "headers" not in verdict and verdict.get("obo_token") is None

    async def test_a_refusal_names_the_visitor_for_the_proxy_log(
        self, app_db, app_factory, normal_user, runtime_enabled, no_tenant_blacklist, visible
    ):
        """``user_id`` on a refusal is for ``app_proxy.request`` (design §7).

        It is **not** identity material: nothing is injected into an app that was
        never reached. It exists because a refusal carrying no visitor makes
        「某某打不开这个应用」 unanswerable from the logs, which is the single
        most common thing an operator is asked.
        """
        _app, _ = await app_factory(slug="who-was-it", state=AppState.ONLINE.value)
        visible["allow"] = False

        verdict = await _verdict("who-was-it", _token(normal_user.user_id))

        assert verdict["user_id"] == normal_user.user_id
        assert "headers" not in verdict, "a refusal must still inject nothing"

    async def test_visible_scope_uses_the_visible_action(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible
    ):
        """D9 — ``use`` is the action the permission dialog's viewer tier grants,
        so "who can open it" matches what the owner sees when sharing."""
        app, _ = await app_factory(slug="action-app", state=AppState.ONLINE.value)
        await _verdict("action-app", _token(app_owner.user_id))
        assert visible["calls"] == [("app", app.id, "visible")]

    async def test_stopped_returns_stopped_page_only_for_visible_users(
        self, app_db, app_factory, app_owner, normal_user, runtime_enabled, no_tenant_blacklist, visible
    ):
        """AC-29 — inside the scope you learn it is stopped; outside it, you do not
        learn it exists at all."""
        _app, _ = await app_factory(slug="paused-app", state=AppState.STOPPED.value, name="Paused App")

        inside = await _verdict("paused-app", _token(app_owner.user_id))
        assert inside["decision"] == "stopped" and inside["app_name"] == "Paused App"

        visible["allow"] = False
        outside = await _verdict("paused-app", _token(normal_user.user_id))
        assert outside["decision"] == "forbidden"

    async def test_fga_unavailable_fail_closed_16146(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, fga_down
    ):
        """AC-12 / INV-30 — "could not decide" is a refusal. There is no branch
        in this service that turns it into a pass."""
        _app, _ = await app_factory(slug="fga-down-app", state=AppState.ONLINE.value)

        verdict = await _verdict("fga-down-app", _token(app_owner.user_id))

        assert verdict["decision"] == "unavailable"
        assert verdict["code"] == 16146
        assert "headers" not in verdict


class TestInjectionMaterial:
    async def test_headers_material_complete(
        self, app_db, app_factory, chinese_name_user, runtime_enabled, no_tenant_blacklist, visible
    ):
        """AC-31 — the ten headers app-proxy injects, all derivable from one answer."""
        app, _ = await app_factory(slug="material-app", state=AppState.ONLINE.value)

        verdict = await _verdict("material-app", _token(chinese_name_user.user_id, chinese_name_user.user_name))

        material = verdict["headers"]
        assert set(material) == {
            "X-BiSheng-User-Id",
            "X-BiSheng-User-Name",
            "X-BiSheng-Tenant-Id",
            "X-BiSheng-Dept-Id",
            "X-BiSheng-Dept-Name",
            "X-BiSheng-Dept-Path",
            "X-BiSheng-Subject-Kind",
            "X-BiSheng-App-Id",
            "X-BiSheng-Access-Token",
            "X-BiSheng-Request-Id",
        }
        assert material["X-BiSheng-Subject-Kind"] == "human", "AC-31 requires the subject type"
        # The *business* key, not the autoincrement id: an app authorising on a
        # surrogate primary key would break the moment the row is re-seeded.
        assert material["X-BiSheng-Dept-Id"] == chinese_name_user.department_business_key
        assert material["X-BiSheng-App-Id"] == app.id

    async def test_chinese_name_percent_encoded_roundtrip(
        self, app_db, app_factory, chinese_name_user, runtime_enabled, no_tenant_blacklist, visible
    ):
        """Pit 9 — HTTP headers are latin-1, and English test accounts hide this."""
        _app, _ = await app_factory(slug="cjk-app", state=AppState.ONLINE.value)

        material = (await _verdict("cjk-app", _token(chinese_name_user.user_id)))["headers"]

        for header, expected in (
            ("X-BiSheng-User-Name", chinese_name_user.user_name),
            ("X-BiSheng-Dept-Name", chinese_name_user.department_name),
        ):
            assert material[header].isascii(), f"{header} would be rejected or mangled by h11"
            assert unquote(material[header]) == expected
        assert material["X-BiSheng-Dept-Path"].isascii()

    async def test_obo_token_signed_with_dedicated_secret(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible
    ):
        """AC-34 — a separate key, or the token doubles as a session cookie."""
        from bisheng.app_runtime.domain.services.entry_authz_service import OBO_AUDIENCE
        from bisheng.common.services.config_service import settings

        app, _ = await app_factory(slug="obo-app", state=AppState.ONLINE.value)
        verdict = await _verdict("obo-app", _token(app_owner.user_id))
        token = verdict["obo_token"]

        claims = jwt.decode(token, OBO_SECRET, algorithms=["HS256"], audience=OBO_AUDIENCE)
        assert json.loads(claims["sub"]) == {
            "app_id": app.id,
            "user_id": app_owner.user_id,
            "tenant_id": 1,
            "subject_kind": "human",
        }
        assert claims["exp"] - claims["iat"] == 900

        with pytest.raises(jwt.InvalidSignatureError):
            jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], audience=OBO_AUDIENCE)

    async def test_allow_verdict_states_the_websocket_lifetime_inputs(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible, monkeypatch
    ):
        """T081 / D6 ① — app-proxy fixes a socket's lifetime at the handshake as
        ``min(OBO remaining, ws_max_lifetime_seconds)``. Both inputs are stated
        by the backend, so the cap is this process's config rather than a second
        copy in the proxy's environment, and the expiry needs no token decoding."""
        from bisheng.app_runtime.domain.services.entry_authz_service import OBO_AUDIENCE

        monkeypatch.setattr(runtime_enabled.app_runtime, "ws_max_lifetime_seconds", 7200, raising=False)
        await app_factory(slug="ws-lifetime-app", state=AppState.ONLINE.value)
        verdict = await _verdict("ws-lifetime-app", _token(app_owner.user_id))

        claims = jwt.decode(verdict["obo_token"], OBO_SECRET, algorithms=["HS256"], audience=OBO_AUDIENCE)
        assert verdict["obo_expires_at"] == claims["exp"]
        assert verdict["ws_max_lifetime_seconds"] == 7200

    @pytest.mark.parametrize("bad_secret", ["", "  ", "session"])
    async def test_no_obo_token_when_secret_equals_session_secret(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible, monkeypatch, bad_secret
    ):
        """AC-70, AC-73: a shared secret is a misconfiguration, and signing anyway would hand
        every hosted app a valid platform session."""
        from bisheng.common.services.config_service import settings

        monkeypatch.setattr(
            settings.app_runtime,
            "obo_secret",
            settings.jwt_secret if bad_secret == "session" else bad_secret,
            raising=False,
        )
        from bisheng.app_runtime.domain.services import entry_authz_service

        recorded = []
        monkeypatch.setattr(entry_authz_service, "schedule_access_record", lambda **kw: recorded.append(kw))
        _app, _ = await app_factory(slug="shared-secret-app", state=AppState.ONLINE.value)

        verdict = await _verdict("shared-secret-app", _token(app_owner.user_id))
        assert verdict == {"decision": "unavailable", "reason": "identity_config_incomplete"}
        assert recorded == []

    async def test_the_verifier_reads_back_exactly_what_the_issuer_wrote(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible
    ):
        """F055 T057 gave OBO its first reader; this is the round trip.

        Until now nothing verified these tokens, so "issue" and "read back" could
        not disagree. They can now, and the capability bus attributes every call
        to whatever this returns.
        """
        from bisheng.app_runtime.domain.services.entry_authz_service import verify_obo_token

        app, _ = await app_factory(slug="verify-app", state=AppState.ONLINE.value)
        verdict = await _verdict("verify-app", _token(app_owner.user_id))

        assert verify_obo_token(verdict["obo_token"], app_id=app.id, tenant_id=1) == app_owner.user_id

    async def test_a_token_for_another_application_or_tenant_names_nobody(
        self, app_db, app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible
    ):
        """An OBO token is minted per application; without this check app B could
        act as app A's visitor by replaying their token."""
        from bisheng.app_runtime.domain.services.entry_authz_service import verify_obo_token

        app, _ = await app_factory(slug="scoped-app", state=AppState.ONLINE.value)
        token = (await _verdict("scoped-app", _token(app_owner.user_id)))["obo_token"]

        assert verify_obo_token(token, app_id="some-other-app", tenant_id=1) is None
        assert verify_obo_token(token, app_id=app.id, tenant_id=99) is None

    async def test_a_forged_or_absent_token_names_nobody(self, runtime_enabled):
        """Every refusal answers the same way — a distinguishable one would turn
        the token into a probe for which applications exist."""
        from bisheng.app_runtime.domain.services.entry_authz_service import verify_obo_token

        assert verify_obo_token("", app_id="app", tenant_id=1) is None
        assert verify_obo_token("not-a-jwt", app_id="app", tenant_id=1) is None
        forged = jwt.encode({"sub": "{}", "aud": "bisheng-app-obo"}, "another-secret", algorithm="HS256")
        assert verify_obo_token(forged, app_id="app", tenant_id=1) is None

    async def test_a_shared_secret_verifies_nothing(self, runtime_enabled, monkeypatch):
        """The issuer refuses to sign when the secrets are shared; the reader must
        refuse to trust too, or a platform session cookie would pass as an OBO."""
        from bisheng.app_runtime.domain.services.entry_authz_service import verify_obo_token
        from bisheng.common.services.config_service import settings

        token = jwt.encode(
            {"sub": json.dumps({"app_id": "app", "user_id": 1, "tenant_id": 1}), "aud": "bisheng-app-obo"},
            settings.jwt_secret,
            algorithm="HS256",
        )
        monkeypatch.setattr(settings.app_runtime, "obo_secret", settings.jwt_secret, raising=False)

        assert verify_obo_token(token, app_id="app", tenant_id=1) is None


def test_obo_startup_diagnosis_only_for_enabled_layer(monkeypatch):
    """覆盖 AC: AC-72. Startup diagnostics never interpolate key material."""
    from bisheng.app_runtime.domain.services import entry_authz_service as module
    from bisheng.common.services.config_service import settings

    calls = []
    monkeypatch.setattr(module, "_warn_once", lambda reason, message: calls.append((reason, message)))
    monkeypatch.setattr(settings.app_runtime, "obo_secret", "  ")
    monkeypatch.setattr(settings.app_runtime, "enabled", False)
    module.diagnose_obo_configuration()
    assert calls == []
    monkeypatch.setattr(settings.app_runtime, "enabled", True)
    module.diagnose_obo_configuration()
    assert calls[0][0] == "obo_secret_missing"
    assert settings.jwt_secret not in calls[0][1]


def test_whitespace_obo_key_never_authenticates_a_forged_visitor(monkeypatch):
    """覆盖 AC: AC-70, AC-73. Entry and capability consumers share the same invalid-key boundary."""
    import time

    from bisheng.app_runtime.domain.services.entry_authz_service import OBO_AUDIENCE, verify_obo_token
    from bisheng.common.services.config_service import settings

    monkeypatch.setattr(settings.app_runtime, "obo_secret", "  ")
    forged = jwt.encode(
        {
            "sub": json.dumps({"app_id": "app-a", "user_id": 7, "tenant_id": 1}),
            "aud": OBO_AUDIENCE,
            "iss": settings.cookie_conf.jwt_iss,
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
        },
        "  ",
        algorithm="HS256",
    )
    assert verify_obo_token(forged, app_id="app-a", tenant_id=1) is None


async def test_one_request_uses_captured_obo_configuration(
    app_factory, app_owner, runtime_enabled, no_tenant_blacklist, visible, monkeypatch
):
    """覆盖 AC: AC-73. A refresh during identity assembly cannot mix signing settings."""
    from bisheng.app_runtime.domain.services import entry_authz_service as module
    from bisheng.common.services.config_service import settings

    original = module._identity_material

    async def refresh(**kwargs):
        result = await original(**kwargs)
        monkeypatch.setattr(settings.app_runtime, "obo_secret", "")
        return result

    monkeypatch.setattr(module, "_identity_material", refresh)
    app, _ = await app_factory(slug="snapshot-key-app", state=AppState.ONLINE.value)
    first = await _verdict(app.slug, _token(app_owner.user_id))
    assert first["decision"] == "allow"
    assert jwt.decode(first["obo_token"], OBO_SECRET, algorithms=["HS256"], audience=module.OBO_AUDIENCE)["sub"]
    second = await _verdict(app.slug, _token(app_owner.user_id))
    assert second == {"decision": "unavailable", "reason": "identity_config_incomplete"}
