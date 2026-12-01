"""F027: an approver must be able to open the file they are deciding about.

Before this, the approval detail showed only a name and a size — approving a
document nobody could read. The read is scoped to the batch, not to the space:

* the applicant, an administrator, or a holder of a **task on this instance**
  may read;
* any other member of the space may not, because the batch is not part of the
  space yet (AC-21) — and a stranger is told "does not exist", since a 403 would
  confirm the batch id is real;
* nothing here may register a knowledge file or mutate the batch.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.api.endpoints import knowledge_upload_request as api
from bisheng.knowledge.application import upload_approval_preview as preview
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

TENANT = 101
APPLICANT = 7
APPROVER = 11
STRANGER = 99
INSTANCE = 9001
ADMIN = 1

MANIFEST = [
    {
        "index": 0,
        "name": "遮罩2.png",
        "size": 74469,
        "sha256": "73736f567b7359533067e89d8703722282949a89676dca886082efe2b67c4c8c",
        "relative_path": "遮罩2.png",
        "staged_object": "approval-staging/101/1/0-73736f56-遮罩2.png",
        "state": UploadApprovalItemState.STAGED,
    }
]


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: KnowledgeUploadApproval.__table__.create(conn, checkfirst=True))
    with bypass_tenant_filter():
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    await engine.dispose()


def _user(user_id: int, *, admin=False, super_admin=False, tenant=TENANT):
    return SimpleNamespace(
        user_id=user_id,
        user_name=f"user-{user_id}",
        tenant_id=tenant,
        is_global_super=super_admin,
        is_admin=lambda: admin,
    )


async def _row(session, **overrides):
    values = {
        "tenant_id": TENANT,
        "space_id": 20,
        "parent_id": None,
        "applicant_user_id": APPLICANT,
        "applicant_user_name": "viewer-a",
        "batch_key": "batch-preview-1",
        "instance_id": INSTANCE,
        "status": UploadApprovalStatus.PENDING,
        "file_count": 1,
        "total_bytes": 74469,
        "file_manifest": [dict(item) for item in MANIFEST],
    }
    values.update(overrides)
    row = KnowledgeUploadApproval(**values)
    session.add(row)
    await session.flush()
    return row


class Harness:
    def __init__(self):
        self.parsed: list[dict] = []
        self.approvers: list[int] = []

    def install(self, session, monkeypatch):
        @asynccontextmanager
        async def factory():
            yield session

        monkeypatch.setattr(api, "_session_factory", lambda: factory)

        async def read_staged_preview(*, row, item, login_user, check_reader=None, parser=None):
            await check_reader()
            if not item.get("staged_object"):
                # Same contract as the real implementation: declared but not yet
                # uploaded means there is nothing to parse.
                raise FileNotFoundError("this file has no staged bytes to preview")
            self.parsed.append({"request_id": int(row.id), "index": int(item["index"])})
            return preview.StagedPreview(
                parse_type="image", file_url="http://minio/tmp/1.png", chunks=[], partitions=None
            )

        async def list_tasks(instance_id):
            return [SimpleNamespace(approver_user_id=uid) for uid in self.approvers]

        monkeypatch.setattr(
            "bisheng.approval.domain.repositories.approval_instance_repository.ApprovalInstanceRepository.list_tasks",
            staticmethod(list_tasks),
        )
        monkeypatch.setattr(preview, "read_staged_preview", read_staged_preview)
        return self


@pytest.fixture()
def harness():
    return Harness()


class TestWhoMayRead:
    async def test_the_applicant_may_read_their_own_batch(self, session, harness, monkeypatch):
        installed = harness.install(session, monkeypatch)
        row = await _row(session)

        response = await api.preview_upload_request_file(row.id, 0, login_user=_user(APPLICANT))

        assert response.data["file_url"] == "http://minio/tmp/1.png"
        assert installed.parsed == [{"request_id": row.id, "index": 0}]

    async def test_an_approver_holding_a_task_may_read(self, session, harness, monkeypatch):
        harness.approvers = [APPROVER]
        harness.install(session, monkeypatch)
        row = await _row(session)

        response = await api.preview_upload_request_file(row.id, 0, login_user=_user(APPROVER))

        assert response.data["file_name"] == "遮罩2.png"

    async def test_a_space_member_without_a_task_may_not_read(self, session, harness, monkeypatch):
        """AC-21: the batch is not part of the space yet."""
        installed = harness.install(session, monkeypatch)
        installed.approvers = [APPROVER]
        row = await _row(session)

        with pytest.raises(api.SpaceUploadRequestNotFoundError):
            await api.preview_upload_request_file(row.id, 0, login_user=_user(STRANGER))

        assert installed.parsed == []

    async def test_an_administrator_may_read(self, session, harness, monkeypatch):
        harness.install(session, monkeypatch)
        row = await _row(session)

        response = await api.preview_upload_request_file(row.id, 0, login_user=_user(ADMIN, admin=True))

        assert response.data["request_id"] == row.id

    async def test_another_tenants_row_is_invisible(self, session, harness, monkeypatch):
        harness.install(session, monkeypatch)
        row = await _row(session, tenant_id=TENANT + 1)

        with pytest.raises(api.SpaceUploadRequestNotFoundError):
            await api.preview_upload_request_file(row.id, 0, login_user=_user(APPLICANT))


class TestWhatIsRead:
    async def test_an_undeclared_index_is_not_found(self, session, harness, monkeypatch):
        harness.install(session, monkeypatch)
        row = await _row(session)

        with pytest.raises(api.SpaceUploadRequestNotFoundError):
            await api.preview_upload_request_file(row.id, 5, login_user=_user(APPLICANT))

    async def test_a_declared_but_unstaged_item_has_no_bytes(self, session, harness, monkeypatch):
        """Declared with no upload yet: refuse clearly instead of parsing junk."""
        harness.install(session, monkeypatch)
        row = await _row(
            session,
            file_manifest=[{**MANIFEST[0], "staged_object": None, "state": UploadApprovalItemState.DECLARED}],
        )

        with pytest.raises(FileNotFoundError):
            await api.preview_upload_request_file(row.id, 0, login_user=_user(APPLICANT))

    async def test_reading_a_preview_does_not_advance_the_batch(self, session, harness, monkeypatch):
        """A preview is not progress; a resumed execution must not see `done`."""
        harness.install(session, monkeypatch)
        row = await _row(session)
        repo = UploadApprovalRepository()
        before = await repo.afind_by_id(session, tenant_id=TENANT, request_id=row.id)

        await api.preview_upload_request_file(row.id, 0, login_user=_user(APPLICANT))

        after = await repo.afind_by_id(session, tenant_id=TENANT, request_id=row.id)
        assert after.file_manifest == before.file_manifest
        assert after.status == before.status


class TestUnits:
    def test_the_cache_key_is_stable_per_staged_bytes(self):
        first = preview.cache_key_for(request_id=1, index=0, sha256="a" * 64)
        again = preview.cache_key_for(request_id=1, index=0, sha256="a" * 64)
        other = preview.cache_key_for(request_id=1, index=0, sha256="b" * 64)
        different_slot = preview.cache_key_for(request_id=1, index=1, sha256="a" * 64)

        assert first == again, "reopening the panel must reuse the parsed result"
        assert first != other
        assert first != different_slot

    async def test_the_default_parser_fails_closed_without_an_auth_port(self):
        with pytest.raises(preview.UploadApprovalPreviewDenied):
            await preview.read_staged_preview(row=SimpleNamespace(id=1), item=MANIFEST[0], login_user=_user(APPLICANT))

    async def test_an_item_without_staged_bytes_is_reported_first(self):
        async def allow():
            return None

        with pytest.raises(FileNotFoundError):
            await preview.read_staged_preview(
                row=SimpleNamespace(id=1),
                item={"index": 0, "staged_object": None},
                login_user=_user(APPLICANT),
                check_reader=allow,
            )


class TestDefaultParser:
    """The real parser's wiring: staged bytes in, parsed preview out."""

    async def test_it_parses_the_staged_bytes_under_a_stable_cache_key(self, monkeypatch):
        seen: dict = {}

        async def download_to_path(row, path):
            seen["path"] = path
            with open(path, "wb") as handle:
                handle.write(b"png-bytes")

        async def parse_staged_file(login_user, request, *, cache_key=None):
            seen["cache_key"] = cache_key
            seen["file_path"] = request.file_list[0].file_path
            seen["knowledge_id"] = request.knowledge_id
            seen["file_exists"] = Path(request.file_list[0].file_path).exists()
            from types import SimpleNamespace as NS

            return "image", "http://minio/tmp/x.png", [NS(model_dump=lambda mode="json": {"text": "hi"})], None

        monkeypatch.setattr(preview.upload_approval_staging, "download_to_path", download_to_path)
        monkeypatch.setattr(
            "bisheng.knowledge.domain.services.knowledge_service.KnowledgeService.parse_staged_file",
            staticmethod(parse_staged_file),
        )

        result = await preview._default_parser(
            row=SimpleNamespace(id=7, space_id=20),
            item={"index": 0, "name": "遮罩2.png", "sha256": "ab" * 32},
            login_user=_user(APPLICANT),
            cache_key=preview.cache_key_for(request_id=7, index=0, sha256="ab" * 32),
        )

        assert result.parse_type == "image"
        assert result.file_url == "http://minio/tmp/x.png"
        assert result.chunks == [{"text": "hi"}]
        # The parser saw a real, existing local file — not a MinIO key.
        assert seen["file_exists"] is True
        assert seen["knowledge_id"] == 20
        assert seen["cache_key"].startswith("space_upload_approval_preview:7:0:")
        # `file_download` strips everything before the first "_", so the digest
        # must lead and the original name must survive intact.
        assert Path(seen["path"]).name.endswith("_遮罩2.png")
        # The temp workspace is gone once parsing returns.
        assert not Path(seen["path"]).exists()
