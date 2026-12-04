"""F001 AC-23/AC-24: isolated ASGI -> credit admission -> Redis Lua -> SQL projection.

Requires DSH_TEST_REDIS_ISOLATED=1 and DSH_TEST_REDIS_URL. Accounts, policies,
prices and membership use SQLite. Model authorization and the provider are
controlled boundaries; this does not claim live Gateway/OpenFGA acceptance.
"""

import asyncio
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, AIMessageChunk
from sqlmodel import select

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import bypass_tenant_filter, get_current_tenant_id, tenant_execution_scope
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.dsh import runtime
from bisheng.dsh.api.dependencies import get_runtime
from bisheng.dsh.api.endpoints import unified_policy
from bisheng.dsh.api.endpoints.unified_policy import personal_credits
from bisheng.dsh.domain.models.credit_setting import DshCreditSetting
from bisheng.dsh.domain.models.model_call import DshModelCall
from bisheng.dsh.domain.models.monthly_usage import DshMonthlyUsage
from bisheng.dsh.domain.models.tool_call import DshToolCall
from bisheng.dsh.domain.models.unified_policy import CreditRule, ModelVisibility, PersonalLedgerState
from bisheng.dsh.domain.models.user_policy import DshUserPolicy
from bisheng.dsh.domain.repositories.subject_policy import DshSubjectPolicyRepository
from bisheng.dsh.domain.repositories.usage import DshUsageRepository
from bisheng.dsh.domain.schemas.usage import parse_stream_usage_event
from bisheng.dsh.domain.services import chat_credits
from bisheng.dsh.domain.services.automatic_quota_recovery import AutomaticQuotaRecovery
from bisheng.dsh.domain.services.model import DshModelService
from bisheng.dsh.domain.services.profile import profile_scope
from bisheng.dsh.domain.services.usage import DshUsageService
from bisheng.dsh.infrastructure.quota_redis import QuotaRedis
from bisheng.dsh.infrastructure.quota_topology import QuotaTopology, create_quota_redis
from bisheng.llm.domain.models.llm_server import LLMModel, LLMServer
from bisheng.llm.domain.models.model_tenant_pricing import ModelTenantPricing
from bisheng.llm.domain.services.llm import LLMService
from bisheng.open_api.api.dependencies import get_open_api_execution
from bisheng.open_api.api.endpoints.model_gateway import router as model_router
from bisheng.open_api.api.exception_handlers import register_open_api_exception_handlers
from bisheng.open_api.domain.services import model_gateway_service as gateway
from bisheng.open_api.domain.services.model_range_policy import ModelRange, ResolvedSubject
from bisheng.user.domain.models.user import User
from test.e2e.helpers.api import assert_resp_200
from test.fixtures.managed_tenant import managed_db as managed_db
from test.open_api.model_gateway_fixtures import hosted_app_principal

HOME, APP_TENANT, OTHER_HOME = 101, 202, 303
VISITOR, OWNER, OTHER_VISITOR, MODEL = 7, 9, 8, 501
APP_ID = "e2e-vibe-personal-account"
CHAT_PATH = "/api/v2/model/v1/chat/completions"
CREDITS_PATH = "/api/v1/dsh/me/credits"
BODY = {"model": "synthetic-model", "messages": [{"role": "user", "content": "synthetic request"}]}


