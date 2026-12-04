import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from bisheng.dsh.domain.schemas.contracts import DshTokenUsage
from bisheng.dsh.domain.schemas.pricing import CreditSettingState
from bisheng.dsh.domain.services import chat_credits
from bisheng.dsh.domain.services.pricing import build_snapshot
from test.dsh.pricing_fixtures import LEGACY_EQUIVALENT_PRICING


@pytest.fixture
def accounting(monkeypatch):
    execution = SimpleNamespace(usage=DshTokenUsage(), provider_request_id=None)
    state = (None, None, execution)
    start = AsyncMock(return_value=state)
    finish = AsyncMock()
    monkeypatch.setattr(chat_credits, "governed", lambda model: True)
    monkeypatch.setattr(chat_credits, "start", start)
    monkeypatch.setattr(chat_credits, "finish", finish)
    return start, finish, execution


async def test_normal_generation_settles_once_with_exact_usage(accounting):
    start, finish, execution = accounting

    @chat_credits.account_async
    async def generate(model):
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="ok",
                        usage_metadata={
                            "input_tokens": 12,
                            "output_tokens": 7,
                            "total_tokens": 19,
                        },
                    )
                )
            ]
        )

    await generate(object())
    start.assert_awaited_once()
    finish.assert_awaited_once()
    assert finish.await_args.args[1] is True
    assert execution.usage.total_tokens == 19


async def test_stream_consumes_final_usage_and_closes_on_cancel(accounting):
    _start, finish, execution = accounting
    closed = []

    @chat_credits.account_async_stream
    async def stream(model):
        try:
            yield ChatGenerationChunk(message=AIMessageChunk(content="first"))
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    usage_metadata={
                        "input_tokens": 12,
                        "output_tokens": 7,
                        "total_tokens": 19,
                    },
                )
            )
        finally:
            closed.append(True)

    assert len([part async for part in stream(object())]) == 2
    assert execution.usage.total_tokens == 19
    finish.assert_awaited_once()
    finish.reset_mock()
    iterator = stream(object())
    await anext(iterator)
    await iterator.aclose()
    assert len(closed) == 2
    finish.assert_awaited_once()
    assert finish.await_args.args[1] is False


async def test_upstream_failure_is_settled_and_admission_failure_skips_provider(accounting):
    start, finish, execution = accounting
    calls = []

    @chat_credits.account_async
    async def generate(model):
        calls.append(True)
        raise RuntimeError("provider failed")

    with pytest.raises(RuntimeError, match="provider failed"):
        await generate(object())
    assert execution.usage.total_tokens is None
    finish.assert_awaited_once()
    start.side_effect = ValueError("quota exhausted")
    finish.reset_mock()
    with pytest.raises(ValueError, match="quota exhausted"):
        await generate(object())
    assert calls == [True]
    finish.assert_not_awaited()


def test_streaming_usage_accumulates_input_and_output_chunks():
    from bisheng.dsh.infrastructure.chat_adapter import accumulate_usage

    first = AIMessageChunk(content="", usage_metadata={"input_tokens": 120, "output_tokens": 0, "total_tokens": 120})
    last = AIMessageChunk(content="", usage_metadata={"input_tokens": 0, "output_tokens": 19, "total_tokens": 19})
    usage = accumulate_usage(accumulate_usage(DshTokenUsage(), first), last)
    assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (120, 19, 139)


