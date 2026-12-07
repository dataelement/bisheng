"""Bounded, restartable Redis adapter ticks; dedicated connection per task loop."""

import asyncio

from loguru import logger

from bisheng.kunlian_integration.application.business import RedisWorkflowBusiness, connection_key
from bisheng.kunlian_integration.domain.clients.redis_v1 import IntegrationRedis
from bisheng.kunlian_integration.domain.repositories.redis_v1 import RedisIntegrationRepository
from bisheng.kunlian_integration.domain.schemas.protocol import ProtocolError
from bisheng.kunlian_integration.domain.services.adapter import RedisV1Adapter
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.main import bisheng_celery


async def bootstrap(config, repository, adapter):
    """Seed through owning repositories; transport/control state stays durable."""
    from bisheng.kunlian_integration.domain.repositories.redis_v1 import digest
    from bisheng.workflow.domain.repositories.kunlian_redis_catalog import seed_registered_catalog

    await asyncio.to_thread(seed_registered_catalog, config, now=int(repository.clock()))
    registration_digest = digest(
        config.redis_v1.model_dump(
            exclude={
                "password_reference",
                "key_file",
                "gateway_proof_secret_reference",
            }
        )
    )
    await repository.ensure_bootstrap(
        registration_digest, config.redis_v1.tenant_bindings, managed=config.redis_v1.mode == "managed"
    )


async def reconcile_effective(config, repository, business):
    if config.mode != "managed":
        return
    for tenant in config.tenant_bindings:
        for obj in await repository.list_objects(tenant, "GRANT"):
            p = obj.payload
            if obj.status != "APPLIED" or p["operation"] != "SET" or p["grantee"]["kind"] != "USER":
                continue
            status, code = "APPLIED", "OK"
            try:
                await business.policy.require_grant(
                    tenant,
                    p["grantee"]["user"],
                    p["resource"]["resource_id"],
                    p["permission"]["actions"][0],
                    grant_id=p["grant_id"],
                    revision=p["revision"],
                )
            except ProtocolError as exc:
                status, code = "SUSPENDED", str(exc)
            await repository.effective_status(obj.id, obj.revision, status, code)


async def tick():
    from bisheng.common.services.config_service import settings

    config = settings.sso_sync.kunlian
    if not config.redis_v1.enabled:
        return {"status": "DISABLED"}
    repository = RedisIntegrationRepository(connection_key(config))
    await repository.initialize()
    transport = IntegrationRedis(config.redis_v1)
    business = RedisWorkflowBusiness(config, repository)
    adapter = RedisV1Adapter(config.redis_v1, repository, transport, business)
    try:
        async with asyncio.timeout(35):
            await bootstrap(config, repository, adapter)
            await adapter.tick()
            await reconcile_effective(config.redis_v1, repository, business)
        state = await repository.state()
        return {"status": "OK", "received_through": str(state.received), "allocated_through": str(state.allocated)}
    finally:
        await transport.close()


@bisheng_celery.task(name="kunlian.redis_v1.tick", bind=True, acks_late=True, soft_time_limit=40, time_limit=45)
def redis_v1_tick(self):
    headers = self.request.headers or {}
    if headers.get("tenant_id") != 1:
        raise ValueError("Missing trusted control tenant header")
    try:
        return run_async_task(tick)
    except Exception as exc:
        # No connection strings, raw messages, parameters or credentials in logs.
        logger.error("Kunlian Redis tick failed error_type={}", type(exc).__name__)
        raise RuntimeError("Kunlian Redis integration unavailable") from None