@pytest.fixture
async def vibe(managed_db, monkeypatch):
    if os.environ.get("DSH_TEST_REDIS_ISOLATED") != "1" or not os.environ.get("DSH_TEST_REDIS_URL"):
        pytest.skip("Dedicated real Redis is not configured")
    from bisheng.core import database
    from bisheng.database.models import tenant as tenant_models
    from bisheng.user.domain.models import user as user_models
    from bisheng.user.domain.repositories import runtime_identity

    monkeypatch.setattr(settings.credit_billing, "enabled", True)
    monkeypatch.setattr(settings.multi_tenant, "enabled", True)
    monkeypatch.setattr(database, "get_sync_db_session", managed_db.sync_sessions)
    for module in (tenant_models, user_models, runtime_identity):
        monkeypatch.setattr(module, "get_async_db_session", managed_db.sessions)
    monkeypatch.setattr(DshSubjectPolicyRepository, "_department_ancestor_ids", lambda *args: set())
    monkeypatch.setattr(DshSubjectPolicyRepository, "_role_ids", lambda *args: set())
    monkeypatch.setattr(LLMService, "get_dsh_model_ids", AsyncMock(return_value=[]))
    # The existing global-super shortcut must not exempt hosted-app personal credit limits.
    operator = AsyncMock(return_value=True)
    monkeypatch.setattr("bisheng.dsh.domain.services.model_access.require_model_operator", operator)
    await managed_db.create(
        Tenant,
        User,
        UserTenant,
        ModelVisibility,
        CreditRule,
        PersonalLedgerState,
        DshCreditSetting,
        DshUserPolicy,
        DshModelCall,
        DshToolCall,
        DshMonthlyUsage,
        LLMModel,
        LLMServer,
        ModelTenantPricing,
    )
    model = LLMModel(
        id=MODEL,
        server_id=301,
        tenant_id=APP_TENANT,
        user_id=OWNER,
        model_name="synthetic-model",
        model_type="llm",
        online=True,
        config={"pricing": {"currency": "CNY", "input": "1.2", "cache_read": "0", "output": "2.4", "source": "MANUAL"}},
    )
    server = LLMServer(id=301, tenant_id=APP_TENANT, name="e2e-vibe-provider", type="openai", user_id=OWNER)
    with bypass_tenant_filter(), managed_db.sync_sessions() as session, session.begin():
        for tenant in (HOME, APP_TENANT, OTHER_HOME):
            session.add(Tenant(id=tenant, tenant_code=f"e2e-vibe-{tenant}", tenant_name="Synthetic billing tenant"))
        for user, home in ((VISITOR, HOME), (OWNER, APP_TENANT), (OTHER_VISITOR, OTHER_HOME)):
            session.add(User(user_id=user, user_name=f"e2e-vibe-{user}", password="test"))
            session.add(UserTenant(user_id=user, tenant_id=home, is_active=1, status="active"))
            session.add(
                CreditRule(
                    tenant_id=home,
                    subject_type="USER",
                    subject_id=user,
                    monthly_token_limit=5_000_000,
                    enabled=True,
                    updated_by=user,
                )
            )
        session.add(UserTenant(user_id=VISITOR, tenant_id=APP_TENANT, is_active=None, status="active"))
        session.add_all([model, server])
        for home in (HOME, OTHER_HOME):
            session.add(
                DshCreditSetting(
                    tenant_id=home,
                    currency="USD",
                    credit_value_micro=1000,
                    usd_cny_rate_micro=6_000_000,
                    updated_by=VISITOR,
                )
            )
        session.add(
            DshCreditSetting(
                tenant_id=APP_TENANT,
                currency="CNY",
                credit_value_micro=10_000,
                usd_cny_rate_micro=9_000_000,
                updated_by=OWNER,
            )
        )

    redis = create_quota_redis(os.environ["DSH_TEST_REDIS_URL"])
    topology = QuotaTopology(redis, shared=True, automatic=True)
    quota = QuotaRedis(redis, topology, prefix="e2e_vibe_personal_" + uuid4().hex)

    @contextmanager
    def repository_scope():
        with managed_db.sync_sessions() as session, session.begin():
            yield DshUsageRepository(session)

    quota.recovery = AutomaticQuotaRecovery(quota, repository_scope, billing_timezone=settings.dsh.billing_timezone)
    usage = DshUsageService(quota)
    settlement = DshModelService(
        policy_reader=None,
        model_loader=None,
        llm_builder=None,
        capabilities_for=None,
        usage=usage,
        now=lambda: datetime.now(UTC),
    )
    live = runtime.ModelRuntime(model=settlement, usage=usage, quota=quota, settings=settings.dsh)
    monkeypatch.setattr(runtime, "get_model_runtime", AsyncMock(return_value=live))
    monkeypatch.setattr(unified_policy, "get_model_runtime", AsyncMock(return_value=live))

    state = SimpleNamespace(
        visitor=VISITOR,
        home=HOME,
        calls=[],
        records=[],
        models=[],
        model=model,
        quota=quota,
        purpose=None,
        has_token=True,
        allowed=True,
        fail_provider=False,
        hold_stream=False,
        stream_waiting=asyncio.Event(),
        closed=[],
        operator=operator,
        db=managed_db,
        after_first_chunk=None,
    )

    class AccountedModel:
        def __init__(self, **kwargs):
            self.user_id = kwargs["user_id"]
            self.model_info = model
            self.app_type = ApplicationTypeEnum.MODEL_GATEWAY
            self.app_id = "model_gateway"
            self.admin_selected = True

        def provider_call(self):
            state.calls.append((get_current_tenant_id(), self.user_id))
            assert get_current_tenant_id() == APP_TENANT
            if state.fail_provider:
                raise RuntimeError("synthetic provider failure")

        @chat_credits.account_async
        async def ainvoke(self, messages, **kwargs):
            self.provider_call()
            return AIMessage(
                content="ok", usage_metadata={"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500}
            )

        @chat_credits.account_async_stream
        async def astream(self, messages, **kwargs):
            self.provider_call()
            try:
                yield AIMessageChunk(
                    content="ok", usage_metadata={"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500}
                )
                if state.after_first_chunk:
                    await state.after_first_chunk()
                if state.hold_stream:
                    state.stream_waiting.set()
                    await asyncio.Event().wait()
            finally:
                state.closed.append(True)

    async def instantiate(**kwargs):
        state.models.append(kwargs)
        return AccountedModel(**kwargs)

    async def snapshots(ids):
        assert get_current_tenant_id() == APP_TENANT
        assert ids == [MODEL]
        return {MODEL: (model, server)} if state.allowed else {}

    async def resolve_range(principal, headers):
        visitor = int(headers.get("x-e2e-visitor", state.visitor)) if headers else state.visitor
        return ModelRange(kind="tenant"), ResolvedSubject(
            subject_kind="user" if state.has_token else "app_self",
            subject_id=visitor if state.has_token else None,
            app_id=APP_ID,
        )

    monkeypatch.setattr(LLMService, "get_bisheng_llm", instantiate)
    monkeypatch.setattr(LLMService, "get_dsh_model_catalog_snapshots", snapshots)
    monkeypatch.setattr(gateway, "resolve_range_and_subject", resolve_range)
    monkeypatch.setattr(
        gateway,
        "resolve_model_name",
        AsyncMock(
            return_value=SimpleNamespace(
                model_id=MODEL,
                server_id=301,
                model_name="synthetic-model",
                server_name=server.name,
                server_type="openai",
            )
        ),
    )
    monkeypatch.setattr(gateway, "assert_hosted_model_binding", AsyncMock())
    monkeypatch.setattr(gateway, "model_call_record_writer", SimpleNamespace(enqueue=state.records.append))

    async def execution(request: Request):
        visitor = int(request.headers.get("x-e2e-visitor", state.visitor))
        principal = hosted_app_principal(app_id=APP_ID, tenant_id=APP_TENANT).model_copy(
            update={
                "resource_owner_user_id": OWNER,
                "preview_session_id": "e2e-vibe-preview" if state.purpose else None,
                "preview_purpose": state.purpose,
                "preview_viewer_user_id": visitor if state.purpose else None,
                "preview_capability_user_id": (OWNER if state.purpose == "approval" else visitor)
                if state.purpose
                else None,
            }
        )
        with tenant_execution_scope(APP_TENANT):
            yield principal

    app = FastAPI()
    register_open_api_exception_handlers(app)
    app.include_router(model_router, prefix="/api/v2")
    app.add_api_route(CREDITS_PATH, personal_credits, methods=["GET"])
    app.dependency_overrides[get_open_api_execution] = execution
    app.dependency_overrides[UserPayload.get_login_user] = lambda: SimpleNamespace(
        user_id=state.visitor, tenant_id=state.home
    )
    app.dependency_overrides[get_runtime] = lambda: SimpleNamespace(settings=settings.dsh)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            state.client = client
            yield state
    finally:
        if redis.connection is not None:
            redis.connection.recovery_connect_allowed = True
        keys = [key async for key in redis.scan_iter(quota.prefix + "*")]
        if keys:
            await redis.delete(*keys)
        await redis.aclose()


async def project(vibe, home, user):
    key = f"{vibe.quota.prefix}:{{{home}:{user}}}:events"
    events = [parse_stream_usage_event(fields) for _, fields in await vibe.quota.redis.xrange(key)]
    with profile_scope(home), vibe.db.sync_sessions() as session, session.begin():
        DshUsageRepository(session).project_batch(events)
        # Replaying the stream must never debit the same request twice.
        DshUsageRepository(session).project_batch(events)
    return events


class TestVibePersonalBilling:
    @pytest.mark.parametrize("stream", [False, True])
    @pytest.mark.parametrize("purpose", [None, "management"])
    async def test_ac23_cross_tenant_balance_decreases(self, vibe, stream, purpose):
        """AC-23: the visitor's own wallet decreases; the application tenant receives no debit."""
        vibe.purpose = purpose
        before = assert_resp_200(await vibe.client.get(CREDITS_PATH))
        response = await vibe.client.post(CHAT_PATH, json={**BODY, "stream": stream})
        assert response.status_code == 200, response.text
        after = assert_resp_200(await vibe.client.get(CREDITS_PATH))
        assert (before["used"], before["remaining"]) == ("0", "5")
        assert (after["used"], after["remaining"]) == ("0.4", "4.6")
        events = await project(vibe, HOME, VISITOR)
        final = next(event for event in events if event.status == "SUCCEEDED")
        assert final.currency == "USD" and final.pricing.credit_value_micro == 1000
        assert final.pricing.usd_cny_rate_micro == 6_000_000 and final.billed_tokens == 400_000
        assert (final.source_type, final.source_id) == ("hosted_app", APP_ID)
        assert vibe.records[0].tenant_id == APP_TENANT
        assert vibe.calls == [(APP_TENANT, VISITOR)]
        with bypass_tenant_filter(), vibe.db.sync_sessions() as session:
            rows = session.exec(select(DshMonthlyUsage)).all()
            assert [(row.tenant_id, row.user_id, row.used_tokens) for row in rows] == [(HOME, VISITOR, 400_000)]

    async def test_ac23_exhausted_super_account_stops_before_provider(self, vibe):
        """AC-23: global authority does not bypass an exhausted personal allowance."""
        with profile_scope(HOME), vibe.db.sync_sessions() as session, session.begin():
            rule = session.exec(select(CreditRule)).one()
            rule.monthly_token_limit = 0
        with chat_credits.unmetered():
            response = await vibe.client.post(CHAT_PATH, json=BODY)
        assert response.status_code == 429
        assert response.json()["error"]["bisheng_code"] == 26121
        assert vibe.calls == []

    @pytest.mark.parametrize("purpose,has_token", [("approval", True), (None, False)])
    async def test_ac24_approval_and_app_self_bill_the_owner(self, vibe, purpose, has_token):
        """AC-24: approval previews and unattended calls retain owner responsibility."""
        vibe.purpose, vibe.has_token = purpose, has_token
        response = await vibe.client.post(CHAT_PATH, json=BODY)
        assert response.status_code == 200
        events = await project(vibe, APP_TENANT, OWNER)
        final = next(event for event in events if event.status == "SUCCEEDED")
        assert (final.user_id, final.tenant_id, final.billed_tokens, final.currency) == (
            OWNER,
            APP_TENANT,
            240_000,
            "CNY",
        )
        assert await vibe.quota.redis.xlen(f"{vibe.quota.prefix}:{{{HOME}:{VISITOR}}}:events") == 0

    async def test_ac23_provider_failure_does_not_move_execution_to_wallet_tenant(self, vibe):
        """AC-23: failed calls preserve execution scope and record unknown usage in the payer's account."""
        vibe.fail_provider = True
        response = await vibe.client.post(CHAT_PATH, json=BODY)
        assert response.status_code >= 400
        events = await project(vibe, HOME, VISITOR)
        assert events[-1].status == "USAGE_UNKNOWN" and events[-1].billed_tokens is None
        assert vibe.calls == [(APP_TENANT, VISITOR)]

    async def test_ac23_ordinary_cross_tenant_visitor_has_a_personal_wallet(self, vibe):
        """AC-23: authorized ordinary visitors need no membership in the application tenant."""
        vibe.operator.return_value = False
        response = await vibe.client.post(CHAT_PATH, json=BODY)
        assert response.status_code == 200
        after = assert_resp_200(await vibe.client.get(CREDITS_PATH))
        assert after["used"] == "0.4"
        vibe.operator.assert_not_awaited()

    async def test_ac23_second_call_stops_when_the_allowance_is_spent(self, vibe):
        """AC-23: a real stream charge exhausts the allowance before the next provider call."""
        with profile_scope(HOME), vibe.db.sync_sessions() as session, session.begin():
            session.exec(select(CreditRule)).one().monthly_token_limit = 400_000
        first = await vibe.client.post(CHAT_PATH, json={**BODY, "stream": True})
        assert first.status_code == 200
        second = await vibe.client.post(CHAT_PATH, json=BODY)
        assert second.status_code == 429 and second.json()["error"]["bisheng_code"] == 26121
        after = assert_resp_200(await vibe.client.get(CREDITS_PATH))
        assert (after["used"], after["remaining"]) == ("0.4", "0")
        assert vibe.calls == [(APP_TENANT, VISITOR)]

    @pytest.mark.parametrize("unavailable", ["person", "tenant", "membership"])
    async def test_ac23_unavailable_person_never_falls_back_to_owner(self, vibe, unavailable):
        """AC-23: disabled accounts or unresolved current home are rejected before spending."""
        with bypass_tenant_filter(), vibe.db.sync_sessions() as session, session.begin():
            if unavailable == "person":
                session.get(User, VISITOR).delete = 1
            elif unavailable == "tenant":
                session.get(Tenant, HOME).status = "disabled"
            else:
                member = session.exec(
                    select(UserTenant).where(UserTenant.user_id == VISITOR, UserTenant.is_active == 1)
                ).one()
                member.is_active = None
        response = await vibe.client.post(CHAT_PATH, json=BODY)
        assert response.status_code == 502 and response.json()["error"]["bisheng_code"] == 26531
        assert vibe.calls == []
        assert not [key async for key in vibe.quota.redis.scan_iter(vibe.quota.prefix + "*:events")]

    async def test_ac23_payer_home_does_not_authorize_a_withdrawn_application_model(self, vibe):
        """AC-23: changing the wallet tenant never expands the application model range."""
        vibe.allowed = False
        response = await vibe.client.post(CHAT_PATH, json=BODY)
        assert response.status_code == 502 and response.json()["error"]["bisheng_code"] == 26531
        assert vibe.calls == []
        assert not [key async for key in vibe.quota.redis.scan_iter(vibe.quota.prefix + "*:events")]

    @pytest.mark.parametrize("termination", ["close", "cancel", "upstream_error"])
    async def test_ac23_closed_stream_settles_consumed_usage_once(self, vibe, termination):
        """AC-23: closing before body completion debits measured usage in the captured home."""
        vibe.hold_stream = True
        principal = hosted_app_principal(app_id=APP_ID, tenant_id=APP_TENANT).model_copy(
            update={"resource_owner_user_id": OWNER}
        )
        request = SimpleNamespace(headers={}, scope={}, is_disconnected=AsyncMock(return_value=False))
        from bisheng.open_api.domain.schemas.model_gateway import ChatCompletionRequest

        if termination == "upstream_error":

            async def fail_mid_stream():
                raise RuntimeError("synthetic interrupted stream")

            vibe.after_first_chunk = fail_mid_stream

        with tenant_execution_scope(APP_TENANT):
            response = await gateway.ModelGatewayService.complete(
                principal, request, ChatCompletionRequest(**BODY, stream=True)
            )
            await anext(response.body_iterator)
            if termination == "cancel":
                await anext(response.body_iterator)
                pending = asyncio.create_task(anext(response.body_iterator))
                await vibe.stream_waiting.wait()
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            else:
                if termination == "upstream_error":
                    await anext(response.body_iterator)
                    assert '"error"' in await anext(response.body_iterator)
                await response.body_iterator.aclose()
            assert get_current_tenant_id() == APP_TENANT
        events = await project(vibe, HOME, VISITOR)
        assert events[-1].status == "FAILED" and events[-1].billed_tokens == 400_000
        assert vibe.closed == [True]
        expected = "upstream_failed" if termination == "upstream_error" else "client_disconnected"
        assert len(vibe.records) == 1 and vibe.records[0].result == expected
        after = assert_resp_200(await vibe.client.get(CREDITS_PATH))
        assert after["used"] == "0.4"

    async def test_ac23_stream_uses_frozen_wallet_price(self, vibe):
        """AC-23: editing credit settings mid-call only affects the next charge."""

        async def change_price():
            with profile_scope(HOME), vibe.db.sync_sessions() as session, session.begin():
                session.exec(select(DshCreditSetting)).one().credit_value_micro = 2000

        vibe.after_first_chunk = change_price
        assert (await vibe.client.post(CHAT_PATH, json={**BODY, "stream": True})).status_code == 200
        assert (await vibe.client.post(CHAT_PATH, json=BODY)).status_code == 200
        events = await project(vibe, HOME, VISITOR)
        assert [event.billed_tokens for event in events if event.status == "SUCCEEDED"] == [400_000, 200_000]

    async def test_ac23_simultaneous_visitors_keep_separate_wallets(self, vibe):
        """AC-23: concurrent users from distinct homes cannot exchange billing context."""
        responses = await asyncio.gather(
            vibe.client.post(CHAT_PATH, json=BODY),
            vibe.client.post(CHAT_PATH, json={**BODY, "stream": True}, headers={"x-e2e-visitor": str(OTHER_VISITOR)}),
        )
        assert [response.status_code for response in responses] == [200, 200]
        for home, user in ((HOME, VISITOR), (OTHER_HOME, OTHER_VISITOR)):
            events = await project(vibe, home, user)
            final = next(event for event in events if event.status == "SUCCEEDED")
            assert (final.tenant_id, final.user_id, final.billed_tokens) == (home, user, 400_000)
        assert sorted(vibe.calls) == [(APP_TENANT, VISITOR), (APP_TENANT, OTHER_VISITOR)]

    async def test_ac23_shared_model_uses_application_price_copy(self, vibe):
        """AC-23: a Root-shared model uses the app tenant's price, not the payer's copy."""
        with bypass_tenant_filter(), vibe.db.sync_sessions() as session, session.begin():
            session.add(Tenant(id=1, tenant_code="e2e-vibe-root", tenant_name="Synthetic Root"))
            model = session.get(LLMModel, MODEL)
            original_price = model.config["pricing"]
            model.tenant_id = 1
            model.config = {"pricing": {**original_price, "input": "999", "output": "999"}}
            session.get(LLMServer, 301).tenant_id = 1
            session.add(
                ModelTenantPricing(tenant_id=APP_TENANT, model_id=MODEL, pricing=original_price, updated_by=OWNER)
            )
            session.add(
                ModelTenantPricing(
                    tenant_id=HOME,
                    model_id=MODEL,
                    pricing={**original_price, "input": "777", "output": "777"},
                    updated_by=VISITOR,
                )
            )
        assert (await vibe.client.post(CHAT_PATH, json=BODY)).status_code == 200
        assert assert_resp_200(await vibe.client.get(CREDITS_PATH))["used"] == "0.4"

    async def test_ac23_wallet_recovery_uses_projected_home_usage(self, vibe):
        """AC-23/AC-26: Redis recovery reconstructs the personal balance from cross-tenant calls."""
        assert (await vibe.client.post(CHAT_PATH, json=BODY)).status_code == 200
        await project(vibe, HOME, VISITOR)
        prefix = f"{vibe.quota.prefix}:{{{HOME}:{VISITOR}}}:"
        keys = [key async for key in vibe.quota.redis.scan_iter(prefix + "*")]
        assert keys
        await vibe.quota.redis.delete(*keys)
        after = assert_resp_200(await vibe.client.get(CREDITS_PATH))
        assert (after["used"], after["remaining"]) == ("0.4", "4.6")

    async def test_ac23_moving_home_during_stream_only_affects_the_next_call(self, vibe):
        """AC-23: a started request keeps its account while later requests use the new home."""

        async def move_home():
            with bypass_tenant_filter(), vibe.db.sync_sessions() as session, session.begin():
                member = session.exec(
                    select(UserTenant).where(UserTenant.user_id == VISITOR, UserTenant.is_active == 1)
                ).one()
                member.tenant_id = OTHER_HOME

        vibe.after_first_chunk = move_home
        assert (await vibe.client.post(CHAT_PATH, json={**BODY, "stream": True})).status_code == 200
        assert (await vibe.client.post(CHAT_PATH, json=BODY)).status_code == 200
        for home in (HOME, OTHER_HOME):
            events = await project(vibe, home, VISITOR)
            final = next(event for event in events if event.status == "SUCCEEDED")
            assert (final.tenant_id, final.billed_tokens) == (home, 400_000)