@pytest.mark.parametrize("requested_id", ["7", 7])
async def test_chat_admission_uses_loaded_model_id(monkeypatch, requested_id):
    from bisheng.common.services.config_service import settings
    from bisheng.core.context import tenant
    from bisheng.dsh import runtime
    from bisheng.dsh.domain.repositories.identities import CurrentIdentityRecords

    monkeypatch.setattr(tenant, "get_current_tenant_id", lambda: 1)
    monkeypatch.setattr(
        CurrentIdentityRecords,
        "get",
        AsyncMock(return_value=SimpleNamespace(active=True, tenant_active=True, natural_person=True)),
    )
    monkeypatch.setattr(
        runtime,
        "read_policy",
        AsyncMock(
            return_value=SimpleNamespace(
                allowed_model_ids=[7],
                rows=[SimpleNamespace(model_id=7, credit_rate=125)],
                version=1,
                quota_epoch=1,
                monthly_token_limit=1_000_000,
            )
        ),
    )
    admission = AsyncMock(side_effect=lambda event, **kwargs: event)
    service = SimpleNamespace(
        activate=AsyncMock(),
        usage=SimpleNamespace(check_and_start=admission),
        model=object(),
    )
    monkeypatch.setattr(runtime, "get_model_runtime", AsyncMock(return_value=service))
    pricing_reader = AsyncMock(return_value=LEGACY_EQUIVALENT_PRICING)
    monkeypatch.setattr(runtime, "read_model_pricing", pricing_reader)
    monkeypatch.setattr(runtime, "read_credit_setting", AsyncMock(return_value=CreditSettingState()))
    # Replace the immutable nested fixture without revalidating unrelated runtime settings.
    monkeypatch.setitem(settings.__dict__, "dsh", settings.dsh.model_copy(update={"billing_timezone": "Asia/Shanghai"}))
    _, event, _ = await chat_credits.start(
        SimpleNamespace(user_id=2, model_id=requested_id, model_info=SimpleNamespace(id=7)),
    )
    assert event.model_id == 7
    # F016: the legacy multiplier no longer applies; prices come from the uncached read of model 7.
    assert event.credit_rate == 100
    pricing_reader.assert_awaited_once_with(7)
    assert event.pricing == build_snapshot(LEGACY_EQUIVALENT_PRICING, CreditSettingState())
    admission.assert_awaited_once()
    assert admission.await_args.kwargs["mode"] == ""


@pytest.mark.parametrize(
    "succeeded,known,status", [(True, True, "SUCCEEDED"), (False, True, "FAILED"), (False, False, "USAGE_UNKNOWN")]
)
async def test_chat_finishes_through_real_shared_settlement(succeeded, known, status):
    from datetime import UTC, datetime

    from bisheng.dsh.domain.schemas.usage import UsageEvent
    from bisheng.dsh.domain.services.model import DshModelService

    now = datetime(2026, 10, 22, tzinfo=UTC)
    event = UsageEvent(
        request_id="chat-ledger",
        tenant_id=1,
        user_id=2,
        session_id="chat",
        model_id=7,
        credit_rate=125,
        usage_month="2026-10",
        billing_timezone="Asia/Shanghai",
        policy_version=1,
        event_version=1,
        quota_epoch=1,
        status="RUNNING",
        started_at=now,
    )
    ledger = SimpleNamespace(record_usage=AsyncMock())
    service = DshModelService(
        policy_reader=None, model_loader=None, llm_builder=None, capabilities_for=None, usage=ledger, now=lambda: now
    )
    execution = SimpleNamespace(
        usage=DshTokenUsage(input_tokens=12, output_tokens=7, total_tokens=19) if known else DshTokenUsage(),
        provider_request_id="provider-request",
    )
    await chat_credits.finish((service, event, execution), succeeded)
    ledger.record_usage.assert_awaited_once()
    terminal, version = ledger.record_usage.await_args.args
    assert terminal.status == status
    assert terminal.billed_tokens == (24 if known else None)
    assert terminal.provider_request_id == "provider-request"
    assert terminal.error_code == (None if succeeded else "chat_call_interrupted")
    assert version == 1


async def test_round_admission_probes_once_then_calls_skip_the_limit(monkeypatch):
    modes = []

    async def start(model, *, mode=""):
        modes.append(mode)
        return (None, None, SimpleNamespace(usage=DshTokenUsage(), provider_request_id=None))

    monkeypatch.setattr(chat_credits, "governed", lambda model: True)
    monkeypatch.setattr(chat_credits, "start", start)
    monkeypatch.setattr(chat_credits, "finish", AsyncMock())

    @chat_credits.account_async
    async def generate(model):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

    async def round_():
        await chat_credits.admit_round(object())
        await generate(object())
        await generate(object())

    # A worker runs each round in its own task, so the flag stays inside that round.
    await asyncio.create_task(round_())
    # Outside the round context a call is admitted with the limit check again.
    await generate(object())
    assert modes == ["probe", "unmetered", "unmetered", ""]


