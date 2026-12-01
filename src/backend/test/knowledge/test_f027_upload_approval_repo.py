"""F027: the staging ledger's own guarantees.

Runs with the tenant listener bypassed on purpose: every repository lookup takes
``tenant_id`` explicitly, so the assertions check the repository rather than the
global ORM event filter (which would make the result depend on test ordering).
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

TENANT = 101
OTHER_TENANT = 202
APPLICANT = 7
OTHER_APPLICANT = 8


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: KnowledgeUploadApproval.__table__.create(conn, checkfirst=True))
    with bypass_tenant_filter():
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    await engine.dispose()


def make_row(**overrides) -> KnowledgeUploadApproval:
    data = {
        "tenant_id": TENANT,
        "space_id": 11,
        "parent_id": None,
        "applicant_user_id": APPLICANT,
        "applicant_user_name": "viewer-a",
        "batch_key": "batch-1",
        "status": UploadApprovalStatus.DRAFT,
        "file_count": 1,
        "total_bytes": 10,
        "file_manifest": [
            {
                "index": 0,
                "name": "a.md",
                "size": 10,
                "sha256": "a" * 64,
                "relative_path": "a.md",
                "staged_object": "approval-staging/101/1/0-aaaaaaaa-a.md",
                "state": UploadApprovalItemState.STAGED,
            }
        ],
    }
    data.update(overrides)
    return KnowledgeUploadApproval(**data)


@pytest.fixture()
def repo():
    return UploadApprovalRepository()


async def test_create_assigns_id_and_is_found_by_batch_key(session, repo):
    with bypass_tenant_filter():
        row = await repo.acreate(session, make_row())
        assert isinstance(row.id, int) and row.id > 0

        found = await repo.afind_by_batch_key(
            session, tenant_id=TENANT, applicant_user_id=APPLICANT, batch_key="batch-1"
        )
        assert found is not None and found.id == row.id
        assert await repo.afind_by_id(session, tenant_id=TENANT, request_id=row.id) is not None


async def test_batch_key_is_unique_per_applicant(session, repo):
    with bypass_tenant_filter():
        await repo.acreate(session, make_row())
        with pytest.raises(IntegrityError):
            await repo.acreate(session, make_row())
        await session.rollback()


async def test_another_applicant_may_reuse_the_same_batch_key(session, repo):
    with bypass_tenant_filter():
        first = await repo.acreate(session, make_row())
        second = await repo.acreate(session, make_row(applicant_user_id=OTHER_APPLICANT))
        assert first.id != second.id


async def test_lookups_never_cross_tenants(session, repo):
    with bypass_tenant_filter():
        row = await repo.acreate(session, make_row(instance_id=9001))
        assert await repo.afind_by_id(session, tenant_id=OTHER_TENANT, request_id=row.id) is None
        assert await repo.afind_by_instance(session, tenant_id=OTHER_TENANT, instance_id=9001) is None
        assert (
            await repo.afind_by_batch_key(
                session, tenant_id=OTHER_TENANT, applicant_user_id=APPLICANT, batch_key="batch-1"
            )
            is None
        )


async def test_bind_instance_only_from_draft(session, repo):
    with bypass_tenant_filter():
        row = await repo.acreate(session, make_row())
        assert await repo.abind_instance(
            session, request_id=row.id, instance_id=9001, status=UploadApprovalStatus.PENDING
        )
        assert not await repo.abind_instance(
            session, request_id=row.id, instance_id=9002, status=UploadApprovalStatus.PENDING
        )
        bound = await repo.afind_by_instance(session, tenant_id=TENANT, instance_id=9001)
        assert bound is not None and bound.status == UploadApprovalStatus.PENDING


async def test_cas_status_refuses_a_stale_expectation(session, repo):
    with bypass_tenant_filter():
        row = await repo.acreate(session, make_row())
        assert await repo.acas_status(
            session,
            tenant_id=TENANT,
            request_id=row.id,
            expect=UploadApprovalStatus.DRAFT,
            to=UploadApprovalStatus.EXECUTING,
        )
        assert not await repo.acas_status(
            session,
            tenant_id=TENANT,
            request_id=row.id,
            expect=UploadApprovalStatus.DRAFT,
            to=UploadApprovalStatus.EXECUTED,
        )
        assert await repo.acas_status(
            session,
            tenant_id=TENANT,
            request_id=row.id,
            expect=(UploadApprovalStatus.EXECUTING, UploadApprovalStatus.FAILED),
            to=UploadApprovalStatus.EXECUTED,
            error_summary=None,
        )


async def test_mark_item_records_progress_without_touching_siblings(session, repo):
    with bypass_tenant_filter():
        manifest = [
            {"index": 0, "name": "a.md", "state": UploadApprovalItemState.STAGED},
            {"index": 1, "name": "b.md", "state": UploadApprovalItemState.STAGED},
        ]
        row = await repo.acreate(session, make_row(file_manifest=manifest))
        assert await repo.amark_item(
            session, tenant_id=TENANT, request_id=row.id, index=1, state=UploadApprovalItemState.DONE, file_id=55
        )
        assert not await repo.amark_item(
            session, tenant_id=TENANT, request_id=row.id, index=9, state=UploadApprovalItemState.DONE
        )
        reloaded = await repo.afind_by_id(session, tenant_id=TENANT, request_id=row.id)
        assert reloaded.file_manifest[0]["state"] == UploadApprovalItemState.STAGED
        assert reloaded.file_manifest[1] == {
            "index": 1,
            "name": "b.md",
            "state": UploadApprovalItemState.DONE,
            "file_id": 55,
        }


async def test_open_count_covers_in_flight_states_only(session, repo):
    with bypass_tenant_filter():
        await repo.acreate(session, make_row(batch_key="b-draft"))
        await repo.acreate(session, make_row(batch_key="b-pending", status=UploadApprovalStatus.PENDING))
        await repo.acreate(session, make_row(batch_key="b-failed", status=UploadApprovalStatus.FAILED))
        await repo.acreate(session, make_row(batch_key="b-rejected", status=UploadApprovalStatus.REJECTED))
        await repo.acreate(session, make_row(batch_key="b-other", applicant_user_id=OTHER_APPLICANT))

        assert await repo.acount_open_by_applicant(session, tenant_id=TENANT, applicant_user_id=APPLICANT) == 3


async def test_backlog_is_oldest_first_and_paginates_by_cursor(session, repo):
    with bypass_tenant_filter():
        base = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
        for offset, status in enumerate(
            (UploadApprovalStatus.PENDING, UploadApprovalStatus.EXCEPTION, UploadApprovalStatus.PENDING)
        ):
            await repo.acreate(
                session,
                make_row(
                    batch_key=f"b-{offset}",
                    status=status,
                    create_time=base + timedelta(minutes=offset),
                ),
            )
        await repo.acreate(
            session, make_row(batch_key="b-rejected", status=UploadApprovalStatus.REJECTED, create_time=base)
        )

        statuses = (UploadApprovalStatus.PENDING, UploadApprovalStatus.EXCEPTION)
        page = await repo.alist_backlog(session, tenant_id=TENANT, statuses=statuses, limit=2)
        assert [row.batch_key for row in page] == ["b-0", "b-1"]

        cursor = (page[-1].create_time, page[-1].id)
        rest = await repo.alist_backlog(session, tenant_id=TENANT, statuses=statuses, after=cursor, limit=2)
        assert [row.batch_key for row in rest] == ["b-2"]


async def test_expired_drafts_exclude_submitted_batches(session, repo):
    with bypass_tenant_filter():
        old = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
        fresh = datetime(2026, 1, 20, tzinfo=UTC).replace(tzinfo=None)
        await repo.acreate(session, make_row(batch_key="draft-old", create_time=old))
        await repo.acreate(session, make_row(batch_key="draft-new", create_time=fresh))
        await repo.acreate(
            session, make_row(batch_key="pending-old", create_time=old, status=UploadApprovalStatus.PENDING)
        )

        expired = await repo.alist_expired_drafts(
            session, tenant_id=TENANT, before=datetime(2026, 1, 10, tzinfo=UTC).replace(tzinfo=None)
        )
        assert [row.batch_key for row in expired] == ["draft-old"]
