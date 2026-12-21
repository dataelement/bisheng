"""Optimization, model calls and billing remain natively async on one request loop."""

import asyncio
import json
import threading
from contextvars import ContextVar
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from bisheng.api.services import assistant as module
from bisheng.api.services.assistant_agent import AssistantAgent
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.errcode.dsh import DshMonthlyTokenLimitExceededError
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import get_current_tenant_id, management_tenant_scope, tenant_execution_scope
from bisheng.database.models.flow import Flow, FlowStatus, FlowType
from bisheng.dsh import runtime
from bisheng.dsh.domain.repositories.identities import CurrentIdentityRecords
from bisheng.dsh.domain.schemas.pricing import CreditSettingState
from bisheng.dsh.domain.services import chat_credits
from bisheng.dsh.domain.services.model import DshModelService
from bisheng.dsh.infrastructure.quota_redis import QuotaRejected
from test.dsh.pricing_fixtures import LEGACY_EQUIVALENT_PRICING

_phase = ContextVar("optimization_test_phase", default="prompt")


@pytest.fixture
async def optimization(monkeypatch):
    request_loop = asyncio.get_running_loop()
    request_thread = threading.get_ident()
    observed = SimpleNamespace(
        identities=[], admissions=[], settlements=[], providers=[], reject=None, administrator=False
    )
    assistant = SimpleNamespace(id="assistant", name="Assistant", user_id=191, prompt="original")
    model = SimpleNamespace(
        user_id=191,
        model_info=SimpleNamespace(id=933),
        app_type=ApplicationTypeEnum.ASSISTANT,
        app_id=assistant.id,
        admin_selected=True,
    )

    async def pooled_read():
        # An aiomysql connection awaits a Future owned by the loop that opened it.
        future = request_loop.create_future()

        def complete():
            if not future.done():
                future.set_result(None)

        request_loop.call_soon_threadsafe(request_loop.call_later, 0.01, complete)
        await future
        assert get_current_tenant_id() == 69

    async def identity(_self, tenant_id, user_id):
        await pooled_read()
        assert (tenant_id, user_id) == ("69", "191")
        observed.identities.append((_phase.get(), asyncio.get_running_loop()))
        return SimpleNamespace(active=True, tenant_active=True, natural_person=True)

    async def admit(event, *, monthly_token_limit, mode):
        await pooled_read()
        assert event.tenant_id == 69 and event.user_id == 191 and event.model_id == 933
        assert monthly_token_limit == 1000 and mode == ("unmetered" if observed.administrator else "")
        if observed.reject == _phase.get():
            raise QuotaRejected("quota_exceeded")
        observed.admissions.append(event)
        return event

    async def record(event, expected_version):
        await pooled_read()
        assert expected_version == 1
        observed.settlements.append(event)

    ledger = SimpleNamespace(record_usage=record)
    service = DshModelService(
        policy_reader=None,
        model_loader=None,
        llm_builder=None,
        capabilities_for=None,
        usage=ledger,
        now=lambda: datetime.now(UTC),
    )
    billing_runtime = SimpleNamespace(model=service, usage=SimpleNamespace(check_and_start=admit))
    monkeypatch.setattr(settings.credit_billing, "enabled", True)
    monkeypatch.setattr(
        "bisheng.utils.http_middleware._check_is_global_super",
        AsyncMock(side_effect=lambda *_args, **_kwargs: observed.administrator),
    )
    monkeypatch.setattr(CurrentIdentityRecords, "get", identity)
    monkeypatch.setattr(CurrentIdentityRecords, "get_model_administrator", identity)
    monkeypatch.setattr(
        "bisheng.llm.domain.services.LLMService.get_dsh_model_catalog_snapshots",
        AsyncMock(return_value={933: object()}),
    )
    policy = SimpleNamespace(allowed_model_ids=(933,), monthly_token_limit=1000, version=1, quota_epoch=1)
    monkeypatch.setattr(
        runtime,
        "read_policy",
        AsyncMock(return_value=policy),
    )
    monkeypatch.setattr(runtime, "read_ledger_policy", AsyncMock(return_value=policy))
    monkeypatch.setattr(runtime, "read_model_pricing", AsyncMock(return_value=LEGACY_EQUIVALENT_PRICING))
    monkeypatch.setattr(runtime, "read_credit_setting", AsyncMock(return_value=CreditSettingState()))
    monkeypatch.setattr(chat_credits, "get_billing_runtime", AsyncMock(return_value=billing_runtime))

    def result():
        return ChatGenerationChunk(
            message=AIMessageChunk(
                content="optimized", usage_metadata={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5}
            )
        )

    @chat_credits.account_async_stream
    async def prompt_call(_model):
        observed.providers.append("prompt")
        yield result()

    @chat_credits.account_async
    async def completion_call(_model, content):
        assert threading.get_ident() == request_thread
        assert asyncio.get_running_loop() is request_loop
        observed.providers.append(_phase.get())
        return ChatResult(
            generations=[
                ChatGeneration(message=AIMessage(content=content, usage_metadata=result().message.usage_metadata))
            ]
        )

    class AsyncOnlyModel(BaseChatModel):
        @property
        def _llm_type(self):
            return "async-only-test"

        def _generate(self, *_args, **_kwargs):
            raise AssertionError("Optimization must never use synchronous model generation")

        async def _astream(self, *_args, **_kwargs):
            async for chunk in prompt_call(model):
                yield chunk

        async def _agenerate(self, messages, *_args, **_kwargs):
            rendered = "\n".join(str(message.content) for message in messages)
            if "NativeToolCandidate" in rendered:
                phase, output = "tool", ["NativeToolCandidate"]
            elif "NativeFlowCandidate" in rendered:
                phase, output = "flow", ["NativeFlowCandidate"]
            else:
                phase, output = "guide", [{"开场白": "Welcome", "问题": ["Question"]}]
            token = _phase.set(phase)
            try:
                return await completion_call(model, json.dumps(output, ensure_ascii=False))
            finally:
                _phase.reset(token)

    class Agent(AssistantAgent):
        def __init__(self, selected_assistant, *_args, **_kwargs):
            self.assistant = selected_assistant
            self.llm = AsyncOnlyModel()

        async def init_auto_update_llm(self):
            return None

    tool = SimpleNamespace(
        name="NativeToolCandidate", desc="Description", model_dump=lambda: {"id": 1, "name": "NativeToolCandidate"}
    )
    flow = Flow(
        id="flow",
        name="NativeFlowCandidate",
        tenant_id=69,
        flow_type=FlowType.WORKFLOW.value,
        status=FlowStatus.ONLINE.value,
    )
    monkeypatch.setattr(module, "AssistantAgent", Agent)
    monkeypatch.setattr(module.AssistantDao, "aget_one_assistant", AsyncMock(return_value=assistant))
    monkeypatch.setattr(module.AssistantService, "check_update_permission_async", AsyncMock())
    monkeypatch.setattr(
        module.SavedToolRepository,
        "list_for_assistant",
        AsyncMock(side_effect=lambda _user, page, _size: [tool] if page == 1 else []),
    )
    monkeypatch.setattr(module.FlowDao, "aget_all_apps", AsyncMock(return_value=([{"id": "flow"}], False)))
    monkeypatch.setattr(module.FlowDao, "aget_flow_by_ids", AsyncMock(return_value=[flow]))
    monkeypatch.setattr(module, "batch_check_business_actions", AsyncMock(return_value={"flow": {"visible"}}))
    yield observed, request_loop


