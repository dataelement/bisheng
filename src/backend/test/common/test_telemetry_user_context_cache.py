"""AC-03, AC-05: scoped cache, shared async/sync lookups and expiry."""

import importlib
import sys
from unittest.mock import MagicMock

import pytest

from bisheng.common.errcode.telemetry import UsageScopeDeniedError
from bisheng.common.schemas.telemetry.base_telemetry_schema import UserContext
from bisheng.core.context.tenant import tenant_execution_scope

for name in (
    "bisheng.common.services.telemetry.telemetry_service",
    "bisheng.common.services.telemetry",
    "bisheng.common.services",
):
    if isinstance(sys.modules.get(name), MagicMock):
        sys.modules.pop(name)
ts = importlib.import_module("bisheng.common.services.telemetry.telemetry_service")
Service = ts.BaseTelemetryService


class Provider:
    def __init__(self):
        self.calls = []

    def load_sync(self, tenant_id, user_id):
        self.calls.append((tenant_id, user_id))
        return UserContext(tenant_id=tenant_id, user_id=user_id, user_name=f"user-{user_id}")

    async def load(self, tenant_id, user_id):
        return self.load_sync(tenant_id, user_id)


@pytest.fixture
def provider():
    p = Provider()
    Service.configure_context_provider(p)
    with tenant_execution_scope(6):
        yield p
    Service.configure_context_provider(None)


def test_sync_cache_shared_only_with_same_tenant(provider):
    first = Service._init_user_context_sync(555)
    assert Service._init_user_context_sync(555) is first
    with tenant_execution_scope(7):
        other = Service._init_user_context_sync(555)
    assert other.tenant_id == 7 and first.tenant_id == 6
    assert provider.calls == [(6, 555), (7, 555)]


def test_sync_user_context_refetched_after_ttl(provider, monkeypatch):
    Service._init_user_context_sync(556)
    monkeypatch.setattr(Service, "_USER_CONTEXT_TTL_SECONDS", -1.0)
    Service._store_cached_user_context(556, UserContext(tenant_id=6, user_id=556, user_name="stale"))
    assert Service._init_user_context_sync(556).user_name == "user-556"
    assert provider.calls == [(6, 556), (6, 556)]


def test_mutated_cached_identity_cannot_relabel_next_event(provider):
    context = Service._init_user_context_sync(555)
    context.tenant_id = 1
    with pytest.raises(UsageScopeDeniedError):
        Service._init_user_context_sync(555)


async def test_async_populates_cache_then_sync_reuses(provider):
    context = await Service._init_user_context(777)
    assert Service._init_user_context_sync(777) is context
    assert provider.calls == [(6, 777)]
