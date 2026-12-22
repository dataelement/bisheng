"""F001: the login-page trial-request entry is driven by two settings in the
``env`` section of the system configuration (admin UI: System -> Config):

  * ``saas_tenant_request_enabled`` — the switch, off by default;
  * ``saas_tenant_request_form_url`` — the external application form link.

Both travel to the browser through the existing ``GET /api/v1/env`` chain, so
the backend needs no feature-specific code. These tests pin the shipped
defaults and the wiring that keeps the entry hidden until an operator turns
the switch on and fills in a link.
"""

from pathlib import Path
from types import SimpleNamespace

import yaml

from bisheng.api.v1 import endpoints
from bisheng.common.services.config_service import ConfigService
from bisheng.core.config.open_platform import OpenApiConf
from bisheng.core.config.settings import WorkflowConf


def _initdb_config() -> dict:
    config_path = Path(__file__).parents[2] / "bisheng" / "initdb_config.yaml"
    return yaml.safe_load(config_path.read_text(encoding="utf-8"))


def test_trial_request_switch_ships_disabled():
    """The entry is off until someone turns it on."""
    assert _initdb_config()["env"]["saas_tenant_request_enabled"] is False


def test_trial_request_link_ships_empty():
    assert _initdb_config()["env"]["saas_tenant_request_form_url"] == ""


def test_existing_install_gets_the_switch_without_overwriting_the_link():
    """An install that already has a link keeps it; only the switch is added."""
    file_config = """\
env:
  saas_tenant_request_enabled: false
  saas_tenant_request_form_url: ""
"""
    db_config = """\
env:
  saas_tenant_request_form_url: "https://x.test/form"
"""

    merged, added = ConfigService.merge_missing_config(file_config, db_config)
    config = yaml.safe_load(merged)

    assert config["env"]["saas_tenant_request_enabled"] is False
    assert config["env"]["saas_tenant_request_form_url"] == "https://x.test/form"
    assert added == ["env.saas_tenant_request_enabled"]


def test_env_exposes_both_trial_request_settings(monkeypatch):
    env_settings = {
        "saas_tenant_request_enabled": True,
        "saas_tenant_request_form_url": "https://x.test/form",
    }
    fake_settings = SimpleNamespace(
        environment="test",
        multi_tenant=SimpleNamespace(enabled=True),
        get_knowledge=lambda: SimpleNamespace(image_parser_enabled=False, version_management=None),
        get_from_db=lambda key: env_settings if key == "env" else "",
        get_system_login_method=lambda: SimpleNamespace(bisheng_pro=False, dashboard_pro=False),
        open_platform=SimpleNamespace(enabled=False),
        open_api=OpenApiConf(),
        app_runtime=SimpleNamespace(enabled=False),
        get_workflow_conf=lambda: WorkflowConf(auto_rerun_on_open=False),
    )
    monkeypatch.setattr(endpoints, "bisheng_settings", fake_settings)

    response = endpoints.get_env()

    assert response.data["saas_tenant_request_enabled"] is True
    assert response.data["saas_tenant_request_form_url"] == "https://x.test/form"


def test_env_keeps_the_trial_request_entry_off_by_default(monkeypatch):
    """A fresh install ships both settings off / empty, so the entry stays hidden."""
    fake_settings = SimpleNamespace(
        environment="test",
        multi_tenant=SimpleNamespace(enabled=True),
        get_knowledge=lambda: SimpleNamespace(image_parser_enabled=False, version_management=None),
        get_from_db=lambda key: {} if key == "env" else "",
        get_system_login_method=lambda: SimpleNamespace(bisheng_pro=False, dashboard_pro=False),
        open_platform=SimpleNamespace(enabled=False),
        open_api=OpenApiConf(),
        app_runtime=SimpleNamespace(enabled=False),
        get_workflow_conf=lambda: WorkflowConf(auto_rerun_on_open=False),
    )
    monkeypatch.setattr(endpoints, "bisheng_settings", fake_settings)

    response = endpoints.get_env()

    assert "saas_tenant_request_enabled" not in response.data
    assert "saas_tenant_request_form_url" not in response.data
