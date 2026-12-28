"""Memory consolidation model in the system model settings, workbench section (AC-106)."""

import inspect
import json
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from bisheng.api.v1.schemas import WorkstationConfig
from bisheng.common.errcode.memory import MemoryNoModelError
from bisheng.llm.domain.schemas import WorkbenchModelConfig, WSModel
from bisheng.llm.domain.services.default_reference_extractor import (
    WORKBENCH_MODEL_OBJECTS,
    extract_model_default_references,
)
from bisheng.memory.domain.services import consolidation_model
from bisheng.memory.domain.services.consolidation_prompt import CHAT_INSTRUCTIONS, custom_instructions


def test_ac106_memory_llm_saved_and_read_back():
    """AC-106: memory_llm survives the JSON persistence of the workbench model settings."""
    payload = json.dumps(WorkbenchModelConfig(memory_llm=WSModel(id="42")).model_dump(mode="json"))
    assert WorkbenchModelConfig(**json.loads(payload)).memory_llm.id == "42"
    assert WorkbenchModelConfig(**json.loads("{}")).memory_llm is None


def test_ac106_only_tenant_admin_can_update():
    """AC-106: saved through the existing workbench model endpoint guarded by the tenant-admin dependency."""
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.llm.api import router as llm_router

    dep = inspect.signature(llm_router.update_workbench_llm).parameters["login_user"].default
    assert dep.dependency == UserPayload.get_tenant_admin_user


def test_workstation_config_has_no_memory_field():
    """The setting moved to the system model settings; the workbench (daily chat) config has none."""
    assert [name for name in WorkstationConfig.model_fields if "memory" in name.lower()] == []


def test_memory_llm_is_a_checked_model_reference():
    """memory_llm is a model reference slot of the workbench defaults, like the other single-model fields.

    3.1 checks system-model defaults through the reference bindings: every saved
    slot is extracted and its target model verified, so an inaccessible model
    cannot be saved or read back.
    """
    assert "memory_llm" in WORKBENCH_MODEL_OBJECTS
    cfg = WorkbenchModelConfig(memory_llm=WSModel(id="5"), chat_title_llm=WSModel(id="6"))
    refs = {(ref.slot_key, ref.target.target_id) for ref in extract_model_default_references("linsight_llm", cfg)}
    assert {("memory_llm.id", "5"), ("chat_title_llm.id", "6")} <= refs


def _cfg(memory_llm=None, models=None):
    return WorkbenchModelConfig(memory_llm=WSModel(id=memory_llm) if memory_llm else None, models=models)


@pytest.mark.parametrize(
    "cfg,expected",
    [
        (_cfg("7", [WSModel(id="3")]), 7),
        (_cfg(None, [WSModel(id="3"), WSModel(id="4")]), 3),
    ],
)
async def test_ac106_resolve_model(monkeypatch, cfg, expected):
    """AC-106: the configured model first, otherwise the first daily-chat model."""
    monkeypatch.setattr(consolidation_model.LLMService, "get_workbench_llm", AsyncMock(return_value=cfg))
    assert await consolidation_model.resolve_memory_model_id() == expected


@pytest.mark.parametrize("cfg", [_cfg(None, []), _cfg(None, None), None])
async def test_ac106_no_model_available(monkeypatch, cfg):
    monkeypatch.setattr(consolidation_model.LLMService, "get_workbench_llm", AsyncMock(return_value=cfg))
    with pytest.raises(MemoryNoModelError):
        await consolidation_model.resolve_memory_model_id()


