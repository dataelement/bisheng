"""F001: the login-page trial-request link is a database-only setting.

The link lives in its own ``config`` row, so operations change it with one SQL
UPDATE — no admin GUI, no yaml editing inside the initdb_config blob. These
tests pin the properties that make that workable:

  * a missing row reads as "not configured" (the login-page entry stays hidden);
  * a mis-stored link (not an absolute http(s) URL) is dropped, never handed out;
  * a database hiccup on the read path never breaks GET /api/v1/env;
  * the row is created on boot, and a stored value is never overwritten;
  * a value written by an earlier build (the retired yaml key) is carried over.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from bisheng.api.v1 import endpoints
from bisheng.common.models.config import ConfigDao, ConfigKeyEnum
from bisheng.common.services.config_service import settings
from bisheng.core.config.settings import OpenApiConf, WorkflowConf

ROW_KEY = "saas_tenant_request_form_url"


def _fake_settings(form_url: str):
    """Settings stub with everything ``get_env`` reads (see the workflow switch test)."""
    return SimpleNamespace(
        environment="test",
        multi_tenant=SimpleNamespace(enabled=True),
        get_knowledge=lambda: SimpleNamespace(image_parser_enabled=False, version_management=None),
        get_from_db=lambda key: {} if key == "env" else "",
        get_system_login_method=lambda: SimpleNamespace(bisheng_pro=False, dashboard_pro=False),
        open_platform=SimpleNamespace(enabled=False),
        open_api=OpenApiConf(),
        app_runtime=SimpleNamespace(enabled=False),
        get_workflow_conf=lambda: WorkflowConf(auto_rerun_on_open=False),
        get_trial_request_form_url=lambda: form_url,
    )


def test_missing_row_reads_as_not_configured(monkeypatch):
    monkeypatch.setattr(ConfigDao, "get_config", lambda _key: None)

    assert settings.get_trial_request_form_url() == ""


def test_stored_value_is_returned_trimmed(monkeypatch):
    monkeypatch.setattr(ConfigDao, "get_config", lambda _key: SimpleNamespace(value="  https://x.test/form  "))

    assert settings.get_trial_request_form_url() == "https://x.test/form"


def test_non_http_value_is_dropped(monkeypatch):
    """Fail closed: a mis-stored link never reaches the login page."""
    monkeypatch.setattr(ConfigDao, "get_config", lambda _key: SimpleNamespace(value="javascript:alert(1)"))

    assert settings.get_trial_request_form_url() == ""


@pytest.mark.parametrize(
    "stored",
    [
        "https://",
        "https:///path",
        "http://exa mple.com/form",
        "https://x.test/\x00form",
        "ftp://x.test/form",
        "/relative/path",
        "not a url",
    ],
)
def test_malformed_values_are_dropped(monkeypatch, stored):
    monkeypatch.setattr(ConfigDao, "get_config", lambda _key: SimpleNamespace(value=stored))

    assert settings.get_trial_request_form_url() == ""


def test_uppercase_scheme_is_kept(monkeypatch):
    monkeypatch.setattr(ConfigDao, "get_config", lambda _key: SimpleNamespace(value="HTTPS://x.test/form"))

    assert settings.get_trial_request_form_url() == "HTTPS://x.test/form"


def test_database_failure_reads_as_not_configured(monkeypatch):
    def boom(_key):
        raise RuntimeError("database is down")

    monkeypatch.setattr(ConfigDao, "get_config", boom)

    assert settings.get_trial_request_form_url() == ""


def test_env_endpoint_carries_the_link(monkeypatch):
    monkeypatch.setattr(endpoints, "bisheng_settings", _fake_settings("https://x.test/form"))

    response = endpoints.get_env()

    assert response.data["saas_tenant_request_form_url"] == "https://x.test/form"


def test_env_endpoint_carries_an_empty_link(monkeypatch):
    monkeypatch.setattr(endpoints, "bisheng_settings", _fake_settings(""))

    response = endpoints.get_env()

    assert response.data["saas_tenant_request_form_url"] == ""


async def test_row_is_created_when_missing(monkeypatch):
    inserted = []

    async def fake_insert(config):
        inserted.append(config)
        return config

    async def no_row(_key):
        return None

    async def no_init_db(_key):
        return None

    monkeypatch.setattr(ConfigDao, "aget_config_by_key", no_row)
    monkeypatch.setattr(ConfigDao, "aget_config", no_init_db)
    monkeypatch.setattr(ConfigDao, "async_insert_config", fake_insert)

    await settings.ensure_trial_request_form_url_row()

    assert [c.key for c in inserted] == [ROW_KEY]
    assert inserted[0].value == ""


async def test_existing_row_is_never_overwritten(monkeypatch):
    inserted = []

    async def fake_insert(config):
        inserted.append(config)
        return config

    async def existing_row(_key):
        return SimpleNamespace(key=ROW_KEY, value="https://x.test/form")

    monkeypatch.setattr(ConfigDao, "aget_config_by_key", existing_row)
    monkeypatch.setattr(ConfigDao, "async_insert_config", fake_insert)

    await settings.ensure_trial_request_form_url_row()

    assert inserted == []


async def test_retired_yaml_value_is_carried_into_the_new_row(monkeypatch):
    inserted = []
    blob = "env:\n  saas_tenant_request_form_url: https://x.test/form\n"

    async def fake_insert(config):
        inserted.append(config)
        return config

    async def no_row(_key):
        return None

    async def init_db_row(_key):
        assert _key is ConfigKeyEnum.INIT_DB
        return SimpleNamespace(value=blob)

    monkeypatch.setattr(ConfigDao, "aget_config_by_key", no_row)
    monkeypatch.setattr(ConfigDao, "aget_config", init_db_row)
    monkeypatch.setattr(ConfigDao, "async_insert_config", fake_insert)

    await settings.ensure_trial_request_form_url_row()

    assert inserted[0].value == "https://x.test/form"


async def test_row_creation_failure_leaves_the_link_unset(monkeypatch):
    async def no_row(_key):
        return None

    async def broken_insert(_config):
        raise RuntimeError("database is down")

    monkeypatch.setattr(ConfigDao, "aget_config_by_key", no_row)
    monkeypatch.setattr(ConfigDao, "async_insert_config", broken_insert)

    # Must not raise: a missing row only means "not configured".
    await settings.ensure_trial_request_form_url_row()


async def test_unique_key_race_is_tolerated(monkeypatch):
    """Two replicas booting at once: the loser must not fail the startup."""

    async def no_row(_key):
        return None

    async def racing_insert(_config):
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    monkeypatch.setattr(ConfigDao, "aget_config_by_key", no_row)
    monkeypatch.setattr(ConfigDao, "async_insert_config", racing_insert)

    # Must not raise: the other replica's row is already there.
    await settings.ensure_trial_request_form_url_row()


async def test_retired_yaml_value_is_validated(monkeypatch):
    """A retired yaml value is migrated only when it is a usable link."""
    inserted = []
    blob = "env:\n  saas_tenant_request_form_url: javascript:alert(1)\n"

    async def fake_insert(config):
        inserted.append(config)
        return config

    async def no_row(_key):
        return None

    async def init_db_row(_key):
        return SimpleNamespace(value=blob)

    monkeypatch.setattr(ConfigDao, "aget_config_by_key", no_row)
    monkeypatch.setattr(ConfigDao, "aget_config", init_db_row)
    monkeypatch.setattr(ConfigDao, "async_insert_config", fake_insert)

    await settings.ensure_trial_request_form_url_row()

    assert inserted[0].value == ""
