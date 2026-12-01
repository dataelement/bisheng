"""F027: the application must work with **only** `space` injected.

The endpoint builds it as `UploadApprovalSubmitApplication(space=space)` — every
other collaborator (staging, scenario repo, gate, lookups, quota check) is an
optional injection resolved lazily. A defect slipped through exactly here:
`put_item` dereferenced `self._staging` directly, which is `None` unless a test
injected it, so the first real upload failed with
`'NoneType' object has no attribute 'put_item'` while every test was green.

These tests therefore inject **nothing** and drive the real code paths with only
the module-level collaborators patched — the same shape as production.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.application import upload_approval_staging
from bisheng.knowledge.application import upload_approval_submit as submit_mod
from bisheng.knowledge.application.upload_approval_submit import UploadApprovalSubmitApplication
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
)

TENANT = 101
SPACE = 20
APPLICANT = 7
ITEMS = [{"index": 0, "name": "a.png", "size": 3, "sha256": "a" * 64, "relative_path": "a.png"}]


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: KnowledgeUploadApproval.__table__.create(conn, checkfirst=True))
    with bypass_tenant_filter():
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    await engine.dispose()


def _space():
    return SimpleNamespace(
        login_user=SimpleNamespace(user_id=APPLICANT, user_name="viewer-a", tenant_id=TENANT),
        async_check=None,
    )


class ViewerSpace:
    """Only the two methods the application calls on the space service."""

    login_user = SimpleNamespace(user_id=APPLICANT, user_name="viewer-a", tenant_id=TENANT)

    async def _check_action(self, resource_type, resource_id, action):
        return action == "visible"

    async def _require_action(self, resource_type, resource_id, action):
        from bisheng.common.errcode.knowledge_space import SpacePermissionDeniedError

        if not await self._check_action(resource_type, resource_id, action):
            raise SpacePermissionDeniedError()

    async def _get_folder_for_action(self, space_id, folder_id):
        return SimpleNamespace(id=folder_id, knowledge_id=space_id, file_level_path="", level=0)


@pytest.fixture()
def production_shape(session, monkeypatch):
    """Patch only the module-level collaborators — never the object under test."""
    from contextlib import asynccontextmanager

    put_calls: list[dict] = []

    # The ambient `settings` mock cannot answer `get_from_db('env')`, so the
    # per-file size policy would raise before reaching anything under test.
    monkeypatch.setattr("bisheng.knowledge.domain.upload_file_size.get_upload_size_limits_mb", lambda: (10, 10))

    @asynccontextmanager
    async def factory():
        yield session

    async def put_item(**kwargs):
        body = b""
        async for chunk in kwargs["chunks"]:
            body += chunk
        put_calls.append({**kwargs, "body": body})
        return f"approval-staging/{kwargs['tenant_id']}/{kwargs['request_id']}/0-x-a.png"

    async def delete_batch(**kwargs):
        return 0

    # These are the names `_staging_service()` resolves to, i.e. what production
    # would call — patching them proves the accessor actually reaches them.
    monkeypatch.setattr(upload_approval_staging, "put_item", put_item)
    monkeypatch.setattr(upload_approval_staging, "delete_batch", delete_batch)

    monkeypatch.setattr(submit_mod, "_quota_check", None, raising=False)
    monkeypatch.setattr(
        submit_mod,
        "_load_space_row",
        AsyncMock(return_value=SimpleNamespace(id=SPACE, name="测试-本地", type=3, tenant_id=TENANT)),
    )
    monkeypatch.setattr(submit_mod, "_load_department_space", AsyncMock(return_value=None))
    monkeypatch.setattr(submit_mod, "_precheck_upload_quota", AsyncMock(return_value=None))
    monkeypatch.setattr(submit_mod, "_send_approver_notification", AsyncMock(return_value=None))

    async def scenario_repo_get(tenant_id, code):
        return SimpleNamespace(id=5, scenario_code=code, enabled=True)

    monkeypatch.setattr(
        "bisheng.approval.domain.repositories.approval_scenario_repository.ApprovalScenarioRepository.get_scenario_by_code",
        staticmethod(scenario_repo_get),
    )
    put_calls.clear()
    return SimpleNamespace(session=session, put_calls=put_calls)


def _application():
    """Exactly what the endpoint builds: nothing but the space service."""
    app = UploadApprovalSubmitApplication(space=ViewerSpace())
    app._session_factory = None  # falls back to the module helper, patched below
    return app


def test_the_default_staging_resolves_to_the_real_module():
    from bisheng.knowledge.application import upload_approval_staging as module

    app = UploadApprovalSubmitApplication(space=ViewerSpace())

    assert app._staging_service() is module


def test_the_default_scenario_repository_is_a_real_repository():
    app = UploadApprovalSubmitApplication(space=ViewerSpace())

    from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository

    assert isinstance(app._scenario(), ApprovalScenarioRepository)


async def test_a_batch_can_be_declared_and_filled_without_any_injection(production_shape, monkeypatch):
    """The regression: `put_item` used to dereference a None staging client."""
    from bisheng.core.database import get_async_db_session

    monkeypatch.setattr("bisheng.core.database.get_async_db_session", _factory(production_shape.session))
    app = _application()

    created = await app.create_request(space_id=SPACE, parent_id=None, batch_key="batch-default-1", items=ITEMS)
    assert created["request_id"] > 0

    async def chunks():
        yield b"abc"

    result = await app.put_item(
        request_id=created["request_id"],
        index=0,
        file_name="a.png",
        size=3,
        sha256="a" * 64,
        chunks=chunks(),
    )

    assert result["state"] == UploadApprovalItemState.STAGED
    # It reached the real staging module, not a None placeholder.
    assert len(production_shape.put_calls) == 1
    assert production_shape.put_calls[0]["body"] == b"abc"
    _ = get_async_db_session


async def test_submit_works_without_an_injected_gate(production_shape, monkeypatch):
    """`_build_gate()` must produce a usable gate when no gate was injected.

    Only the network-facing part of the gate is stubbed (`request_or_pass`); the
    object itself is the real one the endpoint would build.
    """
    from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision
    from bisheng.approval.domain.services.approval_gate import ApprovalGate

    monkeypatch.setattr("bisheng.core.database.get_async_db_session", _factory(production_shape.session))
    app = _application()
    created = await app.create_request(space_id=SPACE, parent_id=None, batch_key="batch-default-2", items=ITEMS)

    async def chunks():
        yield b"abc"

    await app.put_item(
        request_id=created["request_id"],
        index=0,
        file_name="a.png",
        size=3,
        sha256="a" * 64,
        chunks=chunks(),
    )

    # The gate the application builds by default must be a real ApprovalGate that
    # knows this scenario's handler.
    gate = app._build_gate()
    assert isinstance(gate, ApprovalGate)
    handler = await gate.registry.get_handler("knowledge_space_upload_request")
    assert handler.scenario_code == "knowledge_space_upload_request"

    seen: list[object] = []

    async def request_or_pass(req):
        seen.append(req)
        return SimpleNamespace(
            decision=ApprovalGateDecision.PENDING, instance_id=9001, task_ids=[], exception_type=None
        )

    monkeypatch.setattr(gate, "request_or_pass", request_or_pass)
    monkeypatch.setattr(app, "_build_gate", lambda: gate)

    submitted = await app.submit(request_id=created["request_id"])

    assert submitted["status"] == "pending"
    assert len(seen) == 1
    # The payload is the one the handler renders — not a stub.
    assert seen[0].payload_snapshot["space_id"] == SPACE


def _factory(session):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def factory():
        yield session

    return factory
