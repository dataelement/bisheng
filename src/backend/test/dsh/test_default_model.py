"""Default model for new conversations (features/v3.2.0-alpha1/002-default-model).

覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12.
"""

from unittest.mock import AsyncMock

import httpx
import jwt
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlmodel import Session, create_engine, select

from bisheng.common.errcode.dsh import DshDefaultModelUnavailableError
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id, set_current_tenant_id
from bisheng.dsh.api.endpoints import default_model as endpoints
from bisheng.dsh.domain.models.user_default_model import DshUserDefaultModel
from bisheng.dsh.domain.repositories.user_default_model import DshUserDefaultModelRepository
from bisheng.dsh.domain.schemas.default_model import DefaultModelUpdate
from bisheng.dsh.domain.services import default_model as service
from bisheng.dsh.domain.services.default_model import resolve_default_model
from bisheng.utils.http_middleware import owns_dsh_credential

# ---- resolution rules --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "model_id", "tenant_id", "visible", "effective", "unavailable", "tenant_visible"),
    [
        # Employee pinned a visible model: it wins over the tenant default.
        ("model", 5, 7, {5, 7}, ("personal", 5), False, True),
        # "Last" opts out of the tenant default even when it is visible.
        ("last", None, 7, {7}, ("last", None), False, True),
        # No setting: a visible tenant default applies.
        (None, None, 7, {7}, ("tenant", 7), False, True),
        # No setting and the tenant default is hidden from this employee.
        (None, None, 7, {5}, ("last", None), False, False),
        # No setting and no tenant default.
        (None, None, None, {5}, ("last", None), False, False),
        # Pinned model withdrawn: tenant default takes over, the setting is kept and flagged.
        ("model", 5, 7, {7}, ("tenant", 7), True, True),
        # Pinned model withdrawn and tenant default hidden: last pick.
        ("model", 5, 7, set(), ("last", None), True, False),
    ],
)
def test_resolution_rules(mode, model_id, tenant_id, visible, effective, unavailable, tenant_visible):
    state = resolve_default_model(mode, model_id, tenant_id, visible)
    assert (state.effective.source, state.effective.model_id) == effective
    assert state.personal.mode == mode and state.personal.unavailable is unavailable
    assert state.personal.model_id == (model_id if mode == "model" else None)
    assert state.tenant.model_id == tenant_id and state.tenant.visible is tenant_visible


def test_restored_visibility_brings_the_pinned_model_back():
    assert resolve_default_model("model", 5, 7, {7}).effective.source == "tenant"
    assert resolve_default_model("model", 5, 7, {5, 7}).effective.model_dump() == {"source": "personal", "model_id": 5}


@pytest.mark.parametrize(
    "body",
    [{"mode": "model"}, {"mode": "last", "model_id": 3}, {"mode": None, "model_id": 3}, {"mode": "x"}, {}],
)
def test_update_validation(body):
    with pytest.raises(ValidationError):
        DefaultModelUpdate.model_validate(body)


# ---- saving ------------------------------------------------------------------------------------


@pytest.fixture
def saving(monkeypatch):
    saved = []
    monkeypatch.setattr(service, "read_tenant_default_model_id", AsyncMock(return_value=7))
    monkeypatch.setattr(service, "_visible_models", AsyncMock(return_value={5: "Five", 7: "Seven"}))
    monkeypatch.setattr(
        service,
        "_display_names",
        AsyncMock(side_effect=lambda ids, visible: {i: visible[i] for i in ids if i in visible}),
    )
    monkeypatch.setattr(service, "_save_personal", lambda *args: saved.append(args[:3]) or 4)
    return saved


async def test_saving_a_visible_model_pins_it(saving):
    state = await service.save_default_model(20, DefaultModelUpdate(mode="model", model_id=5))
    assert saving == [(20, "model", 5)]
    assert state.effective.model_dump() == {"source": "personal", "model_id": 5}
    assert state.personal.version == 4  # the stored version comes back for the next save


