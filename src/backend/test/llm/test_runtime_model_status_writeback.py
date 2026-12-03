"""Runtime health observations keep owner isolation without replacing call results."""

from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session, create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, StatusEnum
from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    get_admin_scope_tenant_id,
    get_current_tenant_id,
    get_is_management_api,
    management_tenant_scope,
    tenant_execution_scope,
)
from bisheng.knowledge.domain.models.knowledge_operation_plan import KnowledgeOperationPlan
from bisheng.llm.domain import utils
from bisheng.llm.domain.llm.base import BishengBase
from bisheng.llm.domain.models import llm_server as dao_module
from bisheng.llm.domain.models.llm_server import LLMModel, LLMServer


@pytest.fixture
def caller_scope(tenant_context):
    from bisheng.core.database.tenant_filter import register_tenant_filter_events

    tenant_context(69)
    register_tenant_filter_events()


@pytest.fixture
async def status_db(monkeypatch, tmp_path, caller_scope):
    path = tmp_path / "runtime-health.sqlite"
    engine = create_engine(f"sqlite:///{path}")
    for table in (LLMServer.__table__, LLMModel.__table__, KnowledgeOperationPlan.__table__):
        table.create(engine)
    with bypass_tenant_filter(), Session(engine) as session:
        for owner, model_id, server_id in [(1, 933, 337), (69, 934, 338)]:
            session.add(LLMServer(id=server_id, tenant_id=owner, name=f"provider-{owner}", type="openai"))
            session.add(
                LLMModel(
                    id=model_id,
                    tenant_id=owner,
                    server_id=server_id,
                    model_name=f"model-{owner}",
                    model_type="llm",
                    online=True,
                    status=1,
                )
            )
        session.commit()
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    writes = []

    def record(_connection, _cursor, statement, parameters, _context, _many):
        if statement.startswith("UPDATE llm_model"):
            writes.append((statement, parameters, get_current_tenant_id(), get_is_management_api()))

    event.listen(engine, "before_cursor_execute", record)
    event.listen(async_engine.sync_engine, "before_cursor_execute", record)

    @contextmanager
    def sync_sessions():
        with Session(engine) as session:
            yield session

    @asynccontextmanager
    async def async_sessions():
        async with AsyncSession(async_engine) as session:
            yield session

    monkeypatch.setattr(dao_module, "get_sync_db_session", sync_sessions)
    monkeypatch.setattr(dao_module, "get_async_db_session", async_sessions)

    def snapshot(owner):
        model_id, server_id = (933, 337) if owner == 1 else (934, 338)
        with tenant_execution_scope(owner), Session(engine) as session:
            model = session.get(LLMModel, model_id)
            server = session.get(LLMServer, server_id)
        return BishengBase.get_class_instance_from_snapshot(
            model_info=model,
            server_info=server,
            app_id="assistant",
            app_name="Assistant",
            app_type=ApplicationTypeEnum.ASSISTANT,
            user_id=191,
        )

    def saved(model_id=933):
        with bypass_tenant_filter(), Session(engine) as session:
            return session.get(LLMModel, model_id)

    try:
        yield SimpleNamespace(engine=engine, snapshot=snapshot, saved=saved, writes=writes)
    finally:
        await async_engine.dispose()
        engine.dispose()


@pytest.mark.parametrize("owner", [1, 69])
@pytest.mark.parametrize("asynchronous", [False, True])
async def test_health_write_uses_model_owner_and_restores_caller(status_db, owner, asynchronous):
    model = status_db.snapshot(owner)
    with management_tenant_scope(69):
        if asynchronous:
            await model.update_model_status(0)
        else:
            model.sync_update_model_status(0)
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
        assert get_is_management_api()
    saved = status_db.saved(model.model_id)
    assert saved.status == model.model_info.status == 0
    assert saved.status_update_time is not None
    assert saved.online is True
    assert len(status_db.writes) == 1
    sql, parameters, scope, management = status_db.writes[0]
    assert "llm_model.tenant_id = ?" in sql and "llm_model.server_id = ?" in sql
    assert tuple(parameters[-3:]) == (model.model_id, owner, model.model_info.server_id)
    assert scope == owner and management is False


@pytest.fixture
def invocation_side_effects(monkeypatch):
    records = []

    def telemetry(_self, _started, _ended, _ttft, status, *args, **kwargs):
        records.append((get_current_tenant_id(), get_admin_scope_tenant_id(), status))

    monkeypatch.setattr(utils, "refresh_provider_daily_limit", MagicMock())
    monkeypatch.setattr(utils, "refresh_provider_daily_limit_async", AsyncMock())
    monkeypatch.setattr(utils, "sync_bisheng_model_limit_check", MagicMock())
    monkeypatch.setattr(utils, "bisheng_model_limit_check", AsyncMock())
    monkeypatch.setattr(utils, "upload_telemetry_log", telemetry)
    return records


