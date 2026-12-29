"""Deep research temperature: model advanced parameters > system config > not sent."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from bisheng.common.services.config_service import ConfigService, _apply_linsight_overrides
from bisheng.core.config.settings import LinsightConf
from bisheng.llm.domain.const import LLMModelType, LLMServerType
from bisheng.llm.domain.llm.llm import BishengLLM

SHIPPED = (Path(__file__).parents[2] / "bisheng/initdb_config.yaml").read_text(encoding="utf-8")


def _payload(advanced, **kwargs) -> dict:
    model = SimpleNamespace(
        id=1,
        model_name="m",
        model_type=LLMModelType.LLM.value,
        online=True,
        config={"user_kwargs": json.dumps(advanced)},
    )
    server = SimpleNamespace(
        id=1,
        name="s",
        type=LLMServerType.OPENAI_COMPATIBLE.value,
        config={"openai_api_base": "http://inference.test/v1", "openai_api_key": "k"},
    )
    llm = BishengLLM.model_construct(**kwargs)
    llm._init_client(model, server, **kwargs)
    return llm.llm._get_request_payload([("user", "hi")])


@pytest.mark.parametrize(
    "advanced,configured,expected",
    [
        ({"temperature": 1}, 0.1, 1),
        ({"temperature": 0}, 0.7, 0),
        ({"temperature": 0.6}, None, 0.6),
        ({}, 0.1, 0.1),
        ({}, 0, 0),
    ],
)
def test_temperature_precedence(advanced, configured, expected):
    payload = _payload(advanced, temperature=configured, prefer_model_temperature=True)
    assert payload["temperature"] == expected


def test_temperature_absent_from_request_when_unset_everywhere():
    assert "temperature" not in _payload({}, temperature=None, prefer_model_temperature=True)


def test_other_callers_keep_runtime_precedence():
    assert _payload({"temperature": 1}, temperature=0.3)["temperature"] == 0.3


def test_fresh_install_config_leaves_temperature_blank():
    conf = LinsightConf()
    _apply_linsight_overrides(conf, yaml.safe_load(SHIPPED)["linsight"])
    assert conf.default_temperature is None


def test_upgrade_keeps_stored_temperature():
    merged, _ = ConfigService.merge_missing_config(SHIPPED, "linsight:\n  default_temperature: 0.1\n")
    assert yaml.safe_load(merged)["linsight"]["default_temperature"] == 0.1