async def test_saving_the_tenant_default_follows_the_tenant(saving):
    state = await service.save_default_model(20, DefaultModelUpdate(mode="model", model_id=7))
    assert saving == [(20, None, None)]
    assert state.personal.mode is None and state.effective.source == "tenant"


async def test_saving_a_hidden_model_is_refused_without_writing(saving):
    with pytest.raises(DshDefaultModelUnavailableError) as error:
        await service.save_default_model(20, DefaultModelUpdate(mode="model", model_id=9))
    assert error.value.Code == 26177 and saving == []


@pytest.mark.parametrize(("mode", "source"), [("last", "last"), (None, "tenant")])
async def test_saving_last_or_follow(saving, mode, source):
    state = await service.save_default_model(20, DefaultModelUpdate(mode=mode))
    assert saving == [(20, mode, None)] and state.effective.source == source


# ---- storage and tenant isolation --------------------------------------------------------------


@pytest.fixture
def store(tmp_path, monkeypatch):
    from bisheng.core.database import tenant_filter

    engine = create_engine(f"sqlite:///{tmp_path / 'default-model.db'}")
    DshUserDefaultModel.__table__.create(engine)
    tenant_filter.register_tenant_filter_events()
    monkeypatch.setattr(
        tenant_filter, "_tenant_aware_tables", tenant_filter._tenant_aware_tables | {"dsh_user_default_model"}
    )
    token = set_current_tenant_id(2)
    yield engine
    current_tenant_id.reset(token)
    engine.dispose()


def _save(engine, user_id, mode, model_id=None):
    with Session(engine) as session, session.begin():
        DshUserDefaultModelRepository(session).save(user_id, mode, model_id)


def _read(engine, user_id):
    with Session(engine) as session:
        row = DshUserDefaultModelRepository(session).get(user_id)
        return (row.mode, row.model_id) if row else None


def test_save_updates_in_place_and_follow_keeps_the_row(store):
    _save(store, 20, "model", 5)
    _save(store, 20, "last")
    assert _read(store, 20) == ("last", None)
    with Session(store) as session:
        assert len(session.exec(select(DshUserDefaultModel)).all()) == 1
    # Following the tenant keeps the row (mode NULL) so its version keeps growing.
    _save(store, 20, None)
    assert _read(store, 20) == (None, None)
    with Session(store) as session:
        assert session.exec(select(DshUserDefaultModel.version)).one() == 3


def test_a_save_against_an_older_version_is_refused(store):
    from bisheng.common.errcode.dsh import DshOperationConflictError

    def save(mode, model_id, expected):
        with Session(store) as session, session.begin():
            return DshUserDefaultModelRepository(session).save(20, mode, model_id, expected)

    assert save("model", 5, 0) == 1
    # A request that read version 0, stalled, and arrives after a newer save went through:
    assert save("model", 6, 1) == 2
    with pytest.raises(DshOperationConflictError):
        save("model", 5, 1)
    assert _read(store, 20) == ("model", 6)
    # Callers that send no version (older Desktop) keep last-write-wins.
    assert save("last", None, None) == 3


@pytest.mark.parametrize("code", [1213, -6403])
def test_first_save_deadlock_rechecks_the_version_in_a_fresh_transaction(store, monkeypatch, code):
    from sqlalchemy.exc import OperationalError

    from bisheng.common.errcode.dsh import DshOperationConflictError
    from bisheng.core import database

    sessions = []
    original = DshUserDefaultModelRepository.save

    def race(repo, *args):
        sessions.append(repo.session)
        if len(sessions) == 1:
            # Another first save won the insert while this transaction was rolled back.
            with Session(store) as winner, winner.begin():
                original(DshUserDefaultModelRepository(winner), 20, "model", 5, 0)
            raise OperationalError("insert", {}, Exception(code, "deadlock"))
        return original(repo, *args)

    monkeypatch.setattr(database, "get_sync_db_session", lambda: Session(store))
    monkeypatch.setattr(DshUserDefaultModelRepository, "save", race)
    with pytest.raises(DshOperationConflictError):
        service._save_personal(20, "model", 6, 0)
    assert len(sessions) == 2 and sessions[0] is not sessions[1]
    assert _read(store, 20) == ("model", 5)


