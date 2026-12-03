"""Shared fixtures for the enterprise market tests.

These tests run without a platform database or OpenFGA.
"""

from unittest.mock import AsyncMock

import pytest

from bisheng.dsh_market.api import auth as market_auth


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
