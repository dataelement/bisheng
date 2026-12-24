"""Celery tenant routing and ContextVar restoration (AC-45,46,66)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.worker.assistant import workspace_cleanup as worker


@pytest.mark.parametrize("payload,header", [(101, None), (101, 202), (0, 0), (True, True), (202, 202)])
def test_cleanup_refuses_missing_conflicting_or_unrestored_tenant(runtime_context, payload, header):
    with pytest.raises(ValueError):
        worker.require_cleanup_tenant(payload, header)


def test_dispatch_scopes_publish_and_restores_parent_context(runtime_context, monkeypatch):
    calls = []
    app = SimpleNamespace(maintenance_tenants=AsyncMock(side_effect=[[101, 202], []]))
    monkeypatch.setattr(worker, "AssistantRuntimeApplication", lambda: app)
    import asyncio

    monkeypatch.setattr(worker, "run_async_task", lambda factory: asyncio.run(factory()))

    def publish(**kwargs):
        from bisheng.worker.tenant_context import inject_tenant_header

        headers = kwargs["headers"]
        inject_tenant_header(headers=headers)
        calls.append((get_current_tenant_id(), kwargs["kwargs"]["tenant_id"], headers["tenant_id"]))

    monkeypatch.setattr(worker.cleanup_workspace_tenant, "apply_async", publish)
    assert worker.dispatch_workspace_cleanup.run() == {"dispatched": 2}
    assert calls == [(101, 101, 101), (202, 202, 202)]
    assert get_current_tenant_id() == 101