def test_setting_is_scoped_to_the_tenant(store):
    _save(store, 20, "model", 5)
    token = set_current_tenant_id(3)
    try:
        # Same employee in another tenant: the old setting does not follow them.
        assert _read(store, 20) is None
        _save(store, 20, "last")
        assert _read(store, 20) == ("last", None)
    finally:
        current_tenant_id.reset(token)
    assert _read(store, 20) == ("model", 5)
    with Session(store) as session, bypass_tenant_filter():
        rows = session.exec(select(DshUserDefaultModel.tenant_id)).all()
    assert sorted(rows) == [2, 3]


def test_default_model_table_is_tenant_aware():
    from bisheng.core.database import tenant_filter

    tenant_filter._force_import_all_models()
    assert "dsh_user_default_model" in tenant_filter._discover_tenant_aware_tables()


# ---- HTTP: browser session and Desktop token ----------------------------------------------------


def test_desktop_token_detection():
    from bisheng.user.application.dsh_session import is_desktop_bearer

    def token(claims, typ=None):
        return "Bearer " + jwt.encode(claims, "k" * 32, algorithm="HS256", headers={"typ": typ} if typ else None)

    platform = "bisheng-platform-access+jwt"
    assert is_desktop_bearer(token({"sub": "1"}, "bisheng-dsh-access+jwt"))
    # New Desktop sign-in issues platform sessions for the bisheng-desktop client.
    assert is_desktop_bearer(token({"sub": "1", "client_id": "bisheng-desktop"}, platform))
    assert not is_desktop_bearer(token({"sub": "1", "client_id": "bisheng-web"}, platform))
    assert not is_desktop_bearer(token({"sub": "1"}))
    assert not is_desktop_bearer("Bearer not-a-jwt")
    assert not is_desktop_bearer("")


def test_middleware_lets_the_endpoint_own_both_credentials():
    assert owns_dsh_credential("GET", "/api/v1/dsh/me/default-model")
    assert owns_dsh_credential("PUT", "/api/v1/dsh/me/default-model")
    assert not owns_dsh_credential("DELETE", "/api/v1/dsh/me/default-model")


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(endpoints.router, prefix="/api/v1")
    app.dependency_overrides[endpoints.employee] = lambda: endpoints.Employee(3, 20)
    state = resolve_default_model(None, None, 7, {7})
    monkeypatch.setattr(endpoints, "read_default_model", AsyncMock(return_value=state))
    monkeypatch.setattr(endpoints, "save_default_model", AsyncMock(return_value=state))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_http_contract(client):
    async with client:
        read = (await client.get("/api/v1/dsh/me/default-model")).json()
        assert read["status_code"] == 200
        assert read["data"] == {
            "personal": {"mode": None, "model_id": None, "display_name": None, "unavailable": False, "version": 0},
            "tenant": {"model_id": 7, "display_name": None, "visible": True},
            "effective": {"source": "tenant", "model_id": 7},
        }
        saved = await client.put("/api/v1/dsh/me/default-model", json={"mode": "model", "model_id": 7})
        assert saved.json()["data"]["effective"]["source"] == "tenant"
    endpoints.save_default_model.assert_awaited_once_with(
        20, DefaultModelUpdate(mode="model", model_id=7), desktop_ids=None
    )


