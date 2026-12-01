"""F027: the HTTP face and the abandoned-draft sweep.

Two things are easy to get wrong and both are silent:

* **Who may read a batch.** Its applicant, or an administrator — everyone else
  must get "not found", not "forbidden", because a 403 would confirm that a
  stranger's batch id exists.
* **Only drafts expire.** The specification keeps a *submitted* request alive
  forever (AC-26); a sweep that also revoked pending batches would destroy the
  one thing the approver was asked to decide about.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.approval import ApprovalRequestPermissionDeniedError
from bisheng.common.errcode.knowledge_space import (
    SpaceUploadRequestNotFoundError,
    SpaceUploadRequestNotWritableError,
)
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.api.endpoints import knowledge_upload_request as api
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository
from bisheng.worker.knowledge import upload_approval_cleanup as sweep

TENANT = 101
APPLICANT = 7
ADMIN = 1
STRANGER = 9


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: KnowledgeUploadApproval.__table__.create(conn, checkfirst=True))
    with bypass_tenant_filter():
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    await engine.dispose()


@pytest.fixture(autouse=True)
def feed_session(session, monkeypatch):
    """Point the API and the sweep at the test session."""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def factory():
        yield session

    monkeypatch.setattr(api, "_session_factory", lambda: factory)
    monkeypatch.setattr(sweep, "session_factory", lambda: factory)
    return session


def _user(user_id: int, *, admin=False, super_admin=False):
    return SimpleNamespace(
        user_id=user_id,
        user_name=f"user-{user_id}",
        tenant_id=TENANT,
        is_global_super=super_admin,
        is_admin=lambda: admin,
    )


_INSTANCE_SEQ = iter(range(9001, 9999))


async def _row(session, **overrides):
    values = {
        "tenant_id": TENANT,
        "space_id": 20,
        "applicant_user_id": APPLICANT,
        "applicant_user_name": "viewer-a",
        "batch_key": "batch-1",
        "instance_id": next(_INSTANCE_SEQ),
        "status": UploadApprovalStatus.PENDING,
        "file_count": 1,
        "total_bytes": 3,
        "file_manifest": [
            {
                "index": 0,
                "name": "a.md",
                "size": 3,
                "relative_path": "a.md",
                "state": "staged",
                "staged_object": "approval-staging/101/1/0-x-a.md",
            }
        ],
    }
    values.update(overrides)
    row = KnowledgeUploadApproval(**values)
    session.add(row)
    await session.flush()
    return row


async def _as_stranger(monkeypatch):
    async def not_admin(user_id, tenant_id):
        return False

    monkeypatch.setattr("bisheng.permission.application.is_tenant_admin", not_admin)


class TestReadOne:
    async def test_the_applicant_reads_their_own_batch(self, session):
        row = await _row(session)

        response = await api.read_upload_request(row.id, login_user=_user(APPLICANT))

        assert response.data["request_id"] == row.id
        assert response.data["status"] == UploadApprovalStatus.PENDING
        assert response.data["files"][0]["name"] == "a.md"
        assert response.data["done_count"] == 0

    async def test_a_stranger_is_told_it_does_not_exist(self, session, monkeypatch):
        await _as_stranger(monkeypatch)
        row = await _row(session)

        with pytest.raises(SpaceUploadRequestNotFoundError) as raised:
            await api.read_upload_request(row.id, login_user=_user(STRANGER))

        assert raised.value.Code == 18084

    async def test_a_tenant_admin_may_read_any_batch(self, session):
        row = await _row(session)

        response = await api.read_upload_request(row.id, login_user=_user(ADMIN, admin=True))

        assert response.data["request_id"] == row.id

    async def test_another_tenants_batch_is_invisible(self, session):
        row = await _row(session, tenant_id=TENANT + 1)

        with pytest.raises(SpaceUploadRequestNotFoundError):
            await api.read_upload_request(row.id, login_user=_user(APPLICANT))


class TestBacklog:
    async def test_the_backlog_lists_open_batches_oldest_first_with_waiting_time(self, session):
        base = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
        await _row(session, batch_key="b-new", create_time=base + timedelta(hours=2))
        await _row(session, batch_key="b-old", create_time=base, status=UploadApprovalStatus.EXCEPTION)
        await _row(session, batch_key="b-done", create_time=base, status=UploadApprovalStatus.EXECUTED)

        response = await api.list_upload_request_backlog(login_user=_user(ADMIN, admin=True), limit=10)

        keys = [item["status"] for item in response.data["items"]]
        assert keys == [UploadApprovalStatus.EXCEPTION, UploadApprovalStatus.PENDING]
        assert all("waiting_seconds" in item for item in response.data["items"])

    async def test_a_stranger_may_not_read_the_backlog(self, session, monkeypatch):
        await _as_stranger(monkeypatch)

        with pytest.raises(ApprovalRequestPermissionDeniedError):
            await api.list_upload_request_backlog(login_user=_user(STRANGER))

    async def test_a_cancelled_batch_leaves_the_backlog(self, session):
        row = await _row(session)
        await UploadApprovalRepository().acas_status(
            session,
            tenant_id=TENANT,
            request_id=row.id,
            expect=UploadApprovalStatus.PENDING,
            to=UploadApprovalStatus.CANCELLED,
        )

        response = await api.list_upload_request_backlog(login_user=_user(ADMIN, admin=True))

        assert response.data["items"] == []


class FakeStaging:
    def __init__(self):
        self.deleted: list[tuple[int, int]] = []

    async def delete_batch(self, *, tenant_id, request_id, manifest):
        self.deleted.append((tenant_id, request_id))
        return len(manifest or ())


class TestCancel:
    async def test_an_admin_can_end_a_pending_batch(self, session, monkeypatch):
        calls: list[dict] = []

        async def cancel_instance(**kwargs):
            calls.append(kwargs)

        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_center_service.ApprovalCenterService.cancel_instance_by_business",
            cancel_instance,
        )
        row = await _row(session)

        response = await api.cancel_upload_request(
            row.id, api.UploadRequestCancel(reason="管理员取消"), login_user=_user(ADMIN, admin=True)
        )

        assert response.data["status"] == UploadApprovalStatus.CANCELLED
        assert calls == [
            {
                "instance_id": row.instance_id,
                "reason": "管理员取消",
                "operator_user_id": ADMIN,
                "operator_user_name": "user-1",
            }
        ]

    async def test_a_draft_is_closed_without_touching_the_approval_centre(self, session, monkeypatch):
        from bisheng.knowledge.application import upload_approval_staging

        deleted: list[tuple] = []

        async def delete_batch(*, tenant_id, request_id, manifest):
            deleted.append((tenant_id, request_id))
            return len(manifest or ())

        def forbidden(**kwargs):
            raise AssertionError("a draft has no instance to cancel")

        monkeypatch.setattr(upload_approval_staging, "delete_batch", delete_batch)
        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_center_service.ApprovalCenterService.cancel_instance_by_business",
            forbidden,
        )
        row = await _row(session, status=UploadApprovalStatus.DRAFT, instance_id=None, batch_key="draft-cancel")

        response = await api.cancel_upload_request(
            row.id, api.UploadRequestCancel(reason="放弃"), login_user=_user(ADMIN, admin=True)
        )

        assert response.data["status"] == UploadApprovalStatus.CANCELLED
        reloaded = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=row.id)
        assert reloaded.status == UploadApprovalStatus.CANCELLED
        assert deleted == [(TENANT, row.id)]

    async def test_an_executed_batch_cannot_be_cancelled(self, session):
        row = await _row(session, batch_key="done", status=UploadApprovalStatus.EXECUTED)

        with pytest.raises(SpaceUploadRequestNotWritableError):
            await api.cancel_upload_request(
                row.id, api.UploadRequestCancel(reason="too late"), login_user=_user(ADMIN, admin=True)
            )

    async def test_a_non_admin_cannot_cancel_someone_elses_batch(self, session, monkeypatch):
        await _as_stranger(monkeypatch)
        row = await _row(session)

        with pytest.raises(ApprovalRequestPermissionDeniedError):
            await api.cancel_upload_request(row.id, api.UploadRequestCancel(reason="nope"), login_user=_user(STRANGER))


class TestDraftSweep:
    async def test_an_abandoned_draft_is_discarded_and_its_bytes_released(self, session):
        base = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
        draft = await _row(session, batch_key="draft-old", status=UploadApprovalStatus.DRAFT, create_time=base)
        staging = FakeStaging()

        removed = await sweep.purge_tenant(TENANT, before=base + timedelta(days=1), staging=staging)

        assert removed == 1
        reloaded = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=draft.id)
        assert reloaded.status == UploadApprovalStatus.DISCARDED
        assert staging.deleted == [(TENANT, draft.id)]

    async def test_a_fresh_draft_is_left_alone(self, session):
        now = datetime(2026, 1, 5, tzinfo=UTC).replace(tzinfo=None)
        await _row(session, batch_key="draft-new", status=UploadApprovalStatus.DRAFT, create_time=now)
        staging = FakeStaging()

        removed = await sweep.purge_tenant(TENANT, before=now - timedelta(hours=1), staging=staging)

        assert removed == 0
        assert staging.deleted == []

    async def test_a_submitted_batch_never_expires(self, session):
        """AC-26: waiting for a human is not abandonment."""
        base = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
        pending = await _row(session, batch_key="pending-old", create_time=base)
        staging = FakeStaging()

        removed = await sweep.purge_tenant(TENANT, before=base + timedelta(days=30), staging=staging)

        assert removed == 0
        reloaded = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=pending.id)
        assert reloaded.status == UploadApprovalStatus.PENDING
        assert staging.deleted == []

    async def test_the_sweep_is_idempotent(self, session):
        base = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
        await _row(session, batch_key="draft-old", status=UploadApprovalStatus.DRAFT, create_time=base)
        staging = FakeStaging()
        before = base + timedelta(days=1)

        assert await sweep.purge_tenant(TENANT, before=before, staging=staging) == 1
        assert await sweep.purge_tenant(TENANT, before=before, staging=staging) == 0
        assert len(staging.deleted) == 1