@pytest.mark.parametrize("administrator", [False, True])
async def test_all_optimization_stages_keep_billing_on_the_request_loop(optimization, administrator):
    observed, request_loop = optimization
    observed.administrator = administrator
    with tenant_execution_scope(1), management_tenant_scope(69):
        events = [
            json.loads(frame.split("data:", 1)[1])
            async for frame in module.AssistantService.auto_update_stream(
                "assistant", "original", SimpleNamespace(user_id=191)
            )
        ]
        assert get_current_tenant_id() == 69
    assert "".join(event["message"] for event in events if event["type"] == "prompt") == "optimized"
    assert [event["type"] for event in events if event["type"] != "prompt"] == [
        "end",
        "guide_word",
        "end",
        "guide_question",
        "end",
        "tool_list",
        "end",
        "flow_list",
    ]
    assert events[-1]["message"][0]["id"] == "flow"
    assert observed.providers == ["prompt", "guide", "tool", "flow"]
    assert [phase for phase, _loop in observed.identities] == observed.providers
    assert all(loop is request_loop for _phase_name, loop in observed.identities)
    assert len(observed.admissions) == len(observed.settlements) == 4
    assert len({event.request_id for event in observed.settlements}) == 4
    assert all(event.status == "SUCCEEDED" and event.total_tokens == 5 for event in observed.settlements)
    assert all(event.tenant_id == 69 and event.source_type == "assistant" for event in observed.settlements)


@pytest.mark.parametrize("rejected_phase", ["guide", "tool", "flow"])
async def test_optimization_still_refuses_quota_failure_before_model_call(optimization, rejected_phase):
    observed, _request_loop = optimization
    observed.reject = rejected_phase
    with tenant_execution_scope(1), management_tenant_scope(69):
        with pytest.raises(DshMonthlyTokenLimitExceededError):
            async for _ in module.AssistantService.auto_update_stream(
                "assistant", "original", SimpleNamespace(user_id=191)
            ):
                pass
        assert get_current_tenant_id() == 69
    completed = ["prompt", "guide", "tool", "flow"][: ["prompt", "guide", "tool", "flow"].index(rejected_phase)]
    assert observed.providers == completed
    assert len(observed.admissions) == len(observed.settlements) == len(completed)
