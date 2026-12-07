from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.config.kunlian_redis import KunlianRedisConf
from bisheng.kunlian_integration.domain.models.redis_v1 import ControlRecord
from bisheng.kunlian_integration.domain.repositories.redis_v1 import RedisIntegrationRepository


@pytest.fixture
def registration():
    return KunlianRedisConf(
        enabled=True,
        host="redis.example.test",
        username="workflow-test",
        password_reference="env:KL_TEST_PASSWORD",
        ca_file="/run/kl/ca.crt",
        cert_file="/run/kl/client.crt",
        key_file="/run/kl/client.key",
        control_tenant_id="demo-tenant",
        tenant_bindings={"demo-tenant": 2},
    )


@pytest.fixture
async def store(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'integration.sqlite'}")
    tables = [table for name, table in ControlRecord.metadata.tables.items() if name.startswith("kl_v1_")]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: ControlRecord.metadata.create_all(sync, tables=tables))

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    now = [1800000000]
    repo = RedisIntegrationRepository("test-connection", sessions=sessions, clock=lambda: now[0])
    repo.now = now
    await repo.initialize()
    yield repo
    await engine.dispose()
