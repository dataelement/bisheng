"""Assistant-only compatibility refresh and native CLI pool ownership."""

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.mark.parametrize("failure", [None, RuntimeError, asyncio.CancelledError])
@pytest.mark.parametrize("restore", [False, True])
async def test_cli_closes_its_native_pool_on_success_error_and_cancel(tmp_path, monkeypatch, failure, restore):
    from datetime import datetime

    import scripts.refresh_assistant_model_references as command
    from bisheng.assistant.application import legacy_default_upgrade as legacy
    from bisheng.core.context import manager as context_module
    from bisheng.core.database.manager import DatabaseManager
    from bisheng.llm.application import assistant_reference_upgrade as owner

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'cli.sqlite'}")
    loop = asyncio.get_running_loop()
    events = []

    @event.listens_for(engine.sync_engine, "close")
    def disconnected(connection, record):
        events.append(("disconnect", asyncio.get_running_loop()))

    async def close():
        events.append(("close", asyncio.get_running_loop()))
        await engine.dispose()

    # Replace the external connection factory with a real local driver/pool.
    async def initialize(self):
        assert self.database_url
        return SimpleNamespace(close=close)

    async def refresh(**kwargs):
        expected = {"tenant_id": 101, "apply": False}
        if restore:
            expected.update(assistant_ids=["a"], created_before=datetime(2026, 12, 14), expected_default_sha=None)
        assert kwargs == expected
        async with engine.connect() as connection:
            assert (await connection.execute(text("select 1"))).scalar_one() == 1
        if failure:
            raise failure()
        return {"apply": False}

    monkeypatch.setattr(DatabaseManager, "_async_initialize", initialize)
    monkeypatch.setattr(context_module, "app_context", context_module.ApplicationContextManager())
    monkeypatch.setattr(owner, "refresh_assistant_default", refresh)
    monkeypatch.setattr(legacy, "restore_legacy_assistant_defaults", refresh)
    args = SimpleNamespace(tenant_id=101, apply=False)
    if restore:
        args.restore_assistant_id, args.created_before, args.expected_default_sha = ["a"], datetime(2026, 12, 14), None
    if failure:
        with pytest.raises(failure):
            await command.run(args)
    else:
        assert await command.run(args) == {"apply": False}
    assert [name for name, _ in events] == ["close", "disconnect"]
    assert all(observed is loop for _, observed in events)


async def test_upgrade_defaults_to_read_only_and_apply_is_limited_to_one_source(monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.llm.application import assistant_reference_upgrade as owner

    payload = '{"llm_list":[{"model_id":22}],"auto_llm":{"model_id":11}}'
    record = SimpleNamespace(payload_json=payload)
    original = get_current_tenant_id()

    @asynccontextmanager
    async def sessions():
        assert get_current_tenant_id() == 101
        yield object()

    read = AsyncMock(return_value=record)
    sync = AsyncMock(return_value={"targets": 1})
    monkeypatch.setattr(owner.ModelDefaultRepository, "aget_own", read)
    monkeypatch.setattr(owner, "refresh_root", sync)
    dry = await owner.refresh_assistant_default(tenant_id=101, session_factory=sessions)
    assert dry["remaining_model_slots"] == ["auto_llm.model_id"]
    sync.assert_not_awaited()
    for _ in range(2):
        await owner.refresh_assistant_default(tenant_id=101, apply=True, session_factory=sessions)
    assert sync.await_count == 2
    assert all(call.args == (101, "model_default", "assistant_llm") for call in sync.await_args_list)
    assert record.payload_json == payload and get_current_tenant_id() == original


async def test_native_refresh_removes_retired_hints_without_changing_any_default(runtime_db, runtime_context):
    import json

    from sqlmodel import Session, SQLModel, select

    from bisheng.database.models.tenant import Tenant
    from bisheng.llm.application.assistant_reference_upgrade import refresh_assistant_default
    from bisheng.llm.domain.models.llm_server import LLMModel, LLMServer
    from bisheng.llm.domain.models.tenant_system_model_config import TenantSystemModelConfig
    from bisheng.resource_reference.domain.models.business_reference_set import BusinessReferenceSet
    from bisheng.resource_reference.domain.models.business_resource_reference import BusinessResourceReference

    tables = [Tenant, LLMServer, LLMModel, TenantSystemModelConfig, BusinessReferenceSet, BusinessResourceReference]
    SQLModel.metadata.create_all(runtime_db.engine, tables=[table.__table__ for table in tables])
    payloads = {
        "assistant_llm": json.dumps({"llm_list": [{"model_id": 2, "legacy": "retained"}], "auto_llm": {"model_id": 1}}),
        **dict.fromkeys(("linsight_llm", "knowledge_llm", "workflow_llm", "evaluation_llm"), "{}"),
    }
    with Session(runtime_db.engine) as session:
        session.add(Tenant(id=101, tenant_name="Native test", tenant_code="e2e-native-assistant"))
        session.add(LLMServer(id=1, tenant_id=101, name="Provider", type="openai", config={}))
        for number in (1, 2):
            session.add(LLMModel(id=number, tenant_id=101, server_id=1, model_name=f"Model {number}", model_type="llm"))
        for key, value in payloads.items():
            session.add(TenantSystemModelConfig(tenant_id=101, key=key, value=value))
            session.add(
                BusinessResourceReference(
                    tenant_id=101,
                    source_type="model_default",
                    source_id=key,
                    source_version="current",
                    source_revision=1,
                    slot_key="llm_list.2.model_id",
                    target_type="model",
                    target_id="2",
                    target_tenant_id=101,
                )
            )
        session.commit()
    report = await refresh_assistant_default(tenant_id=101, session_factory=runtime_db.sessions)
    assert report["apply"] is False and report["remaining_model_slots"] == ["auto_llm.model_id"]
    for _ in range(2):
        await refresh_assistant_default(tenant_id=101, apply=True, session_factory=runtime_db.sessions)
        with Session(runtime_db.engine) as session:
            assert {row.key: row.value for row in session.exec(select(TenantSystemModelConfig)).all()} == payloads
            hints = session.exec(select(BusinessResourceReference)).all()
            assert {(row.slot_key, row.target_id) for row in hints if row.source_id == "assistant_llm"} == {
                ("auto_llm.model_id", "1")
            }
            assert {
                (row.source_id, row.slot_key, row.target_id) for row in hints if row.source_id != "assistant_llm"
            } == {(key, "llm_list.2.model_id", "2") for key in payloads if key != "assistant_llm"}
