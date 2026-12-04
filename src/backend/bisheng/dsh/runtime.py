"""Production DSH composition shared by the HTTP API, workers and controlled CLI."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from loguru import logger

from bisheng.common.errcode.dsh import DshQuotaUnavailableError
from bisheng.dsh.domain.repositories.usage import DshUsageRepository
from bisheng.dsh.domain.schemas.unified_policy import UNLIMITED_TOKEN_LIMIT
from bisheng.dsh.domain.services.model import DshModelService
from bisheng.dsh.domain.services.usage import DshUsageService
from bisheng.dsh.infrastructure.quota_redis import QuotaRedis
from bisheng.dsh.infrastructure.quota_topology import QuotaTopology, create_quota_redis


async def read_policy(user_id: int):
    from bisheng.llm.domain.services.llm import LLMService

    online_model_ids = await LLMService.get_dsh_model_ids()

    def read():
        from bisheng.core.database import get_sync_db_session

        with get_sync_db_session() as session:
            from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository

            policy = UnifiedPolicyRepository(session).effective(user_id, model_ids=online_model_ids)
            return policy.model_copy(deep=True) if policy else None

    return await asyncio.to_thread(read)


async def read_model_pricing(model_id: int) -> dict | None:
    """F016: price config of an already-authorized model, read without any cache."""
    from bisheng.llm.domain.services.llm import LLMService

    return await LLMService.read_model_pricing(model_id)


async def read_ledger_policy(user_id: int):
    """Accounting metadata for a separately authorized administrator call."""

    def read():
        from bisheng.core.database import get_sync_db_session
        from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository

        with get_sync_db_session() as session:
            return UnifiedPolicyRepository(session).ledger_policy(user_id)

    return await asyncio.to_thread(read)


async def read_personal_credit_policy(user_id: int):
    """Read a verified person's home allowance without widening the application's model catalog."""

    def read():
        from bisheng.core.database import get_sync_db_session
        from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository

        with get_sync_db_session() as session:
            return UnifiedPolicyRepository(session).effective(user_id)

    return await asyncio.to_thread(read)


async def read_credit_setting():
    """F016: current tenant's credit settings; defaults when the tenant has none."""

    def read():
        from bisheng.core.database import get_sync_db_session
        from bisheng.dsh.domain.repositories.credit_setting import DshCreditSettingRepository

        with get_sync_db_session() as session:
            return DshCreditSettingRepository(session).effective()

    return await asyncio.to_thread(read)


async def read_persisted_usage(user_id: int, month: str):
    def read():
        from bisheng.core.database import get_sync_db_session

        with get_sync_db_session() as session:
            return DshUsageRepository(session).persisted_usage(user_id, month)

    return await asyncio.to_thread(read)


async def read_new_month_proof(user_id: int, month: str):
    def read():
        from bisheng.core.database import get_sync_db_session

        with get_sync_db_session() as session:
            return DshUsageRepository(session).new_month_proof(user_id, month)

    return await asyncio.to_thread(read)


@dataclass
class ModelRuntime:
    model: DshModelService
    usage: DshUsageService
    quota: QuotaRedis
    settings: object
    activation_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    audit: object | None = None

    async def activate(self):
        async with self.activation_lock:
            await self._activate()

    async def _activate(self):
        await self.quota.topology.activate()

    async def prepare_month(self, principal, month: str):
        await self.activate()
        try:
            return await self.usage.read_usage(int(principal.tenant_id), int(principal.user_id), month)
        except Exception:
            logger.exception("DSH quota storage is unavailable")
            raise DshQuotaUnavailableError() from None

    async def complete(
        self, principal, request, *, request_id=None, audit_context=None, audit_callback=None, conversation=None
    ):
        from bisheng.dsh.domain.services.access import principal_scope

        with principal_scope(principal):
            month = datetime.now(UTC).astimezone(ZoneInfo(self.settings.billing_timezone)).strftime("%Y-%m")
            try:
                await self.prepare_month(principal, month)
            except DshQuotaUnavailableError:
                policy = await self.model.policy_reader(int(principal.user_id))
                if policy is None or policy.monthly_token_limit != UNLIMITED_TOKEN_LIMIT:
                    raise
                logger.warning("DSH prepare_month degraded for unlimited user {}", principal.user_id)
            return await self.model.complete(
                principal,
                request,
                request_id=request_id,
                audit_context=audit_context,
                audit_callback=audit_callback,
                conversation=conversation,
            )

    async def close(self):
        if self.audit is not None:
            await self.audit.close()
        self.quota.topology.close()
        await self.quota.redis.aclose()


async def get_model_runtime(runtime) -> ModelRuntime:
    existing = getattr(runtime, "models", None)
    if existing is not None:
        return existing
    # Construction has no await until publication, so concurrent requests share one instance.
    from bisheng.llm.domain.services.llm import LLMService

    config = runtime.settings
    from bisheng.common.services.config_service import settings as application_settings

    redis = create_quota_redis(application_settings.redis_url)
    quota = QuotaRedis(
        redis,
        QuotaTopology(redis, shared=True, automatic=True),
        memory_budget_bytes=config.quota_memory_budget_bytes,
        memory_headroom_bytes=config.quota_memory_headroom_bytes,
        backlog_high_watermark=config.quota_backlog_high_watermark,
        backlog_stop_seconds=config.backlog_stop_seconds,
    )
    from bisheng.dsh.domain.services.automatic_quota_recovery import AutomaticQuotaRecovery
    from bisheng.dsh.operations_runtime import repository_scope

    quota.recovery = AutomaticQuotaRecovery(
        quota, lambda: repository_scope(DshUsageRepository), billing_timezone=config.billing_timezone
    )
    usage = DshUsageService(quota)

    def build(model, server, principal, request):
        return LLMService.build_dsh_llm(model, server, user_id=int(principal.user_id), streaming=request.stream)

    from bisheng.dsh.domain.services.pricing import read_hint_context
    from bisheng.dsh.infrastructure.model_capabilities import desktop_model_capabilities

    capabilities = desktop_model_capabilities

    from bisheng.dsh.audit_runtime import ModelAuditRuntime
    from bisheng.dsh.domain.services.model_display import read_display_names

    audit = ModelAuditRuntime(config, redis)

    async def read_visible_models(user_id: int) -> list[int]:
        from bisheng.dsh.domain.services.model_catalog import visible_workbench_models

        entries = await visible_workbench_models(user_id)
        return [int(item["id"]) for item in entries]

    model = DshModelService(
        policy_reader=read_policy,
        visible_models_reader=read_visible_models,
        model_loader=LLMService.get_dsh_model_snapshot,
        llm_builder=build,
        capabilities_for=capabilities,
        usage=usage,
        now=lambda: datetime.now(UTC),
        billing_timezone=config.billing_timezone,
        audit_factory=audit.capture,
        display_names_reader=read_display_names,
        credit_setting_reader=read_credit_setting,
        hint_context_reader=read_hint_context,
    )
    result = ModelRuntime(model, usage, quota, config, audit=audit)
    runtime.models = result
    return result
