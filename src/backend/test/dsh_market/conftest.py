"""Shared fixtures for the enterprise market tests.

These tests run without a platform database. ``market_admin`` falls back to the
"plugin_workbench" menu lookup for non-administrators (F002), which reads the
user's roles; default it to "no menu" so the administrator-boundary assertions
stay database-free. Tests that exercise the menu path patch it explicitly.
"""

from unittest.mock import AsyncMock

import pytest

from bisheng.dsh_market.api import auth as market_auth


@pytest.fixture(autouse=True)
def _no_plugin_workbench_menu(monkeypatch):
    monkeypatch.setattr(market_auth, "_holds_plugin_workbench_menu", AsyncMock(return_value=False))
