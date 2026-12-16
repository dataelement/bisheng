"""The Code node is off unless an operator turns it on (issue #2189).

The node runs user-supplied Python through the configured code interpreter, so
a deployment must not be exposed by default. The gate sits where the node is
*built*, before any executor lookup.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from bisheng.core.config.settings import WorkflowConf
from bisheng.utils.exceptions import IgnoreException
from bisheng.workflow.nodes.code import code as code_node


def _conf(**kwargs) -> WorkflowConf:
    return WorkflowConf(**kwargs)


def test_the_node_is_off_when_nothing_is_configured():
    assert _conf().code_node_enabled is False


@pytest.mark.parametrize("value", ["true", "True", 1, "yes", None, {}, "false"])
def test_only_a_real_boolean_true_turns_it_on(value):
    """A typo in the config must not be the thing that opens code execution."""
    assert _conf(code_node_enabled=value).code_node_enabled is False


def test_an_explicit_true_turns_it_on():
    assert _conf(code_node_enabled=True).code_node_enabled is True


def _with_conf(enabled: bool):
    settings = MagicMock()
    settings.get_workflow_conf.return_value = _conf(code_node_enabled=enabled)
    return patch.object(code_node, "bisheng_settings", settings)


def test_a_disabled_node_refuses_before_reading_any_code():
    with _with_conf(False), pytest.raises(IgnoreException) as raised:
        code_node.assert_code_node_enabled()

    # The runner sees this as the failure reason, so it has to say where to fix it.
    assert "code_node_enabled" in str(raised.value)


def test_an_enabled_node_passes_the_gate():
    with _with_conf(True):
        code_node.assert_code_node_enabled()


@pytest.fixture
def bare_base_node():
    """The gate is all this test cares about; BaseNode's own wiring is not."""
    with patch.object(code_node.BaseNode, "__init__", lambda self, *args, **kwargs: None):
        yield


def test_building_a_node_is_refused_while_the_switch_is_off(bare_base_node):
    """Covers both entry points: a workflow run and the run_once debug call
    build the node the same way."""
    with _with_conf(False), pytest.raises(IgnoreException):
        code_node.CodeNode()


def test_the_gate_runs_before_the_code_is_parsed(bare_base_node):
    with _with_conf(False), patch.object(code_node, "make_code_parser") as parser:
        with pytest.raises(IgnoreException):
            code_node.CodeNode()

    parser.assert_not_called()


def test_fresh_installs_ship_the_node_on():
    shipped = yaml.safe_load((Path(__file__).parents[2] / "bisheng" / "initdb_config.yaml").read_text(encoding="utf-8"))

    assert shipped["workflow"]["code_node_enabled"] is True


@pytest.mark.parametrize(
    "db_config",
    [
        "workflow:\n  max_steps: 50\n",  # section present, key missing
        "linsight:\n  max_steps: 200\n",  # whole workflow section missing
    ],
)
def test_upgrade_backfill_never_turns_the_node_on(db_config, monkeypatch):
    """An upgraded install may still run code on the backend host (type=local).

    The boot-time backfill must add the key as ``false`` there, not the shipped ``true``.
    """
    from bisheng.common.services import config_service

    monkeypatch.setattr(config_service, "get_redis_client_sync", MagicMock())
    shipped = (Path(__file__).parents[2] / "bisheng" / "initdb_config.yaml").read_text(encoding="utf-8")
    row = SimpleNamespace(key="initdb_config", value=db_config)
    session = MagicMock(commit=AsyncMock(), rollback=AsyncMock())
    service = SimpleNamespace(
        merge_missing_config=config_service.ConfigService.merge_missing_config,
        remove_retired_config=config_service.ConfigService.remove_retired_config,
    )

    asyncio.run(
        config_service.ConfigService._backfill_missing_config(service, session, [row], shipped, "initdb_config")
    )

    stored = yaml.safe_load(row.value)
    assert stored["workflow"]["code_node_enabled"] is False
    assert "# 是否允许工作流运行「代码节点」" in row.value
