"""Regression tests for truly unlimited accounts, missing visibility rows, and switched-tenant members."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlmodel import select

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.errcode.dsh import DshQuotaUnavailableError
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id, set_current_tenant_id
from bisheng.database.models.group import Group
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.database.models.user_group import UserGroup
from bisheng.dsh.domain.models.model_call import DshModelCall
from bisheng.dsh.domain.models.monthly_usage import DshMonthlyUsage
from bisheng.dsh.domain.models.tool_call import DshToolCall
from bisheng.dsh.domain.models.unified_policy import CreditRule, ModelVisibility, PersonalLedgerState
from bisheng.dsh.domain.models.user_policy import DshUserPolicy
from bisheng.dsh.domain.repositories.subject_policy import DshSubjectPolicyRepository
from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository
from bisheng.dsh.domain.schemas.chat import ChatCapabilities, DshChatRequest
from bisheng.dsh.domain.schemas.pricing import CreditSettingState
from bisheng.dsh.domain.schemas.unified_policy import UNLIMITED_TOKEN_LIMIT
from bisheng.dsh.domain.services import chat_credits, tool_billing
from bisheng.dsh.domain.services.access import DshPrincipal
from bisheng.dsh.domain.services.model import DshModelService
from bisheng.dsh.infrastructure.quota_redis import QuotaRejected
from bisheng.dsh.runtime import ModelRuntime
from bisheng.user.domain.models.user import User
from test.dsh.pricing_fixtures import LEGACY_EQUIVALENT_PRICING, PRICED_CONFIG
from test.fixtures.managed_tenant import managed_db as managed_db  # noqa: F401


@pytest.fixture
async def unlimited_db(managed_db, monkeypatch):  # noqa: F811
    from bisheng.core import database

    await managed_db.create(
        Tenant,
        User,
        UserTenant,
        DshUserPolicy,
        ModelVisibility,
        CreditRule,
        PersonalLedgerState,
        DshModelCall,
        DshToolCall,
        DshMonthlyUsage,
        Group,
        UserGroup,
    )
    monkeypatch.setattr(database, "get_sync_db_session", managed_db.sync_sessions)
    monkeypatch.setattr(DshSubjectPolicyRepository, "_department_ancestor_ids", lambda self, uid, deps: [])

    with bypass_tenant_filter(), managed_db.sync_sessions() as session, session.begin():
        session.add_all(
            [Tenant(id=1, tenant_code="root", tenant_name="Root"), Tenant(id=69, tenant_code="t69", tenant_name="T69")]
        )
        session.add(User(user_id=840, user_name="tenant69_admin", password="x"))
        session.add(User(user_id=78, user_name="outsider", password="x"))
        # 840 主部门在租户 1（is_active=1），通过切换/管理员加入租户 69（is_active=None）
        session.add(UserTenant(id=1, tenant_id=1, user_id=840, is_active=1, status="active"))
        session.add(UserTenant(id=2, tenant_id=69, user_id=840, is_active=None, status="active"))
        session.add(UserTenant(id=3, tenant_id=1, user_id=78, is_active=1, status="active"))
    return managed_db


def test_missing_visibility_row_and_switched_tenant_accounting_policy(unlimited_db):
    with unlimited_db.sync_sessions() as session, session.begin():
        token = set_current_tenant_id(69)
        try:
            # 102 显式限制仅白名单可见，101 未在 dsh_model_visibility 建行
            session.add(ModelVisibility(tenant_id=69, model_id=102, everyone=False, subjects=[], updated_by=840))
            session.flush()

            repo = UnifiedPolicyRepository(session)
            snapshot = repo.effective(840, model_ids=[101, 102])
            assert snapshot.shared_token_limit == UNLIMITED_TOKEN_LIMIT
            assert snapshot.allowed_model_ids == [101]
            assert snapshot.rows[0].quota_sync_state == "READY"

            switched_policy = repo.accounting_policy(840)
            assert switched_policy.shared_token_limit == UNLIMITED_TOKEN_LIMIT

            # 非租户 69 成员仍按跨租户账本策略处理（无个人额度授权）
            outsider_policy = repo.accounting_policy(78)
            assert outsider_policy.shared_token_limit == 0
        finally:
            current_tenant_id.reset(token)


async def test_unlimited_chat_credits_bypasses_backpressure_and_records_sql(unlimited_db, monkeypatch):
    from bisheng.dsh import runtime

    policy = SimpleNamespace(
        allowed_model_ids=[101],
        rows=[SimpleNamespace(model_id=101, credit_rate=100, version=1, quota_sync_state="READY")],
        version=1,
        quota_epoch=1,
        monthly_token_limit=UNLIMITED_TOKEN_LIMIT,
    )
    monkeypatch.setattr(
        "bisheng.dsh.domain.services.model_access.require_model_operator",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(runtime, "read_policy", AsyncMock(return_value=policy))
    monkeypatch.setattr(runtime, "read_model_pricing", AsyncMock(return_value=dict(LEGACY_EQUIVALENT_PRICING)))
    monkeypatch.setattr(runtime, "read_credit_setting", AsyncMock(return_value=CreditSettingState()))

    admit = AsyncMock(side_effect=QuotaRejected("projection_backpressure"))
    service_model = DshModelService(
        policy_reader=AsyncMock(return_value=policy),
        model_loader=AsyncMock(),
        llm_builder=lambda *a: None,
        capabilities_for=lambda *a: ChatCapabilities(),
        usage=SimpleNamespace(check_and_start=admit, record_usage=AsyncMock(), get_request=AsyncMock()),
        now=lambda: datetime(2026, 11, 30, tzinfo=UTC),
    )
    monkeypatch.setattr(
        runtime,
        "get_model_runtime",
        AsyncMock(return_value=SimpleNamespace(activate=AsyncMock(), usage=service_model.usage, model=service_model)),
    )

    model = SimpleNamespace(
        user_id=840,
        app_type=ApplicationTypeEnum.DAILY_CHAT,
        app_id="chat-69",
        model_info=SimpleNamespace(id=101),
    )

    token = set_current_tenant_id(69)
    try:
        # 1) round probe 在不限额时跳过 Redis 背压检查
        await chat_credits.admit_round(model)
        assert admit.await_count == 0

        # 2) start 遇到 projection_backpressure 降级放行，finish 直写 SQL 正常记账
        state = await chat_credits.start(model)
        assert admit.await_args.kwargs["mode"] == "unmetered"
        _, event, execution = state
        assert execution.unlimited is True
        assert execution.admitted_in_redis is False

        chat_credits.observe(
            execution,
            ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="ok",
                            usage_metadata={"input_tokens": 12, "output_tokens": 8, "total_tokens": 20},
                        )
                    )
                ]
            ),
        )
        await chat_credits.finish(state, True)
    finally:
        current_tenant_id.reset(token)

    with bypass_tenant_filter(), unlimited_db.sync_sessions() as session:
        call = session.get(DshModelCall, event.request_id)
        monthly = session.scalar(
            select(DshMonthlyUsage).where(DshMonthlyUsage.tenant_id == 69, DshMonthlyUsage.user_id == 840)
        )
        assert call is not None and call.status == "SUCCEEDED" and call.total_tokens == 20 and call.billed_tokens > 0
        assert monthly is not None and monthly.usage_type == "MODEL" and monthly.used_tokens == call.billed_tokens


async def test_unlimited_model_runtime_survives_redis_failure_while_limited_rejects(unlimited_db):
    llm = SimpleNamespace(
        ainvoke=AsyncMock(
            return_value=AIMessage(
                content="hi",
                usage_metadata={"input_tokens": 6, "output_tokens": 4, "total_tokens": 10},
                response_metadata={"finish_reason": "stop"},
            )
        )
    )
    unlimited_policy = SimpleNamespace(
        version=1,
        quota_epoch=1,
        quota_sync_state="READY",
        allowed_model_ids=[101],
        rows=[
            SimpleNamespace(
                model_id=101,
                version=1,
                quota_sync_state="PENDING",
                credit_rate=100,
                monthly_token_limit=UNLIMITED_TOKEN_LIMIT,
            )
        ],
        monthly_token_limit=UNLIMITED_TOKEN_LIMIT,
    )
    limited_policy = SimpleNamespace(
        version=1,
        quota_epoch=1,
        quota_sync_state="READY",
        allowed_model_ids=[101],
        rows=[
            SimpleNamespace(model_id=101, version=1, quota_sync_state="READY", credit_rate=100, monthly_token_limit=100)
        ],
        monthly_token_limit=100,
    )
    state = {"policy": unlimited_policy}
    service = DshModelService(
        policy_reader=AsyncMock(side_effect=lambda _uid: state["policy"]),
        model_loader=AsyncMock(
            return_value=(
                SimpleNamespace(
                    id=101, name="M", model_name="m", create_time=datetime(2026, 11, 30), config=dict(PRICED_CONFIG)
                ),
                SimpleNamespace(name="OpenAI", type="openai"),
            )
        ),
        llm_builder=lambda *a: llm,
        capabilities_for=lambda *a: ChatCapabilities(),
        usage=SimpleNamespace(
            check_and_start=AsyncMock(side_effect=QuotaRejected("projection_backpressure")),
            record_usage=AsyncMock(),
            get_request=AsyncMock(),
            read_usage=AsyncMock(side_effect=RuntimeError("redis down")),
        ),
        now=lambda: datetime(2026, 11, 30, tzinfo=UTC),
        billing_enabled=True,
    )
    runtime_obj = ModelRuntime(
        model=service,
        usage=service.usage,
        quota=SimpleNamespace(topology=SimpleNamespace(activate=AsyncMock(side_effect=DshQuotaUnavailableError()))),
        settings=SimpleNamespace(billing_timezone="Asia/Shanghai"),
    )
    principal = DshPrincipal(tenant_id="69", user_id="840", session_id="s1")
    req = DshChatRequest(model="bisheng:101", messages=[{"role": "user", "content": "hello"}], stream=False)

    # 不限额：prepare_month 与 projection_backpressure 均降级放行，并记录 SQL 明细
    result = await runtime_obj.complete(principal, req, request_id="req-unlimited-1")
    assert result["choices"][0]["message"]["content"] == "hi"
    with bypass_tenant_filter(), unlimited_db.sync_sessions() as session:
        call = session.get(DshModelCall, "req-unlimited-1")
        assert call is not None and call.status == "SUCCEEDED" and call.total_tokens == 10

    # 有限额：仍保持原有阻断行为
    state["policy"] = limited_policy
    with pytest.raises(DshQuotaUnavailableError):
        await runtime_obj.complete(principal, req, request_id="req-limited-1")


async def test_unlimited_tool_billing_skips_quota_and_falls_back_to_sql(unlimited_db, monkeypatch):
    from bisheng.dsh import runtime

    quota_mock = SimpleNamespace(
        check_tool_quota=AsyncMock(side_effect=QuotaRejected("projection_backpressure")),
        stage_tool_usage=AsyncMock(),
        record_tool_usage=AsyncMock(side_effect=QuotaRejected("missing_user_ledger")),
    )
    monkeypatch.setattr(
        tool_billing,
        "_read_user_policy",
        AsyncMock(return_value=SimpleNamespace(monthly_token_limit=UNLIMITED_TOKEN_LIMIT)),
    )
    monkeypatch.setattr(
        tool_billing,
        "_resolve_pricing",
        lambda _tool_id: (
            {"pricing_mode": "CREDITS", "currency": None, "price_micro": 2_000_000, "call_count": 1},
            CreditSettingState(currency="CNY", credit_value_micro=10_000, usd_cny_rate_micro=6_720_000),
        ),
    )
    monkeypatch.setattr(
        runtime,
        "get_model_runtime",
        AsyncMock(return_value=SimpleNamespace(activate=AsyncMock(), quota=quota_mock)),
    )

    token = set_current_tenant_id(69)
    try:
        prepared = await tool_billing.prepare_tool_billing(
            tool_id=3277,
            tool_key="code_executor",
            tool_group_id=10,
            tool_group_name="BuiltIn",
            engine="code_executor",
            user_id=840,
            app_type=ApplicationTypeEnum.DAILY_CHAT,
            app_id="chat-69",
        )
        assert prepared is not None and prepared.unlimited is True
        quota_mock.check_tool_quota.assert_not_awaited()

        await tool_billing.settle_tool_billing(prepared, result="success")
    finally:
        current_tenant_id.reset(token)

    with bypass_tenant_filter(), unlimited_db.sync_sessions() as session:
        tool_row = session.get(DshToolCall, prepared.request_id)
        monthly = session.scalar(
            select(DshMonthlyUsage).where(DshMonthlyUsage.tenant_id == 69, DshMonthlyUsage.user_id == 840)
        )
        assert tool_row is not None and tool_row.tool_id == 3277 and tool_row.billed_tokens == prepared.billed_tokens
        assert monthly is not None and monthly.usage_type == "TOOL" and monthly.used_tokens == prepared.billed_tokens
