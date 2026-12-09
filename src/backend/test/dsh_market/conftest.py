"""Shared fixtures for the enterprise market tests.

These tests run without a platform database or OpenFGA.
"""

from unittest.mock import AsyncMock

import pytest

from bisheng.dsh_market.api import auth as market_auth


@pytest.fixture(autouse=True)
async def _isolated_tenant_context():
    """Run every market test without an inherited tenant context.

    Several ``test/app_publish`` modules seed ``current_tenant_id`` (tenant 1) inside
    their async tests; pytest-asyncio runs every test of a loop scope in one shared
    ``asyncio.Runner`` context, so the id survives into the next async test. Once
    ``bisheng.core.database`` is imported anywhere in the session the tenant filter is
    live, and the leaked id silently hides the tenant-2 rows these tests insert.
    Measured 2026-11-26: ``test/app_publish`` followed by ``test_market_permission.py``
    failed 13 tests with ``ctx_tid=1 obj_tid=2`` warnings; each package passed alone.
    The fixture is ``async`` on purpose: a sync fixture resets the main-thread context,
    which the runner never reads.
    """
    from bisheng.core.context import tenant

    variables = (
        (tenant.current_tenant_id, None),
        (tenant._bypass_tenant_filter, True),
        (tenant._admin_scope_tenant_id, None),
        (tenant._is_management_api, False),
    )
    tokens = [(var, var.set(value)) for var, value in variables]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


@pytest.fixture(autouse=True)
def market_import_approval(request, monkeypatch):
    """F008: an employee import raises an approval request through the approval centre.

    The engine needs its tables and routes; the market business tests run without
    them, so the submission is replaced by a recorder that marks the record pending
    the way the real one does. ``test_import_approval.py`` exercises the real module.
    """
    from unittest.mock import AsyncMock

    if getattr(request.module, "REAL_IMPORT_APPROVAL", False):
        return None
    from bisheng.dsh_market.domain import import_approval

    async def submit(resource_type, repository, actor, task):
        if task.get("status") != "completed" or not task.get("version_id"):
            return task
        resource_id = repository.item_for_version(int(actor.tenant_id), task["version_id"])
        repository.mark_pending_review(int(actor.tenant_id), resource_id, int(actor.user_id))
        repository.set_review_instance(int(actor.tenant_id), resource_id, 777)
        return {**task, "resource_id": resource_id, "review_state": "pending", "review_instance_id": 777}

    fake = AsyncMock(side_effect=submit)
    monkeypatch.setattr(import_approval, "submit_import_request", fake)
    return fake


@pytest.fixture(autouse=True)
def _no_plugin_workbench_menu(monkeypatch):
    """F002: ``market_admin`` falls back to the "plugin_workbench" menu lookup for
    non-administrators, which reads the user's roles. Default it to "no menu" so the
    administrator-boundary assertions stay database-free; tests that exercise the
    menu path patch it explicitly."""
    monkeypatch.setattr(market_auth, "_holds_plugin_workbench_menu", AsyncMock(return_value=False))


@pytest.fixture(autouse=True)
def market_items_visible(request, monkeypatch):
    """F022: market business tests run without F048, so every item is visible.

    Registration after an import is a no-op here. Authorization tests set
    ``REAL_MARKET_PERMISSION = True`` in their module and install their own
    fakes below the decision functions instead.
    """
    if getattr(request.module, "REAL_MARKET_PERMISSION", False):
        return
    from bisheng.dsh_market.domain import permission

    async def visible_ids(actor, resource_type, records):
        return {record.id for record in records if record.tenant_id == int(actor.tenant_id)}

    async def ensure_registered(resource_type, *, tenant_id, resource_id, operator_id):
        return None

    async def ensure_owned_registered(resource_type, *, tenant_id, resource_id, owner_user_id):
        return None

    monkeypatch.setattr(permission, "_visible_ids", visible_ids)
    # F003: a menu holder manages every item of the tenant in these business
    # tests; the manager-level tests install their own decision fakes.
    monkeypatch.setattr(
        permission,
        "_actionable_ids",
        lambda actor, resource_type, records, action: visible_ids(actor, resource_type, records),
    )
    monkeypatch.setattr(permission, "ensure_registered", ensure_registered)
    monkeypatch.setattr(permission, "ensure_owned_registered", ensure_owned_registered)
