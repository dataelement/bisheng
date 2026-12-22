"""GET /api/v1/env exposes the invite-code switch so the platform can hide the tab."""

from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(("db_value", "expected"), [(True, True), (False, False), ({}, False)])
def test_env_exposes_linsight_invitation_code(monkeypatch, db_value, expected):
    from bisheng.api.v1 import endpoints as endpoints_module

    settings_cls = type(endpoints_module.bisheng_settings)
    # A missing key comes back from get_from_db as {}, which must read as off.
    monkeypatch.setattr(
        settings_cls,
        "get_from_db",
        lambda self, key: db_value if key == "linsight_invitation_code" else None,
    )
    monkeypatch.setattr(
        settings_cls,
        "get_system_login_method",
        lambda self: SimpleNamespace(bisheng_pro=False, dashboard_pro=False),
    )
    monkeypatch.setattr(
        settings_cls,
        "get_knowledge",
        lambda self: SimpleNamespace(image_parser_enabled=False, version_management=None),
    )

    assert endpoints_module.get_env().data["linsight_invitation_code"] is expected
