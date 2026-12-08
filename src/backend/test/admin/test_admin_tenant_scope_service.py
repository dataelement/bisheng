
"""F004: explicit management targets, role boundaries and audit-before-commit."""

import asyncio
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.admin.domain.services import tenant_scope as domain
from bisheng.common.errcode.admin_scope import (
    AdminScopeChangedError,
    AdminScopeTenantNotFoundError,
    AdminScopeTenantRequiredError,
    AdminScopeUnavailableError,
)


@pytest.fixture
def scope_facts(monkeypatch):
    monkeypatch.setattr(domain, "settings", SimpleNamespace(multi_tenant=SimpleNamespace(enabled=True)))
    monkeypatch.setattr(domain.TenantScopeRepository, "own_tenant_ids", AsyncMock(return_value=(1,)))
    status = AsyncMock(side_effect=lambda tid: "active" if tid in {1, 60, 65} else "disabled")
    monkeypatch.setattr(domain.TenantScopeRepository, "status", status)
    audit = AsyncMock()
    monkeypatch.setattr(domain.AuditLogDao, "ainsert_v2", audit)
    redis = AsyncMock(side_effect=AssertionError("No management preference may read Redis"))
    monkeypatch.setattr(import_module("bisheng.core.cache.redis_manager"), "get_redis_client", redis)
    return SimpleNamespace(status=status, audit=audit, redis=redis)


async def test_same_user_targets_are_independent(scope_facts):
    first, second = await asyncio.gather(
        *[
            domain.TenantScopeService.get_scope(191, is_super=True, require_selection=True, requested_tenant=tid)
            for tid in [60, 65]
        ]
    )
    assert [first["scope_tenant_id"], second["scope_tenant_id"]] == [60, 65]
    assert first["expires_at"] is None
    scope_facts.redis.assert_not_awaited()


@pytest.mark.parametrize("target", [None, "", "-1", "x", chr(0xFF11), True, 0])
async def test_missing_or_malformed_super_target_is_rejected(scope_facts, target):
    with pytest.raises(AdminScopeTenantRequiredError):
        await domain.TenantScopeService.get_scope(191, is_super=True, require_selection=True, requested_tenant=target)


async def test_bootstrap_has_no_server_side_selection(scope_facts):
    own = await domain.TenantScopeService.get_scope(191, is_super=True)
    assert own == {"scope_tenant_id": 1, "source": "own", "expires_at": None}
    scope_facts.audit.assert_not_awaited()
    scope_facts.redis.assert_not_awaited()


async def test_ordinary_user_cannot_choose_foreign_tenant(scope_facts):
    with pytest.raises(AdminScopeChangedError):
        await domain.TenantScopeService.get_scope(191, is_super=False, requested_tenant=60)
    own = await domain.TenantScopeService.get_scope(191, is_super=False, requested_tenant=1)
    assert own["scope_tenant_id"] == 1


async def test_disabled_target_is_rejected(scope_facts):
    with pytest.raises(AdminScopeTenantNotFoundError):
        await domain.TenantScopeService.get_scope(191, is_super=True, requested_tenant=99)


async def test_single_tenant_mode_cannot_select_foreign_target(scope_facts):
    domain.settings.multi_tenant.enabled = False
    with pytest.raises(AdminScopeChangedError):
        await domain.TenantScopeService.get_scope(191, is_super=True, requested_tenant=60)


async def test_switch_is_audited_without_mutating_other_sessions(scope_facts):
    result = await domain.TenantScopeService.set_scope(191, 60, {"from_scope": "65", "ip": "127.0.0.1"})
    assert result["scope_tenant_id"] == 60
    event = scope_facts.audit.call_args.kwargs
    assert event["tenant_id"] == 60 and event["operator_tenant_id"] == 1
    assert event["metadata"]["from_scope"] == 65
    assert event["metadata"]["to_scope"] == 60
    scope_facts.redis.assert_not_awaited()
    with pytest.raises(AdminScopeTenantRequiredError):
        await domain.TenantScopeService.get_scope(191, is_super=True, require_selection=True)


async def test_audit_and_status_outages_fail_closed(scope_facts):
    scope_facts.audit.side_effect = RuntimeError("audit unavailable")
    with pytest.raises(AdminScopeUnavailableError):
        await domain.TenantScopeService.set_scope(191, 60)
    scope_facts.status.side_effect = RuntimeError("database unavailable")
    with pytest.raises(AdminScopeUnavailableError):
        await domain.TenantScopeService.get_scope(191, is_super=True, requested_tenant=60)
    scope_facts.redis.assert_not_awaited()