async def test_stream_success_with_shared_model_reaches_real_owner_status_write(status_db, invocation_side_effects):
    model = status_db.snapshot(1)

    @utils.wrapper_bisheng_model_generator_async
    async def stream(self):
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
        yield "first"
        yield "second"

    with management_tenant_scope(69):
        assert [part async for part in stream(model)] == ["first", "second"]
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
    assert status_db.saved().status == model.model_info.status == 0
    assert invocation_side_effects == [(69, 69, StatusEnum.SUCCESS)]


async def test_provider_error_updates_root_health_without_replacing_the_error(status_db, invocation_side_effects):
    model = status_db.snapshot(1)
    model.model_info.status = 0
    with bypass_tenant_filter(), Session(status_db.engine) as session:
        row = session.get(LLMModel, 933)
        row.status = 0
        session.add(row)
        session.commit()
    status_db.writes.clear()
    provider_error = RuntimeError("provider unavailable")

    @utils.wrapper_bisheng_model_generator_async
    async def stream(self):
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
        yield "partial"
        raise provider_error

    parts = []
    with management_tenant_scope(69):
        with pytest.raises(RuntimeError) as caught:
            async for part in stream(model):
                parts.append(part)
        assert caught.value is provider_error
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
    assert parts == ["partial"]
    saved = status_db.saved()
    assert saved.status == model.model_info.status == 1
    assert saved.remark == "model=model-1: provider unavailable"
    assert len(status_db.writes) == 1 and status_db.writes[0][2:] == (1, False)
    assert invocation_side_effects == [(69, 69, StatusEnum.FAILED)]


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_changed_parent_does_not_stamp_model_or_in_memory_snapshot(status_db, asynchronous):
    model = status_db.snapshot(1)
    with bypass_tenant_filter(), Session(status_db.engine) as session:
        row = session.get(LLMModel, 933)
        session.add(LLMServer(id=339, tenant_id=1, name="replacement", type="openai"))
        row.server_id = 339
        session.add(row)
        session.commit()
    with management_tenant_scope(69):
        if asynchronous:
            await model.update_model_status(0)
        else:
            model.sync_update_model_status(0)
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
    assert status_db.saved().status == model.model_info.status == 1


@pytest.mark.parametrize("changed", ["owner", "deleted", "busy"])
@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("mode", ["sync", "async", "sync_stream", "async_stream"])
async def test_status_guard_failure_keeps_call_result_or_original_provider_error(
    status_db,
    invocation_side_effects,
    monkeypatch,
    changed,
    fails,
    mode,
):
    from bisheng.llm.domain.llm import base

    model = status_db.snapshot(1)
    if fails:
        model.model_info.status = 0
    with bypass_tenant_filter(), Session(status_db.engine) as session:
        row = session.get(LLMModel, 933)
        if changed == "owner":
            row.tenant_id = 70
            session.add(row)
        elif changed == "deleted":
            session.delete(row)
        else:
            session.add(
                KnowledgeOperationPlan(
                    tenant_id=1,
                    actor_user_id=191,
                    operation="model_share_server",
                    operation_id="pending-provider-operation",
                    request_hash="pending-provider-operation",
                    plan_digest="pending-provider-operation",
                    expires_at=datetime.now() + timedelta(minutes=5),
                    model_server_id=337,
                    model_execution_state="PREPARING",
                )
            )
        session.commit()
    status_db.writes.clear()
    log = MagicMock()
    monkeypatch.setattr(base, "logger", log)
    provider_error = RuntimeError("provider failure")

    def value():
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
        if fails:
            raise provider_error
        return "result"

    @utils.wrapper_bisheng_model_limit_check
    def sync_call(self):
        return value()

    @utils.wrapper_bisheng_model_limit_check_async
    async def async_call(self):
        return value()

    @utils.wrapper_bisheng_model_generator
    def sync_stream(self):
        yield "partial"
        value()

    @utils.wrapper_bisheng_model_generator_async
    async def async_stream(self):
        yield "partial"
        value()

    parts = []

    async def invoke():
        if mode == "sync":
            parts.append(sync_call(model))
        elif mode == "async":
            parts.append(await async_call(model))
        elif mode == "sync_stream":
            parts.extend(sync_stream(model))
        else:
            async for part in async_stream(model):
                parts.append(part)

    with management_tenant_scope(69):
        if fails:
            with pytest.raises(RuntimeError) as caught:
                await invoke()
            assert caught.value is provider_error
        else:
            await invoke()
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 69
    assert parts == (["partial"] if mode.endswith("stream") else [] if fails else ["result"])
    assert model.model_info.status == (0 if fails else 1)
    log.exception.assert_called_once()
    assert not status_db.writes
    assert invocation_side_effects == [(69, 69, StatusEnum.FAILED if fails else StatusEnum.SUCCESS)]
