"""F005: a cloud workbench's entry is judged on its bound enterprise workbench and carries the level header."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.app_runtime.domain.services import entry_authz_service as module

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _isolated_tenant_context():
    """authorize_entry pins the app's tenant on the ContextVar; give it back afterwards.

    Without this the pinned tenant leaks into the next test module and the
    market permission tests see a foreign tenant on every record.
    """
    from bisheng.core.context.tenant import current_tenant_id

    token = current_tenant_id.set(None)
    try:
        yield
    finally:
        current_tenant_id.reset(token)


def _actor(*, is_global_super=False):
    return SimpleNamespace(user_id=7, tenant_id=1, is_global_super=is_global_super)


@pytest.fixture
def decisions(monkeypatch):
    state = {"allowed": set(), "calls": []}

    async def check(actor, *, resource_type, resource_id, action):
        state["calls"].append((resource_type, resource_id, action))
        return (resource_type, action) in state["allowed"]

    monkeypatch.setattr(module, "check_business_action", check)
    monkeypatch.setattr("bisheng.common.permission_identity.check_tenant_admin", AsyncMock(return_value=False))
    return state


async def test_access_level_follows_the_workbench_grants(decisions):
    assert await module._workbench_access_level(_actor(), "w1") == "viewer"
    decisions["allowed"].add((module.WORKBENCH_RESOURCE_TYPE, "manage_permission"))
    assert await module._workbench_access_level(_actor(), "w1") == "manager"
    decisions["allowed"].add((module.WORKBENCH_RESOURCE_TYPE, "delete"))
    assert await module._workbench_access_level(_actor(), "w1") == "owner"
    assert all(resource_type == module.WORKBENCH_RESOURCE_TYPE for resource_type, _, _ in decisions["calls"])


async def test_administrators_are_managers_without_grants(decisions, monkeypatch):
    assert await module._workbench_access_level(_actor(is_global_super=True), "w1") == "manager"
    monkeypatch.setattr("bisheng.common.permission_identity.check_tenant_admin", AsyncMock(return_value=True))
    assert await module._workbench_access_level(_actor(), "w1") == "manager"
    assert decisions["calls"] == []


@pytest.fixture
def entry(monkeypatch, decisions):
    """authorize_entry with the session, app and identity collaborators stubbed; only the F005 branch is real."""
    # Patched through the module's own reference: test/permission/test_middleware_token_version.py
    # replaces ``config_service.settings`` with a mock for good, so a fresh import would patch the
    # mock while ``authorize_entry`` keeps reading the object it imported at collection.
    settings = module.settings
    monkeypatch.setattr(settings.app_runtime, "enabled", True, raising=False)
    monkeypatch.setattr(settings.app_runtime, "runtime_protocol_version", 1)
    app = SimpleNamespace(id="app-1", slug="bidread", name="招投标解读", state="online", tenant_id=1, kind="workbench")
    monkeypatch.setattr(module, "_decode_jwt_subject", lambda token: {"user_id": 7, "tenant_id": 1, "user_name": "u"})
    monkeypatch.setattr(module, "_session_invalid_reason", AsyncMock(return_value=None))
    monkeypatch.setattr(module, "_load_app_by_slug", AsyncMock(return_value=app))
    monkeypatch.setattr(module, "_build_actor", AsyncMock(return_value=_actor()))
    monkeypatch.setattr(module, "_owner_name", AsyncMock(return_value="owner"))
    monkeypatch.setattr(module, "_user_facts", AsyncMock(return_value=("u", "human")))
    monkeypatch.setattr(module, "_obo_signing_snapshot", lambda: {"secret": "x"})
    monkeypatch.setattr(module, "obo_configuration_status", lambda config: None)
    monkeypatch.setattr(module, "_identity_material", AsyncMock(return_value={"X-BiSheng-App-Id": "app-1"}))
    monkeypatch.setattr(module, "_issue_obo_token", lambda **kwargs: ("token", "2026-11-27T00:00:00"))
    # The access record is a fire-and-forget DB write; in a unit run it would
    # create the real engine and poison every later database-backed test.
    monkeypatch.setattr(module, "schedule_access_record", lambda *args, **kwargs: None)
    binding = {"value": {"id": "w1", "disabled": False}}
    monkeypatch.setattr(module, "_cloud_workbench_binding", AsyncMock(side_effect=lambda app: binding["value"]))
    return SimpleNamespace(binding=binding, app=app)


async def test_cloud_workbench_entry_is_judged_on_the_bound_workbench(entry, decisions):
    verdict = await module.authorize_entry(slug="bidread", access_token="t", request_id="r")
    assert verdict["decision"] == module.DECISION_FORBIDDEN
    assert (module.WORKBENCH_RESOURCE_TYPE, "w1", module.ENTRY_ACTION) in decisions["calls"]
    assert not any(resource_type == "app" for resource_type, _, _ in decisions["calls"])

    decisions["allowed"].update(
        {(module.WORKBENCH_RESOURCE_TYPE, "visible"), (module.WORKBENCH_RESOURCE_TYPE, "manage_permission")}
    )
    verdict = await module.authorize_entry(slug="bidread", access_token="t", request_id="r")
    assert verdict["decision"] == module.DECISION_ALLOW
    assert verdict["headers"]["X-BiSheng-Access-Level"] == "manager"


async def test_unbound_or_disabled_cloud_workbench_is_not_found(entry, decisions):
    decisions["allowed"].add((module.WORKBENCH_RESOURCE_TYPE, "visible"))
    entry.binding["value"] = {"id": "w1", "disabled": True}
    assert (await module.authorize_entry(slug="bidread", access_token="t", request_id="r"))[
        "decision"
    ] == module.DECISION_NOT_FOUND
    entry.binding["value"] = None
    assert (await module.authorize_entry(slug="bidread", access_token="t", request_id="r"))[
        "decision"
    ] == module.DECISION_NOT_FOUND