async def test_ac106_child_tenant_inherits_root_value(monkeypatch):
    """A child tenant without its own row gets the root value through the settings inheritance.

    3.1 resolves system-model defaults generically per key (Root row when the
    child has none and Root shares defaults; covered for every key in
    test/knowledge_unification/test_llm_default_repository.py). What is
    memory-specific: consolidation picks memory_llm from the inherited workbench
    payload. Whether the child may use the Root-owned model is decided by the real
    Root sharing check (F025), not by a memory-specific shortcut.
    """
    root_value = '{"memory_llm":{"id":"9"}}'
    inherited = WorkbenchModelConfig.model_validate_json(root_value)
    monkeypatch.setattr(consolidation_model.LLMService, "get_workbench_llm", AsyncMock(return_value=inherited))
    assert await consolidation_model.resolve_memory_model_id() == 9


# v3.2.0-beta2 F023: admin-edited conversation prompt.


def test_f023_blank_or_default_prompt_is_not_custom():
    """F023 AC-03: blank text and the built-in prompt both mean "not customised"."""
    for text in (None, "", " \n ", CHAT_INSTRUCTIONS, CHAT_INSTRUCTIONS.strip().replace("\n", "\r\n")):
        assert custom_instructions(text) is None
    assert custom_instructions(" 记录业务术语 \n") == "记录业务术语"


def test_f023_prompt_length_limit():
    """F023 AC-04."""
    assert WorkbenchModelConfig(memory_prompt="长" * 10000).memory_prompt
    with pytest.raises(ValidationError):
        WorkbenchModelConfig(memory_prompt="长" * 10001)


async def test_f023_resolve_prompt(monkeypatch):
    """F023 AC-08: read from the same (inherited) workbench settings as the model."""
    for cfg, expected in (
        (WorkbenchModelConfig.model_validate_json('{"memory_prompt":"记录业务术语"}'), "记录业务术语"),
        (WorkbenchModelConfig(), None),
        (None, None),
    ):
        monkeypatch.setattr(consolidation_model.LLMService, "get_workbench_llm", AsyncMock(return_value=cfg))
        assert await consolidation_model.resolve_memory_prompt() == expected


async def test_f023_prompt_is_hidden_from_ordinary_users(monkeypatch):
    """F023 AC-09: the projection served to every user drops the prompt and leaves the stored config alone."""
    from bisheng.dsh.domain.services import model_catalog

    monkeypatch.setattr(model_catalog, "user_workbench_models", AsyncMock(return_value=[]))
    stored = WorkbenchModelConfig(memory_prompt="内部规则")
    assert (await model_catalog.project_workbench_config(stored, 1)).memory_prompt is None
    assert stored.memory_prompt == "内部规则"


async def test_f023_settings_api_reads_default_and_normalises_on_save(monkeypatch):
    """F023 AC-01, AC-03: administrators get the built-in prompt; saving it back stores None."""
    from types import SimpleNamespace

    from bisheng.llm.api import router

    user = SimpleNamespace(user_id=1)
    stored = WorkbenchModelConfig(memory_prompt="自定义")
    monkeypatch.setattr(router, "_resolve_write_target", lambda _user: 1)
    monkeypatch.setattr(router, "_assert_can_write_system_config", AsyncMock())
    monkeypatch.setattr(
        router,
        "_read_default_metadata",
        AsyncMock(side_effect=[(stored, False, False), (SimpleNamespace(auto_llm=None), False, False)]),
    )
    data = (await router.get_workbench_settings(login_user=user)).data["data"]
    assert (data["memory_prompt"], data["default_memory_prompt"]) == ("自定义", CHAT_INSTRUCTIONS)

    save = AsyncMock()
    monkeypatch.setattr(router, "_read_before_snapshot", AsyncMock(return_value=None))
    monkeypatch.setattr(router, "_audit_system_config_update", AsyncMock())
    monkeypatch.setattr(router.LLMService, "update_workbench_llm", save)
    for sent, kept in ((CHAT_INSTRUCTIONS, None), ("新规则", "新规则")):
        await router.update_workbench_llm(
            None, login_user=user, config_obj=router.WorkbenchSettingsUpdate(memory_prompt=sent)
        )
        assert save.await_args.args[1].memory_prompt == kept
