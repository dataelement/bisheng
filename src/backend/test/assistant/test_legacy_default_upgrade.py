import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.assistant.application import legacy_default_upgrade as upgrade
from bisheng.common.errcode.knowledge import ResourceReferenceInvalidError
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.database.models.assistant import Assistant
from bisheng.llm.domain.models.tenant_system_model_config import TenantSystemModelConfig
from bisheng.resource_reference.application.contracts import TargetKey


@pytest.fixture
async def recovery(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.sqlite'}")
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync: SQLModel.metadata.create_all(
                sync, tables=[Assistant.__table__, TenantSystemModelConfig.__table__]
            )
        )

    def sessions():
        return AsyncSession(engine, expire_on_commit=False)

    async with sessions() as session:
        session.add(
            TenantSystemModelConfig(
                tenant_id=101,
                key="assistant_llm",
                value=json.dumps({"llm_list": [{"model_id": 3, "default": True}], "auto_llm": {"model_id": 9}}),
            )
        )
        for key, tenant, model in [
            ("a", 101, ""),
            ("b", 101, ""),
            ("new", 101, ""),
            ("foreign", 202, ""),
            ("chosen", 101, "7"),
        ]:
            session.add(
                Assistant(
                    id=key,
                    tenant_id=tenant,
                    model_name=model,
                    prompt="preserve",
                    create_time=datetime(2026, 12, 15) if key == "new" else datetime(2026, 12, 1),
                )
            )
        await session.commit()
    read = AsyncMock(return_value={TargetKey("model", "3"): SimpleNamespace(online=True, model_type="llm")})
    monkeypatch.setattr(upgrade, "read_models", read)
    monkeypatch.setattr(upgrade, "notify_reference_sync", AsyncMock())

    async def run(ids=("a",), **kwargs):
        return await upgrade.restore_legacy_assistant_defaults(
            tenant_id=101, assistant_ids=ids, created_before=datetime(2026, 12, 14), session_factory=sessions, **kwargs
        )

    async def values():
        with bypass_tenant_filter():
            async with sessions() as session:
                return {
                    key: (await session.get(Assistant, key)).model_name
                    for key in ("a", "b", "new", "foreign", "chosen")
                }

    yield SimpleNamespace(run=run, values=values, read=read, sessions=sessions, engine=engine)
    await engine.dispose()


async def test_preview_apply_and_repeat_only_bind_the_original_default(recovery):
    preview = await recovery.run()
    assert preview["model_id"] == "3" and (await recovery.values())["a"] == ""
    await recovery.run(apply=True, expected_default_sha=preview["default_sha256"])
    assert await recovery.values() == {"a": "3", "b": "", "new": "", "foreign": "", "chosen": "7"}
    repeated = await recovery.run(apply=True, expected_default_sha=preview["default_sha256"])
    assert repeated["assistant_ids"] == [] and repeated["already_restored"] == ["a"]


@pytest.mark.parametrize("bad_id", ["new", "foreign", "chosen", "missing"])
async def test_ineligible_batch_rolls_back_without_changing_any_assistant(recovery, bad_id):
    preview = await recovery.run()
    with pytest.raises(ResourceReferenceInvalidError):
        await recovery.run(("a", bad_id), apply=True, expected_default_sha=preview["default_sha256"])
    assert (await recovery.values())["a"] == ""


async def test_changed_default_and_offline_model_are_rejected(recovery):
    preview = await recovery.run()
    with pytest.raises(ResourceReferenceInvalidError):
        await recovery.run(apply=True, expected_default_sha="stale")
    recovery.read.return_value = {TargetKey("model", "3"): SimpleNamespace(online=False, model_type="llm")}
    with pytest.raises(ResourceReferenceInvalidError):
        await recovery.run(apply=True, expected_default_sha=preview["default_sha256"])
    assert (await recovery.values())["a"] == ""


async def test_cancellation_rolls_back_native_transaction(recovery, monkeypatch):
    preview = await recovery.run(("a", "b"))
    original = upgrade.AssistantRepository.asave

    async def cancelled(self, session, row):
        await original(self, session, row)
        raise asyncio.CancelledError()

    monkeypatch.setattr(upgrade.AssistantRepository, "asave", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await recovery.run(("a", "b"), apply=True, expected_default_sha=preview["default_sha256"])
    assert (await recovery.values())["a"] == ""


async def test_preview_query_cost_grows_with_the_requested_ids(recovery):
    queries = []

    @event.listens_for(recovery.engine.sync_engine, "before_cursor_execute")
    def record(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    await recovery.run(("a",))
    first = len(queries)
    queries.clear()
    await recovery.run(("a", "b"))
    assert len(queries) == first + 1