async def test_the_verified_tenant_scopes_the_service(monkeypatch):
    from bisheng.core.context.tenant import get_current_tenant_id

    seen = []

    async def read(user_id, *, desktop_ids):
        assert desktop_ids is None
        seen.append((user_id, get_current_tenant_id()))
        return resolve_default_model(None, None, None, set())

    monkeypatch.setattr(endpoints, "read_default_model", read)
    app = FastAPI()
    app.include_router(endpoints.router, prefix="/api/v1")
    app.dependency_overrides[endpoints.employee] = lambda: endpoints.Employee(4, 21)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/v1/dsh/me/default-model")).json()["data"]["effective"]["source"] == "last"
    assert seen == [(21, 4)]


async def test_config_declares_the_default_model_capability(monkeypatch):
    from types import SimpleNamespace

    from bisheng.dsh.api.endpoints import identity
    from bisheng.dsh.config import DshSettings

    monkeypatch.setattr(identity.DshSettingsService, "read", AsyncMock(return_value=SimpleNamespace(enabled=True)))
    result = await identity.config(DshSettings())
    assert result["default_model"] == {"version": 1}
    assert result["audit_message_feedback"] == {"version": 1}


# ---- display names (contract supplement 12-15) --------------------------------------------------


def test_names_ride_on_personal_and_tenant():
    state = resolve_default_model("model", 5, 7, {7}, {5: "Hidden pick", 7: "Company"})
    assert state.personal.display_name == "Hidden pick" and state.personal.unavailable
    assert state.tenant.display_name == "Company"
    # A "last" setting carries no model, hence no name; a deleted model has none either.
    assert resolve_default_model("last", None, 9, set(), {}).personal.display_name is None
    assert resolve_default_model(None, None, 9, set(), {}).tenant.display_name is None


async def test_hidden_models_are_named_through_the_governed_snapshot(monkeypatch):
    from types import SimpleNamespace

    from bisheng.common.errcode.dsh import DshModelNotAllowedError
    from bisheng.dsh.domain.services import model_display
    from bisheng.llm.domain.services.llm import LLMService

    models = {5: SimpleNamespace(model_name=" vendor-5 ", name="n5"), 6: SimpleNamespace(model_name=" ", name="n6")}

    async def snapshot(model_id):
        if model_id not in models:
            raise DshModelNotAllowedError()  # deleted, or Root sharing withdrawn
        return models[model_id], None

    lookup = AsyncMock(side_effect=snapshot)
    monkeypatch.setattr(LLMService, "get_dsh_model_metadata_snapshot", lookup)
    monkeypatch.setattr(model_display, "read_display_names", AsyncMock(return_value={"6": "Six"}))
    names = await service._display_names({5, 6, 7, 8, None}, {7: "Seven"})
    assert names == {5: "vendor-5", 6: "Six", 7: "Seven"}
    assert sorted(call.args[0] for call in lookup.await_args_list) == [5, 6, 8]


async def test_a_failed_name_lookup_degrades_to_no_name(monkeypatch):
    from bisheng.dsh.domain.services import model_display
    from bisheng.llm.domain.services.llm import LLMService

    monkeypatch.setattr(LLMService, "get_dsh_model_metadata_snapshot", AsyncMock(side_effect=RuntimeError("db")))
    monkeypatch.setattr(model_display, "read_display_names", AsyncMock(side_effect=RuntimeError("config")))
    assert await service._display_names({5}, {}) == {}


async def test_visible_models_need_no_lookup(monkeypatch):
    from bisheng.llm.domain.services.llm import LLMService

    lookup = AsyncMock()
    monkeypatch.setattr(LLMService, "get_dsh_model_metadata_snapshot", lookup)
    assert await service._display_names({7, None}, {7: "Seven"}) == {7: "Seven"}
    lookup.assert_not_awaited()


async def test_names_are_read_before_the_save_commits(monkeypatch):
    order = []
    monkeypatch.setattr(service, "read_tenant_default_model_id", AsyncMock(return_value=9))
    monkeypatch.setattr(service, "_visible_models", AsyncMock(return_value={5: "Five"}))

    async def names(ids, visible):
        order.append("names")
        return {5: "Five"}

    monkeypatch.setattr(service, "_display_names", names)
    monkeypatch.setattr(service, "_save_personal", lambda *args: order.append("save") or 1)
    await service.save_default_model(20, DefaultModelUpdate(mode="model", model_id=5))
    assert order == ["names", "save"]


