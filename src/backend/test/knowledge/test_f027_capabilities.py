"""F027: the capability that decides whether the page offers "申请上传".

Three facts have to line up before the entrance is promised, and each one fails
silently in a different way:

* a member who already holds ``upload_file`` must not see an application button
  (the API would answer 18082);
* a disabled scenario, or one with no enabled route, must not promise an
  entrance — otherwise the applicant uploads every byte and only then learns the
  approval flow is broken;
* ``visible`` must not be part of the decision. It is an OpenFGA base relation
  and never appears in a user's action list, so gating on it makes the
  capability permanently ``unsupported`` (the same defect that once hid the wiki
  button from space owners).

Both the native and the provider branch of ``get_capabilities`` must carry the
field: native is the common case, and a provider-only field leaves the entrance
invisible exactly where it is needed most.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bisheng.common.errcode.knowledge_space import SpacePermissionDeniedError
from bisheng.knowledge.api.endpoints import knowledge_space as endpoint

SPACE = 20
TENANT = 101


class FakeService:
    def __init__(self, *, can_upload=False, visible=True):
        self.login_user = SimpleNamespace(user_id=7, user_name="viewer-a", tenant_id=TENANT)
        self.can_upload = can_upload
        self.visible = visible
        self.seen: list[tuple] = []

    async def _check_action(self, resource_type, resource_id, action):
        self.seen.append((resource_type, resource_id, action))
        if action == "upload_file":
            return self.can_upload
        return self.visible

    async def _require_action(self, resource_type, resource_id, action):
        if not await self._check_action(resource_type, resource_id, action):
            raise SpacePermissionDeniedError()


class FakeScenarioRepository:
    def __init__(self, *, present=True, enabled=True, routes=("flow",)):
        self.present = present
        self.enabled = enabled
        self.routes = routes

    async def get_scenario_by_code(self, tenant_id, scenario_code):
        if not self.present:
            return None
        return SimpleNamespace(id=5, scenario_code=scenario_code, enabled=self.enabled)

    async def list_route_rules(self, tenant_id, scenario_id):
        return [
            SimpleNamespace(id=index + 1, route_type=route_type, enabled=True)
            for index, route_type in enumerate(self.routes)
        ]


@pytest.fixture()
def scenario(monkeypatch):
    holder = {"repo": FakeScenarioRepository()}

    def install(**kwargs):
        holder["repo"] = FakeScenarioRepository(**kwargs)
        return holder["repo"]

    # The endpoint imports the repository inside the function, so patch the class
    # attributes. These are classmethods invoked on the class (no bound cls), so
    # the stubs are statics with the same argument count.
    repo_class = _repository_class()
    monkeypatch.setattr(
        repo_class,
        "get_scenario_by_code",
        staticmethod(lambda tenant_id, code: holder["repo"].get_scenario_by_code(tenant_id, code)),
    )
    monkeypatch.setattr(
        repo_class,
        "list_route_rules",
        staticmethod(lambda tenant_id, scenario_id: holder["repo"].list_route_rules(tenant_id, scenario_id)),
    )
    install.holder = holder
    return install


def _repository_class():
    from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository

    return ApprovalScenarioRepository


@pytest.fixture(autouse=True)
def tenant(monkeypatch):
    monkeypatch.setattr("bisheng.core.context.tenant.get_current_tenant_id", lambda: TENANT)


class TestNativeBranch:
    async def test_a_viewer_with_an_enabled_scenario_may_apply(self, scenario, monkeypatch):
        scenario()
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _native)

        response = await endpoint.get_capabilities(SPACE, svc=FakeService())

        assert response.data["provider_key"] == "native"
        assert response.data["capabilities"]["upload_approval"] == "supported"

    async def test_an_editor_is_not_offered_the_application_entrance(self, scenario, monkeypatch):
        scenario()
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _native)

        response = await endpoint.get_capabilities(SPACE, svc=FakeService(can_upload=True))

        assert response.data["capabilities"]["upload_approval"] == "unsupported"

    async def test_a_disabled_scenario_is_not_promised(self, scenario, monkeypatch):
        scenario(enabled=False)
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _native)

        response = await endpoint.get_capabilities(SPACE, svc=FakeService())

        assert response.data["capabilities"]["upload_approval"] == "unsupported"

    async def test_a_missing_scenario_row_is_not_promised(self, scenario, monkeypatch):
        scenario(present=False)
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _native)

        response = await endpoint.get_capabilities(SPACE, svc=FakeService())

        assert response.data["capabilities"]["upload_approval"] == "unsupported"

    async def test_a_scenario_without_any_route_is_not_promised(self, scenario, monkeypatch):
        """No route means the batch would land in ``route_missing`` after upload."""
        scenario(routes=())
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _native)

        response = await endpoint.get_capabilities(SPACE, svc=FakeService())

        assert response.data["capabilities"]["upload_approval"] == "unsupported"

    async def test_the_decision_adds_no_second_visibility_check(self, scenario, monkeypatch):
        """``visible`` is a base relation; only the endpoint's own guard may read it."""
        scenario()
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _native)
        svc = FakeService()

        await endpoint.get_capabilities(SPACE, svc=svc)

        assert svc.seen.count(("knowledge_space", SPACE, "visible")) == 1
        assert ("knowledge_space", SPACE, "upload_file") in svc.seen

    async def test_a_broken_configuration_fails_closed(self, monkeypatch):
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _native)

        def boom(tenant_id, code):
            raise RuntimeError("approval config unreachable")

        monkeypatch.setattr(_repository_class(), "get_scenario_by_code", staticmethod(boom))

        response = await endpoint.get_capabilities(SPACE, svc=FakeService())

        assert response.data["capabilities"]["upload_approval"] == "unsupported"


class TestProviderBranch:
    async def test_an_external_space_also_reports_the_field(self, scenario, monkeypatch):
        scenario()
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _provider_route)
        monkeypatch.setattr(endpoint.uploads, "upload_admission", _admission_ok)

        response = await endpoint.get_capabilities(SPACE, svc=FakeService())

        assert response.data["provider_key"] == "weknora"
        assert response.data["capabilities"]["upload_approval"] == "supported"
        # The pre-existing provider fields are untouched.
        assert response.data["capabilities"]["upload"] == "supported"

    async def test_an_unusable_provider_port_withdraws_the_entrance(self, scenario, monkeypatch):
        """The batch could never be replayed, so no entrance is offered."""
        scenario()
        monkeypatch.setattr(endpoint.provider, "resolve_space_route", _provider_route)

        async def unusable(service, route):
            return None

        monkeypatch.setattr(endpoint.uploads, "upload_admission", unusable)

        response = await endpoint.get_capabilities(SPACE, svc=FakeService())

        assert response.data["capabilities"]["upload_approval"] == "unsupported"


async def _native(space_id):
    return None


async def _provider_route(space_id):
    return SimpleNamespace(provider_key="weknora", capability_revision=1, generation=2, tenant_id=TENANT)


async def _admission_ok(service, route):
    return SimpleNamespace(user_limit=1, tenant_limit=1, port=SimpleNamespace())
