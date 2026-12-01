"""A WeKnora outage must not surface as a bare 500.

`read_provider_settings` / `change_provider_settings` are the two provider
endpoints that skipped the upstream-failure mapping the other four already use.
The consequence was not cosmetic: a refused connection became an unlabelled 500,
and the client answered it with its generic "check your access permissions"
copy — the one message that sends an administrator looking for a grant that was
never missing.

The distinction this file pins:

* transport failures (refused / timed out) and an unusable receipt → 18089;
* a revision conflict is **not** mapped to 18089 — it is the caller's to resolve
  and must stay distinguishable.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.knowledge.api.endpoints import knowledge_space as endpoint
from bisheng.knowledge.application.provider_v1_runtime import ProviderFeatureUnavailable

SPACE = 20
TENANT = 101
ACTOR = 7


class FakeService:
    def __init__(self):
        self.login_user = SimpleNamespace(user_id=ACTOR, user_name="admin", tenant_id=TENANT)
        self.request = None

    async def _require_action(self, resource_type, resource_id, action):
        return None

    async def _check_action(self, resource_type, resource_id, action):
        return True


def _install(monkeypatch, *, read_settings=None, settings=None):
    route = SimpleNamespace(provider_key="weknora", capability_revision=1, generation=2, tenant_id=TENANT)
    monkeypatch.setattr(endpoint.provider, "resolve_space_route", AsyncMock(return_value=route))
    monkeypatch.setattr(endpoint, "get_current_tenant_id", lambda: TENANT)

    engine = SimpleNamespace()
    if read_settings is not None:
        engine.read_settings = read_settings
    if settings is not None:
        engine.settings = settings

    async def build_provisioning(login_user):
        return engine

    monkeypatch.setattr(
        "bisheng.knowledge.application.provider_provision_runtime.build_provisioning",
        build_provisioning,
    )
    return engine


class TestReadSettings:
    async def test_a_refused_connection_answers_18089_not_500(self, monkeypatch):
        _install(
            monkeypatch,
            read_settings=AsyncMock(side_effect=ConnectionError("provider receipt unavailable")),
        )

        with pytest.raises(ProviderFeatureUnavailable) as raised:
            await endpoint.read_provider_settings(SPACE, svc=FakeService())

        assert raised.value.Code == 18089

    async def test_a_timeout_answers_18089(self, monkeypatch):
        _install(monkeypatch, read_settings=AsyncMock(side_effect=TimeoutError("slow")))

        with pytest.raises(ProviderFeatureUnavailable):
            await endpoint.read_provider_settings(SPACE, svc=FakeService())

    async def test_an_unverified_receipt_answers_18089(self, monkeypatch):
        # `read_settings` raises this when the provider answered with something it
        # cannot verify; the operator action is the same as an outage.
        _install(monkeypatch, read_settings=AsyncMock(side_effect=ValueError("unverified settings read")))

        with pytest.raises(ProviderFeatureUnavailable):
            await endpoint.read_provider_settings(SPACE, svc=FakeService())

    async def test_a_successful_read_is_returned_unchanged(self, monkeypatch):
        settings = {"revision": 3, "settings": {"summary_model_id": "m1"}, "pending": None}
        _install(monkeypatch, read_settings=AsyncMock(return_value=settings))

        response = await endpoint.read_provider_settings(SPACE, svc=FakeService())

        assert response.data == settings


class TestChangeSettings:
    @staticmethod
    def _patch_body():
        from bisheng.knowledge.domain.schemas.knowledge_space_schema import ProviderSettingsPatch

        return ProviderSettingsPatch(request_key="key-1", expected_revision=3, patch={"summary_model_id": "m2"})

    @staticmethod
    def _request():
        return SimpleNamespace(headers={"X-Management-Tenant": str(TENANT)})

    async def test_a_refused_connection_answers_18089(self, monkeypatch):
        _install(
            monkeypatch,
            settings=AsyncMock(side_effect=ConnectionError("provider receipt unavailable")),
        )
        # `_expected_provider_tenant` needs a management scope; the endpoint's own
        # tenant guard is covered elsewhere, so it is stubbed here.
        monkeypatch.setattr(
            endpoint,
            "_expected_provider_tenant",
            AsyncMock(return_value=TENANT),
        )

        with pytest.raises(ProviderFeatureUnavailable):
            await endpoint.change_provider_settings(SPACE, self._patch_body(), self._request(), svc=FakeService())

    async def test_a_revision_conflict_is_not_reported_as_an_outage(self, monkeypatch):
        """A conflict is the caller's to resolve; 18089 would hide that."""
        _install(
            monkeypatch,
            settings=AsyncMock(side_effect=ValueError("settings revision or pending write conflict")),
        )
        monkeypatch.setattr(endpoint, "_expected_provider_tenant", AsyncMock(return_value=TENANT))

        with pytest.raises(ValueError, match="revision"):
            await endpoint.change_provider_settings(SPACE, self._patch_body(), self._request(), svc=FakeService())