async def test_reading_reports_the_name_of_a_withdrawn_pick(monkeypatch):
    monkeypatch.setattr(service, "_read_personal", lambda user_id: ("model", 5, 2))
    monkeypatch.setattr(service, "read_tenant_default_model_id", AsyncMock(return_value=7))
    monkeypatch.setattr(service, "_visible_models", AsyncMock(return_value={7: "Seven"}))
    names = AsyncMock(return_value={5: "Five", 7: "Seven"})
    monkeypatch.setattr(service, "_display_names", names)
    state = await service.read_default_model(20)
    assert state.personal.model_dump() == {
        "mode": "model",
        "model_id": 5,
        "display_name": "Five",
        "unavailable": True,
        "version": 2,
    }
    assert state.effective.model_dump() == {"source": "tenant", "model_id": 7}
    names.assert_awaited_once_with({5, 7}, {7: "Seven"})


# ---- Codex review round 2 ----------------------------------------------------------------------


async def test_desktop_models_list_by_ascending_id_whatever_the_policy_order(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from bisheng.dsh.domain.schemas.chat import ChatCapabilities
    from bisheng.dsh.domain.services.model import DshModelService
    from test.dsh.test_model_service import principal

    async def load_model(model_id):
        return SimpleNamespace(
            id=model_id, name=f"m{model_id}", model_name=f"m{model_id}", create_time=None, config={}
        ), (SimpleNamespace(name="P", type="openai"))

    service = DshModelService(
        # Policy rows come back with configured visibility first (9), then the rest.
        policy_reader=AsyncMock(return_value=SimpleNamespace(allowed_model_ids=[9, 3, 5])),
        model_loader=load_model,
        llm_builder=lambda *args: None,
        capabilities_for=lambda *args: ChatCapabilities(),
        usage=None,
        now=lambda: datetime(2026, 12, 16, tzinfo=UTC),
        billing_enabled=False,
    )
    data = (await service.list_models(principal()))["data"]
    assert [item["id"] for item in data] == ["bisheng:3", "bisheng:5", "bisheng:9"]


async def test_desktop_without_billing_reads_workbench_objects_in_the_employee_tenant(monkeypatch):
    from types import SimpleNamespace

    from bisheng.api.v1.schemas import WSModel
    from bisheng.common.errcode.dsh import DshModelNotAllowedError
    from bisheng.common.services.config_service import settings
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.dsh.api.endpoints import models as model_endpoints
    from bisheng.dsh.domain.services import model_catalog
    from bisheng.dsh.domain.services.access import DshPrincipal, principal_scope

    async def visible(user_id):
        assert (user_id, get_current_tenant_id()) == (20, 2)
        return [WSModel(id="42")]

    monkeypatch.setattr(settings.credit_billing, "enabled", False)
    monkeypatch.setattr(model_catalog, "visible_workbench_models", visible)
    employee = DshPrincipal(tenant_id="2", user_id="20", session_id="s")
    runtime = SimpleNamespace(settings=SimpleNamespace(billing_timezone="UTC"))
    with principal_scope(employee):
        assert await model_catalog.visible_workbench_model_ids(20) == [42]
    assert (await model_endpoints.usage(employee, runtime, "bisheng:42"))["billing_enabled"] is False
    with pytest.raises(DshModelNotAllowedError):
        await model_endpoints.usage(employee, runtime, "bisheng:43")


@pytest.mark.parametrize(
    ("listed_ids", "source", "effective_id"),
    [([], "last", None), ([7], "tenant", 7), ([42], "personal", 42)],
)
async def test_desktop_default_is_limited_to_listed_models_without_changing_web_preferences(
    monkeypatch, listed_ids, source, effective_id
):
    from types import SimpleNamespace

    from bisheng.dsh.api.endpoints import models as model_endpoints
    from bisheng.dsh.domain.services.access import DshPrincipal

    listed = [{"id": f"bisheng:{model_id}"} for model_id in listed_ids]
    runtime = SimpleNamespace(model=SimpleNamespace(list_models=AsyncMock(return_value={"data": listed})))
    monkeypatch.setattr(model_endpoints, "get_model_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(service, "_read_personal", lambda _: ("model", 42, 3))
    monkeypatch.setattr(service, "read_tenant_default_model_id", AsyncMock(return_value=7))
    monkeypatch.setattr(service, "_visible_models", AsyncMock(return_value={42: "Personal", 7: "Tenant"}))
    result = await model_endpoints.models(
        await model_endpoints._discovery_deadline(),
        DshPrincipal(tenant_id="2", user_id="20", session_id="s"),
        runtime=None,
    )
    state = result["default_model"]
    assert state["effective"] == {"source": source, "model_id": effective_id}
    assert state["personal"]["model_id"] == 42 and state["personal"]["version"] == 3
    assert state["personal"]["unavailable"] == (42 not in listed_ids)
    assert state["tenant"]["visible"] == (7 in listed_ids)
    assert (await service.read_default_model(20)).effective.model_id == 42


async def test_desktop_does_not_save_web_only_models_or_fall_back_outside_its_list(monkeypatch):
    monkeypatch.setattr(service, "read_tenant_default_model_id", AsyncMock(return_value=7))
    monkeypatch.setattr(service, "_visible_models", AsyncMock(return_value={42: "Personal", 7: "Tenant"}))
    writes = []
    monkeypatch.setattr(service, "_save_personal", lambda *args: writes.append(args) or 4)
    with pytest.raises(DshDefaultModelUnavailableError):
        await service.save_default_model(20, DefaultModelUpdate(mode="model", model_id=42), desktop_ids={7})
    assert writes == []
    state = await service.save_default_model(20, DefaultModelUpdate(mode=None), desktop_ids=set())
    assert state.effective.source == "last" and state.tenant.visible is False
    assert len(writes) == 1


async def test_model_discovery_survives_a_failing_default_model_read(monkeypatch):
    from bisheng.dsh.api.endpoints import models as model_endpoints

    listed = {"object": "list", "data": [{"id": "bisheng:42"}]}
    runtime = type("R", (), {"model": type("M", (), {"list_models": AsyncMock(return_value=dict(listed))})()})()
    monkeypatch.setattr(model_endpoints, "get_model_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(model_endpoints, "read_default_model", AsyncMock(side_effect=RuntimeError("table missing")))
    from bisheng.dsh.domain.services.access import DshPrincipal

    result = await model_endpoints.models(
        await model_endpoints._discovery_deadline(),
        DshPrincipal(tenant_id="2", user_id="20", session_id="s"),
        runtime=None,
    )
    assert result == listed  # the list stands; only the optional field is left out


async def test_a_slow_default_read_leaves_the_model_list_intact(monkeypatch):
    import asyncio

    from bisheng.dsh.api.endpoints import models as model_endpoints
    from bisheng.dsh.domain.services.access import DshPrincipal

    listed = {"object": "list", "data": [{"id": "bisheng:42"}]}
    runtime = type("R", (), {"model": type("M", (), {"list_models": AsyncMock(return_value=dict(listed))})()})()

    async def stalls(user_id, *, desktop_ids):
        await asyncio.sleep(60)

    monkeypatch.setattr(model_endpoints, "get_model_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(model_endpoints, "read_default_model", stalls)
    monkeypatch.setattr(model_endpoints, "DEFAULT_MODEL_BUDGET_SECONDS", 0.05)
    result = await model_endpoints.models(
        await model_endpoints._discovery_deadline(),
        DshPrincipal(tenant_id="2", user_id="20", session_id="s"),
        runtime=None,
    )
    assert result == listed
