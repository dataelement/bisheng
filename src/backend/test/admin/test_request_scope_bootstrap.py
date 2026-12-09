from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.admin.api.endpoints import request_scope
from bisheng.admin.domain.services import tenant_scope as domain


@pytest.fixture
def scope_facts(monkeypatch):
    settings = SimpleNamespace(multi_tenant=SimpleNamespace(enabled=True))
    monkeypatch.setattr(domain, "settings", settings)
    monkeypatch.setattr(request_scope, "settings", settings)
    monkeypatch.setattr(domain.TenantScopeRepository, "own_tenant_ids", AsyncMock(return_value=(1,)))
    monkeypatch.setattr(domain.TenantScopeRepository, "status", AsyncMock(return_value="active"))
    return SimpleNamespace(user_id=191, tenant_id=1, is_global_super=True)


@pytest.mark.parametrize("initialize", [False, True])
async def test_missing_selection_only_bootstraps_explicitly(scope_facts, initialize):
    result = await request_scope._read(scope_facts, initialize=initialize)
    if initialize:
        assert result.data["scope_tenant_id"] == 1
        assert result.data["user_id"] == 191
        assert result.data["can_select_tenant"] is True
    else:
        assert result.status_code == 400


async def test_bootstrap_revalidates_supplied_target(scope_facts):
    result = await request_scope._read(scope_facts, initialize=True, requested_tenant="65")
    assert result.data["scope_tenant_id"] == 65
    assert result.data["home_tenant_id"] == 1
    domain.TenantScopeRepository.status.assert_awaited_with(65)


async def test_unknown_target_does_not_create_a_default(scope_facts):
    domain.TenantScopeRepository.status.side_effect = RuntimeError("lookup unavailable")
    result = await request_scope._read(scope_facts, initialize=True, requested_tenant="65")
    assert result.status_code == 503


async def test_device_scope_ignores_browser_preference(scope_facts):
    scope_facts._dsh_web_session_tenant_id = 60
    result = await request_scope._read(scope_facts, initialize=True)
    assert result.data["scope_tenant_id"] == 60 and result.data["source"] == "credential"
    denied = await request_scope._read(scope_facts, requested_tenant="65")
    assert denied.status_code == 409


async def test_single_tenant_bootstrap_disables_restoring_preferences(scope_facts):
    domain.settings.multi_tenant.enabled = False
    result = await request_scope._read(scope_facts, initialize=True)
    assert result.data["scope_tenant_id"] == 1
    assert result.data["can_select_tenant"] is False
