"""Opt-in native MySQL first-install concurrency and existing-data acceptance.

F003_TEST_MYSQL_URL must point to an empty, disposable f003_* database on
localhost. Does not drop existing databases or tables; credentials stay in env.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from copy import deepcopy

import pytest
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeDelivery, RuntimeProfile, RuntimeProfileDefault
from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeDeliveryRepository
from bisheng.app_runtime.domain.services.runtime_protocol import content_digest
from bisheng.app_runtime.domain.services.system_profile_service import seed_official_catalog
from bisheng.core.context.tenant import current_tenant_id
from test.app_runtime.test_runtime_profiles import definition
from test.app_runtime.test_system_profiles import catalog

pytestmark = pytest.mark.skipif(not os.getenv("F003_TEST_MYSQL_URL"), reason="requires disposable local MySQL database")


async def test_native_mysql_concurrent_initialization_preserves_defaults_and_frozen_delivery(tmp_path):
    """AC-05/06: concurrent native inserts converge, upgrades preserve user choices and old content."""
    url = make_url(os.environ["F003_TEST_MYSQL_URL"])
    assert url.host in {"127.0.0.1", "localhost"} and url.database.startswith("f003_")
    engine = create_async_engine(url, pool_pre_ping=True)
    token = current_tenant_id.set(1)

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    try:
        for attempt in range(60):
            try:
                async with engine.begin() as connection:
                    tables = await connection.run_sync(lambda conn: inspect(conn).get_table_names())
                    assert not tables, "native acceptance requires an empty disposable database"
                    for model in (RuntimeProfile, RuntimeProfileDefault, RuntimeDelivery):
                        await connection.run_sync(model.__table__.create)
                break
            except (OSError, OperationalError):
                if attempt == 59:
                    raise
                await asyncio.sleep(0.5)

        documents = []
        for code, language in [
            ("python311-standard", "python3.11"),
            ("node20-standard", "node20"),
            ("static-standard", "static"),
        ]:
            document = definition()
            document.update(code=code, language=language)
            documents.append(document)
        root = catalog(tmp_path, documents)
        results = await asyncio.gather(
            *[seed_official_catalog(root, repository=RuntimeDeliveryRepository(sessions)) for _ in range(6)]
        )
        assert results == [3] * 6
        repo = RuntimeDeliveryRepository(sessions)
        assert len(await repo.find(RuntimeProfile)) == 3
        defaults = await repo.find(RuntimeProfileDefault)
        assert len(defaults) == 3
        defaults[0].generation = 11
        await repo.save(defaults[0])
        saved_defaults = {(row.language, row.profile_id, row.generation) for row in defaults}
        frozen = {"mode": "source-image", "image_id": "sha256:" + "d" * 64, "marker": "existing-user-data"}
        delivery = await repo.save(
            RuntimeDelivery(
                tenant_id=1,
                app_id="f003-app",
                version_id="f003-approved-old",
                execution_mode="source-image",
                delivery_digest=content_digest(frozen),
                content=deepcopy(frozen),
            )
        )
        for document in documents:
            document["revision"] = 2
        catalog(tmp_path, documents)
        await asyncio.gather(
            *[seed_official_catalog(root, repository=RuntimeDeliveryRepository(sessions)) for _ in range(6)]
        )
        assert len(await repo.find(RuntimeProfile)) == 6
        assert {
            (row.language, row.profile_id, row.generation) for row in await repo.find(RuntimeProfileDefault)
        } == saved_defaults
        assert (await repo.get(RuntimeDelivery, delivery.id)).content == frozen
    finally:
        await engine.dispose()
        current_tenant_id.reset(token)
