"""Picker visibility never revokes a retained application reference (AC-49..55)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.assistant import AssistantModelNotConfigError
from bisheng.common.errcode.knowledge import ResourceReferenceInvalidError
from bisheng.dsh.domain.services import model_catalog
from bisheng.llm.application import model_selection
from bisheng.llm.domain.models.llm_server import LLMDao, LLMModel, LLMServer
from bisheng.llm.domain.services.default_reference_extractor import extract_model_default_references
from bisheng.llm.domain.services.llm import LLMService
from bisheng.resource_reference.application.contracts import ReferenceSpec, TargetKey


async def test_runtime_keeps_invisible_selected_model_and_original_billing(monkeypatch):
    from bisheng.api.services.assistant_agent import AssistantAgent

    built = AsyncMock(return_value=object())
    monkeypatch.setattr(LLMService, "get_bisheng_llm", built)
    monkeypatch.setattr(
        LLMService, "aget_assistant_llm_with_meta", AsyncMock(side_effect=AssertionError("retired runtime list"))
    )
    facade = SimpleNamespace(
        assistant=SimpleNamespace(model_name="3", id="assistant-a", name="Example", temperature=0.2),
        invoke_user_id=9,
    )
    await AssistantAgent.init_llm(facade)
    assert built.await_args.kwargs["model_id"] == 3
    assert built.await_args.kwargs["streaming"] is True
    assert built.await_args.kwargs["admin_selected"] is True
    assert built.await_args.kwargs["user_id"] == 9
    assert built.await_args.kwargs["temperature"] == 0.2


@pytest.mark.parametrize("saved_model", [None, "", "legacy/chat-model"])
async def test_runtime_uses_the_source_tenants_daily_default_without_changing_the_assistant(monkeypatch, saved_model):
    from bisheng.api.services.assistant_agent import AssistantAgent
    from bisheng.core.context.tenant import tenant_execution_scope

    default = AsyncMock(return_value=SimpleNamespace(chat_default_model_id="8"))
    built = AsyncMock(return_value=SimpleNamespace(model_id=8))
    monkeypatch.setattr(LLMService, "get_workbench_llm", default)
    monkeypatch.setattr(LLMService, "get_bisheng_llm", built)
    assistant = SimpleNamespace(model_name=saved_model, id="a", name="Example", temperature=0.2, tenant_id=101)
    agent = AssistantAgent(assistant, "", invoke_user_id=7)

    with tenant_execution_scope(101):
        await agent.init_llm()
    default.assert_awaited_once_with(tenant_id=101, login_user=None, session=None, slots=("chat_default_model_id",))
    assert built.await_args.kwargs["model_id"] == agent.llm.model_id == 8
    assert assistant.model_name == saved_model


async def test_missing_default_reports_model_configuration_error(monkeypatch):
    from bisheng.api.services.assistant_agent import AssistantAgent

    monkeypatch.setattr(
        LLMService, "get_workbench_llm", AsyncMock(return_value=SimpleNamespace(chat_default_model_id=None))
    )
    built = AsyncMock()
    monkeypatch.setattr(LLMService, "get_bisheng_llm", built)
    agent = AssistantAgent(SimpleNamespace(model_name="", tenant_id=101), "", invoke_user_id=7)

    with pytest.raises(AssistantModelNotConfigError):
        await agent.init_llm()
    built.assert_not_called()


async def test_cached_assistant_refreshes_its_default_before_rebuilding_tools(monkeypatch):
    from bisheng.api.services.assistant_agent import AssistantAgent

    default = AsyncMock(
        side_effect=[SimpleNamespace(chat_default_model_id="8"), SimpleNamespace(chat_default_model_id="9")]
    )
    monkeypatch.setattr(LLMService, "get_workbench_llm", default)
    built = AsyncMock(side_effect=[SimpleNamespace(model_id=8), SimpleNamespace(model_id=9)])
    monkeypatch.setattr(LLMService, "get_bisheng_llm", built)
    agent = AssistantAgent(
        SimpleNamespace(model_name="", id="a", name="Example", temperature=0.2, tenant_id=101), "", invoke_user_id=7
    )
    monkeypatch.setattr(agent, "_require_current_source", AsyncMock())
    seen_models = []

    async def record_model(_callbacks):
        seen_models.append(agent.llm.model_id)

    monkeypatch.setattr(agent, "init_tools", record_model)
    await agent.init_llm()
    await agent.refresh_knowledge_authorization()
    assert seen_models == [9]


def model_ref(number):
    return ReferenceSpec("model_name", TargetKey("model", str(number)))


def test_retired_assistant_list_does_not_create_real_model_references():
    payload = {"llm_list": [{"model_id": 22}], "auto_llm": {"model_id": 11}}
    refs = extract_model_default_references("assistant_llm", payload)
    assert [(ref.slot_key, ref.target.target_id) for ref in refs] == [("auto_llm.model_id", "11")]
    assert payload["llm_list"] == [{"model_id": 22}]


def test_partial_default_save_preserves_raw_retired_list_and_auto_model():
    import json

    from bisheng.llm.application.model_default import ModelDefaultApplication
    from bisheng.llm.domain.schemas import AssistantLLMConfig

    original = {"llm_list": [{"model_id": 22, "function_call": True}], "auto_llm": {"model_id": 11}}
    own = SimpleNamespace(payload_json=json.dumps(original))
    result = ModelDefaultApplication._config("assistant_llm", AssistantLLMConfig(), own)
    assert result.auto_llm.model_id == 11
    assert result.llm_list == []
    cleared = ModelDefaultApplication._config("assistant_llm", {"auto_llm": None}, own)
    assert cleared.auto_llm is None and cleared.llm_list == []
    assert json.loads(own.payload_json) == original


async def test_default_transaction_keeps_opaque_retired_bytes(monkeypatch):
    import json

    from bisheng.llm.application.model_default import ModelDefaultApplication
    from bisheng.llm.domain.schemas import AssistantLLMConfig

    original = {"llm_list": [{"legacy": "opaque", "model_id": "retired-name"}], "auto_llm": {"model_id": 11}}
    own = SimpleNamespace(payload_json=json.dumps(original))
    repository = SimpleNamespace(
        aget_own=AsyncMock(return_value=own),
        alock_root=AsyncMock(return_value=own),
        aread_slot_models=AsyncMock(return_value={11: SimpleNamespace(online=True, model_type="llm")}),
        aput=AsyncMock(),
    )
    monkeypatch.setattr("bisheng.llm.application.model_default.ModelDefaultRepository", lambda: repository)
    monkeypatch.setattr("bisheng.llm.application.model_default.current_model_default_tenant", lambda: 101)
    monkeypatch.setattr(ModelDefaultApplication, "_authorize", AsyncMock())
    monkeypatch.setattr("bisheng.llm.application.model_default.require_new_models", AsyncMock())
    await ModelDefaultApplication._asave(object(), "assistant_llm", AssistantLLMConfig(), login_user=object())
    written = json.loads(repository.aput.await_args.args[2])
    assert written["llm_list"] == original["llm_list"]
    assert written["auto_llm"]["model_id"] == 11


@pytest.mark.parametrize("key", ["evaluation_llm", "workflow_llm"])
def test_other_default_model_sources_keep_their_model(key):
    assert extract_model_default_references(key, {"model_id": 22}) == (
        ReferenceSpec("model_id", TargetKey("model", "22")),
    )


async def test_empty_editor_catalog_still_preserves_existing_selection(monkeypatch):
    owned = AsyncMock()
    catalog = AsyncMock(return_value=[])
    monkeypatch.setattr(model_selection, "require_new_models", owned)
    monkeypatch.setattr(model_catalog, "visible_workbench_models", catalog)
    await model_selection.require_new_visible_models(object(), (model_ref(3),), user_id=7, old=(model_ref(3),))
    catalog.assert_not_awaited()
    owned.assert_awaited_once()


async def test_active_reselection_rejects_outside_catalog(monkeypatch):
    monkeypatch.setattr(model_selection, "require_new_models", AsyncMock())
    monkeypatch.setattr(model_catalog, "visible_workbench_models", AsyncMock(return_value=[SimpleNamespace(id="1")]))
    with pytest.raises(ResourceReferenceInvalidError):
        await model_selection.require_new_visible_models(object(), (model_ref(3),), user_id=7)


async def test_valid_new_selection_still_checks_tenant_ownership(monkeypatch):
    owned = AsyncMock(side_effect=ResourceReferenceInvalidError(reason="model_selection_unavailable"))
    monkeypatch.setattr(model_selection, "require_new_models", owned)
    monkeypatch.setattr(model_catalog, "visible_workbench_models", AsyncMock(return_value=[SimpleNamespace(id="1")]))
    with pytest.raises(ResourceReferenceInvalidError):
        await model_selection.require_new_visible_models(object(), (model_ref(1),), user_id=7)


async def test_assistant_candidates_use_workbench_order_and_names(monkeypatch, runtime_context):
    servers = [LLMServer(id=1, tenant_id=101, name="Provider", type="openai")]
    models = [
        LLMModel(id=i, tenant_id=101, server_id=1, name=f"raw-{i}", model_name=f"model-{i}", model_type="llm")
        for i in (1, 2)
    ]
    catalog = [SimpleNamespace(id=str(i), provider_id="1", displayName=f"Label {i}") for i in (2, 1)]
    monkeypatch.setattr(model_catalog, "visible_workbench_models", AsyncMock(return_value=catalog))
    monkeypatch.setattr(
        LLMService, "aget_available_default", AsyncMock(side_effect=AssertionError("retired list read"))
    )
    monkeypatch.setattr(LLMService, "acollect_visible_servers", AsyncMock(return_value=servers))
    monkeypatch.setattr(LLMDao, "aget_model_by_ids", AsyncMock(return_value=models))
    rows = await LLMService.get_assistant_llm_list(None, SimpleNamespace(user_id=7))
    flat = [m for server in rows for m in server.models]
    assert [m.id for m in flat] == [2, 1]
    assert [m.name for m in flat] == ["Label 2", "Label 1"]