async def test_round_admission_failure_propagates_and_is_noop_when_ungoverned(monkeypatch):
    from bisheng.common.errcode.dsh import DshMonthlyTokenLimitExceededError

    start = AsyncMock(side_effect=DshMonthlyTokenLimitExceededError())
    monkeypatch.setattr(chat_credits, "start", start)
    monkeypatch.setattr(chat_credits, "governed", lambda model: False)
    await chat_credits.admit_round(object())
    start.assert_not_awaited()
    monkeypatch.setattr(chat_credits, "governed", lambda model: True)
    with pytest.raises(DshMonthlyTokenLimitExceededError):
        await chat_credits.admit_round(object())
    assert chat_credits._round_admitted.get() is False


@pytest.fixture(autouse=True)
def ordinary_model_operator(monkeypatch):
    from bisheng.dsh.domain.services import model_access

    monkeypatch.setattr(model_access, "require_model_operator", AsyncMock(return_value=False))


async def test_global_super_preview_settles_paid_usage_in_application_tenant(monkeypatch):
    from datetime import UTC, datetime

    from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
    from bisheng.common.services.config_service import settings
    from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
    from bisheng.dsh import runtime
    from bisheng.dsh.domain.schemas.model_policy import DshPolicySnapshot
    from bisheng.dsh.domain.services.model import DshModelService
    from bisheng.llm.domain.services.llm import LLMService

    monkeypatch.setattr(settings.credit_billing, "enabled", True)
    monkeypatch.setattr("bisheng.dsh.domain.services.model_access.require_model_operator", AsyncMock(return_value=True))
    monkeypatch.setattr(LLMService, "get_dsh_model_catalog_snapshots", AsyncMock(return_value={7: object()}))
    policy = DshPolicySnapshot(tenant_id=69, user_id=3, rows=[], shared_token_limit=0)
    ledger_policy = AsyncMock(return_value=policy)
    monkeypatch.setattr(runtime, "read_ledger_policy", ledger_policy)
    monkeypatch.setattr(runtime, "read_model_pricing", AsyncMock(return_value=LEGACY_EQUIVALENT_PRICING))
    monkeypatch.setattr(runtime, "read_credit_setting", AsyncMock(return_value=CreditSettingState()))
    usage = SimpleNamespace(
        check_and_start=AsyncMock(side_effect=lambda event, **kwargs: event), record_usage=AsyncMock()
    )
    settlement = DshModelService(
        policy_reader=None,
        model_loader=None,
        llm_builder=None,
        capabilities_for=None,
        usage=usage,
        now=lambda: datetime.now(UTC),
    )
    monkeypatch.setattr(
        chat_credits, "get_billing_runtime", AsyncMock(return_value=SimpleNamespace(model=settlement, usage=usage))
    )
    model = SimpleNamespace(user_id=3, model_info=SimpleNamespace(id=7), app_type=ApplicationTypeEnum.MODEL_GATEWAY)

    with (
        tenant_execution_scope(69),
        chat_credits.billing_context(source_type="hosted_app", source_id="child-application", open_api_unbilled=False),
    ):
        assert chat_credits.governed(model)
        state = await chat_credits.start(model)
        chat_credits.observe(
            state[2],
            AIMessage(content="ok", usage_metadata={"input_tokens": 500, "output_tokens": 6, "total_tokens": 506}),
        )
        await chat_credits.finish(state, True)
        assert get_current_tenant_id() == 69

    ledger_policy.assert_awaited_once_with(3)
    assert usage.check_and_start.await_args.kwargs["mode"] == "unmetered"
    usage.record_usage.assert_awaited_once()
    event = usage.record_usage.await_args.args[0]
    assert (event.tenant_id, event.user_id) == (69, 3)
    assert (event.source_type, event.source_id) == ("hosted_app", "child-application")
    assert event.status == "SUCCEEDED" and event.total_tokens == 506
    assert event.billed_tokens == 506
