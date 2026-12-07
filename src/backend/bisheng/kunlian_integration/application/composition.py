"""API and worker composition share the same owner constraint and producer."""

from bisheng.kunlian_integration.application.business import ManagedWorkflowPolicy, connection_key
from bisheng.kunlian_integration.domain.repositories.redis_v1 import RedisIntegrationRepository


def register():
    from bisheng.common.services.config_service import settings
    from bisheng.permission.application.business_constraints import register_business_constraint
    from bisheng.workflow.domain.repositories.kunlian_redis_catalog import register_catalog_producer

    async def constraint(**kwargs):
        config = settings.sso_sync.kunlian
        if config.redis_v1.mode != "managed":
            return True
        policy = ManagedWorkflowPolicy(config.redis_v1, RedisIntegrationRepository(connection_key(config)))
        return await policy.allows(**kwargs)

    register_business_constraint("kunlian.redis.v1", constraint)
    register_catalog_producer(lambda: settings.sso_sync.kunlian)


def identity_admission(config):
    if config.redis_v1.mode != "managed":
        return None

    async def admit(tenant, issuer, subject):
        from bisheng.common.errcode.sso_sync import KunlianDependencyUnavailableError, KunlianIdentityUnavailableError
        from bisheng.kunlian_integration.domain.schemas.protocol import ProtocolError

        policy = ManagedWorkflowPolicy(config.redis_v1, RedisIntegrationRepository(connection_key(config)))
        if not config.redis_v1.enabled:
            raise KunlianDependencyUnavailableError()
        try:
            await policy.stream_ready(tenant)
            return await policy.identity(tenant, {"iss": issuer, "sub": subject})
        except ProtocolError as exc:
            if str(exc) in {"DEPENDENCY_UNAVAILABLE", "SEQUENCE_GAP"} or str(exc).endswith("MAPPING_REQUIRED"):
                raise KunlianDependencyUnavailableError() from exc
            raise KunlianIdentityUnavailableError() from exc

    return admit
