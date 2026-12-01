"""F027: replaying an approved batch must be resumable and never half-closed.

The real upload pipeline (FGA, MinIO, registration) is replaced by a fake that
records calls; what is under test is the orchestrator's own contract:

* every item is marked ``done`` only after it produced a knowledge file, so a
  retry replays exactly the leftovers (AC-18 / AC-19);
* an execution that fails leaves the batch in ``failed`` with a readable
  summary, and a redelivered outbox does not upload twice;
* a batch whose destination vanished, or whose applicant can no longer see it,
  writes nothing anywhere (AC-17);
* a directory batch rebuilds its tree and reuses folders a retry already made.
"""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.knowledge_space import SpaceNotFoundError, SpacePermissionDeniedError
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.application import upload_approval_execution as exe
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

TENANT = 101
SPACE = 20
INSTANCE = 9001
APPLICANT = 7

MANIFEST = [
    {
        "index": 0,
        "name": "a.md",
        "size": 3,
        "sha256": "a" * 64,
        "relative_path": "a.md",
        "staged_object": "approval-staging/101/1/0-a-a.md",
        "state": UploadApprovalItemState.STAGED,
    },
    {
        "index": 1,
        "name": "b.md",
        "size": 4,
        "sha256": "b" * 64,
        "relative_path": "sub/b.md",
        "staged_object": "approval-staging/101/1/1-b-b.md",
        "state": UploadApprovalItemState.STAGED,
    },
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


@pytest.fixture(autouse=True)
def wire(session, monkeypatch):
    """Point every collaborator at the test session and at fakes."""
    from contextlib import asynccontextmanager

    sent: list[dict] = []

    @asynccontextmanager
    async def factory():
        yield session

    class FakeMessageService:
        async def send_generic_notify(self, **kwargs):
            sent.append(kwargs)

    async def get_message_service(session_arg):
        return FakeMessageService()

    monkeypatch.setattr("bisheng.message.api.dependencies.get_message_service", get_message_service)

    monkeypatch.setattr("bisheng.core.database.get_async_db_session", factory)
    monkeypatch.setattr(exe, "_session", factory)

    async def download_to_path(item, path):
        with open(path, "wb") as handle:
            handle.write(b"body")

    monkeypatch.setattr(exe.upload_approval_staging, "download_to_path", download_to_path)

    async def delete_batch(*, tenant_id, request_id, manifest):
        return len(manifest or ())

    monkeypatch.setattr(exe.upload_approval_staging, "delete_batch", delete_batch)

    async def get_instance(instance_id):
        return SimpleNamespace(id=instance_id, status="approved")

    monkeypatch.setattr(
        "bisheng.approval.domain.repositories.approval_instance_repository.ApprovalInstanceRepository.get_instance",
        get_instance,
    )

    async def aquery_by_id(space_id):
        return SimpleNamespace(id=space_id, name="测试-本地", type=3, tenant_id=TENANT)

    monkeypatch.setattr("bisheng.knowledge.domain.models.knowledge.KnowledgeDao.aquery_by_id", aquery_by_id)

    async def no_existing_folder(space_id, name, path):
        return None

    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge_space_file.SpaceFileDao.aget_folder_by_name",
        no_existing_folder,
    )

    async def native_only(service, space_id):
        return None

    monkeypatch.setattr(exe, "_provider_admission", native_only)
    # The fixture's return value is the recorded messages; nothing requests the
    # session from it (each test asks for ``session`` directly).
    return sent


@pytest.fixture()
def notified(wire):
    """Station messages the execution produced (the fake service records them)."""
    return wire


class FakeService:
    """The slice of ``KnowledgeSpaceService`` execution is allowed to use."""

    def __init__(self, *, visible=True, fail_on: set[str] | None = None):
        self.login_user = SimpleNamespace(user_id=APPLICANT, user_name="viewer-a", tenant_id=TENANT)
        self.visible = visible
        self.fail_on = fail_on or set()
        self.added: list[dict] = []
        self.created_folders: list[tuple[int | None, str]] = []
        self.checked: list[tuple] = []
        self._next_file_id = 500

    async def _require_action(self, resource_type, resource_id, action):
        self.checked.append((resource_type, resource_id, action))
        if not self.visible:
            raise SpacePermissionDeniedError()

    async def _get_folder_for_action(self, space_id, folder_id):
        from bisheng.common.errcode.knowledge_space import SpaceFolderNotFoundError

        if int(folder_id) in self.fail_on:
            raise SpaceFolderNotFoundError()
        return SimpleNamespace(
            id=int(folder_id), knowledge_id=space_id, file_level_path="", level=0, file_name=f"f{folder_id}"
        )

    async def add_file(self, *, knowledge_id, file_path, parent_id, audit, _approved_upload):
        name = file_path[0].rsplit("_", 1)[-1]
        if name in self.fail_on:
            raise RuntimeError(f"cannot materialise {name}")
        self._next_file_id += 1
        self.added.append(
            {"knowledge_id": knowledge_id, "parent_id": parent_id, "name": name, "evidence": _approved_upload}
        )
        return [SimpleNamespace(id=self._next_file_id)]

    def upload_application_factory(self):
        return self

    async def acreate_provider_file(
        self,
        *,
        knowledge,
        parent_id,
        request_key,
        file_name,
        byte_count,
        checksum,
        chunks,
        port,
        user_limit,
        tenant_limit,
    ):
        body = b""
        async for chunk in chunks:
            body += chunk
        if file_name in self.fail_on:
            raise RuntimeError(f"provider refused {file_name}")
        self._next_file_id += 1
        self.added.append(
            {
                "provider": True,
                "parent_id": parent_id,
                "name": file_name,
                "request_key": request_key,
                "byte_count": byte_count,
                "checksum": checksum,
                "body": body,
            }
        )
        return SimpleNamespace(file_id=self._next_file_id)

    async def acreate_folder(self, *, knowledge, parent_id, folder_name):
        if folder_name in self.fail_on:
            raise RuntimeError(f"cannot create {folder_name}")
        self.created_folders.append((parent_id, folder_name))
        return SimpleNamespace(id=900, file_level_path="", level=0)


@pytest.fixture()
def fake_service_factory(monkeypatch):
    created: list[FakeService] = []

    def install(**kwargs):
        service = FakeService(**kwargs)
        created.append(service)
        monkeypatch.setattr(exe, "_build_service", lambda applicant, evidence: service)
        return service

    install.created = created
    return install


async def _seed(session, **overrides):
    values = {
        "tenant_id": TENANT,
        "space_id": SPACE,
        "parent_id": None,
        "applicant_user_id": APPLICANT,
        "applicant_user_name": "viewer-a",
        "batch_key": "batch-1",
        "instance_id": INSTANCE,
        "status": UploadApprovalStatus.PENDING,
        "file_count": 2,
        "total_bytes": 7,
        "file_manifest": [dict(item) for item in MANIFEST],
    }
    values.update(overrides)
    row = KnowledgeUploadApproval(**values)
    session.add(row)
    await session.flush()
    return row


def _payload():
    return {"tenant_id": TENANT, "request_id": 1, "space_id": SPACE, "parent_id": None, "file_count": 2}


async def _reload(session, row):
    return await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=row.id)


class TestHappyPath:
    async def test_every_item_is_materialised_and_marked_done(self, session, fake_service_factory):
        service = fake_service_factory()
        row = await _seed(session)

        result = await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert result["status"] == "executed"
        assert [call["name"] for call in service.added] == ["a.md", "b.md"]
        reloaded = await _reload(session, row)
        assert reloaded.status == UploadApprovalStatus.EXECUTED
        assert [item["state"] for item in reloaded.file_manifest] == ["done", "done"]
        assert all(isinstance(item["file_id"], int) for item in reloaded.file_manifest)

    async def test_every_file_carries_the_batch_evidence(self, session, fake_service_factory):
        service = fake_service_factory()
        await _seed(session)

        await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        for call in service.added:
            evidence = call["evidence"]
            assert (evidence.space_id, evidence.parent_id, evidence.request_id) == (SPACE, None, 1)

    async def test_the_applicant_is_told_their_files_landed(self, session, fake_service_factory, notified):
        """AC-16: the "approved" notice already went out; this one is about the files."""
        fake_service_factory()
        await _seed(session)

        await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert len(notified) == 1
        sent = notified[0]
        assert sent["action_code"] == "knowledge_space_upload_ingested"
        assert sent["receiver_user_ids"] == [APPLICANT]
        # The content names the batch size rather than an approver.
        assert any("2 个文件" in str(part.get("content")) for part in sent["content_item_list"])

    async def test_a_failed_batch_sends_no_ingested_notice(self, session, fake_service_factory, notified):
        fake_service_factory(fail_on={"b.md"})
        await _seed(session)

        with pytest.raises(RuntimeError):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert notified == []

    async def test_a_notification_failure_does_not_fail_the_execution(self, session, fake_service_factory, monkeypatch):
        """The files are in the space; a station message is a courtesy, not a step."""
        fake_service_factory()
        await _seed(session)

        async def broken(session_arg):
            raise RuntimeError("notification service unavailable")

        monkeypatch.setattr("bisheng.message.api.dependencies.get_message_service", broken)

        result = await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert result["status"] == "executed"

    async def test_visibility_is_rechecked_before_anything_is_written(self, session, fake_service_factory):
        service = fake_service_factory(visible=False)
        row = await _seed(session)

        with pytest.raises(SpacePermissionDeniedError):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert service.added == []
        reloaded = await _reload(session, row)
        assert reloaded.status == UploadApprovalStatus.FAILED
        assert reloaded.error_summary and "SpacePermissionDenied" in reloaded.error_summary

    async def test_a_missing_space_fails_without_writing(self, session, fake_service_factory, monkeypatch):
        fake_service_factory()

        async def gone(space_id):
            return None

        monkeypatch.setattr("bisheng.knowledge.domain.models.knowledge.KnowledgeDao.aquery_by_id", gone)
        row = await _seed(session)

        with pytest.raises(SpaceNotFoundError):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert (await _reload(session, row)).status == UploadApprovalStatus.FAILED


class TestResume:
    async def test_a_done_item_is_not_uploaded_again(self, session, fake_service_factory):
        service = fake_service_factory()
        manifest = [dict(item) for item in MANIFEST]
        manifest[0] = {**manifest[0], "state": UploadApprovalItemState.DONE, "file_id": 500}
        row = await _seed(session, file_manifest=manifest)

        await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert [call["name"] for call in service.added] == ["b.md"]
        reloaded = await _reload(session, row)
        assert reloaded.file_manifest[0]["file_id"] == 500
        assert reloaded.file_manifest[1]["state"] == UploadApprovalItemState.DONE

    async def test_a_partial_failure_keeps_the_done_items_and_fails_the_batch(self, session, fake_service_factory):
        fake_service_factory(fail_on={"b.md"})
        row = await _seed(session)

        with pytest.raises(RuntimeError, match=r"b\.md"):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        reloaded = await _reload(session, row)
        assert reloaded.status == UploadApprovalStatus.FAILED
        assert reloaded.file_manifest[0]["state"] == UploadApprovalItemState.DONE
        assert reloaded.file_manifest[1]["state"] == UploadApprovalItemState.STAGED
        assert "b.md" in reloaded.error_summary

    async def test_retrying_after_a_failure_only_replays_the_leftover(self, session, fake_service_factory):
        service = fake_service_factory(fail_on={"b.md"})
        await _seed(session)
        with pytest.raises(RuntimeError):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        service.fail_on = set()
        service.added.clear()
        result = await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert result["status"] == "executed"
        assert [call["name"] for call in service.added] == ["b.md"]

    async def test_an_already_executed_batch_is_not_uploaded_again(self, session, fake_service_factory):
        service = fake_service_factory()
        await _seed(session, status=UploadApprovalStatus.EXECUTED)

        result = await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert result["already_executed"] is True
        assert service.added == []

    async def test_an_unknown_instance_is_reported_not_silently_done(self, session, fake_service_factory):
        fake_service_factory()

        with pytest.raises(exe.UploadApprovalBatchMissing):
            await exe.execute_approved_upload(instance_id=9999, payload_snapshot=_payload())

    @pytest.mark.parametrize("instance_status", ["approved", "execute_failed"])
    async def test_a_failed_execution_can_be_replayed(
        self, session, fake_service_factory, monkeypatch, instance_status
    ):
        """AC-19: the approval centre parks a failed instance in ``execute_failed``.

        Requiring ``approved`` there made every retry refuse itself, so a batch
        whose first attempt failed could never recover — while the retry path
        itself looked healthy.
        """
        service = fake_service_factory()
        row = await _seed(session, status=UploadApprovalStatus.FAILED)

        async def get_instance(instance_id):
            return SimpleNamespace(id=instance_id, status=instance_status, business_name="测试-本地")

        monkeypatch.setattr(
            "bisheng.approval.domain.repositories.approval_instance_repository.ApprovalInstanceRepository.get_instance",
            get_instance,
        )

        result = await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert result["status"] == "executed"
        assert [call["name"] for call in service.added] == ["a.md", "b.md"]
        assert (await _reload(session, row)).status == UploadApprovalStatus.EXECUTED

    @pytest.mark.parametrize("instance_status", ["pending", "rejected", "cancelled", "withdrawn", "exception"])
    async def test_an_unapproved_instance_is_still_refused(
        self, session, fake_service_factory, monkeypatch, instance_status
    ):
        """The replay allowance must not widen into "any instance will do"."""
        service = fake_service_factory()
        await _seed(session, status=UploadApprovalStatus.FAILED)

        async def get_instance(instance_id):
            return SimpleNamespace(id=instance_id, status=instance_status)

        monkeypatch.setattr(
            "bisheng.approval.domain.repositories.approval_instance_repository.ApprovalInstanceRepository.get_instance",
            get_instance,
        )

        with pytest.raises(exe.UploadApprovalEvidenceMismatch):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert service.added == []

    async def test_another_tenants_batch_is_not_reachable(self, session, fake_service_factory):
        fake_service_factory()
        await _seed(session, tenant_id=TENANT + 1)

        with pytest.raises(exe.UploadApprovalBatchMissing):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())


class TestDirectoryBatch:
    async def test_the_tree_is_rebuilt_and_reused(self, session, fake_service_factory, monkeypatch):
        service = fake_service_factory()
        await _seed(
            session,
            file_count=1,
            total_bytes=4,
            file_manifest=[
                {
                    "index": 0,
                    "name": "b.md",
                    "size": 4,
                    "sha256": "b" * 64,
                    "relative_path": "demo/sub/b.md",
                    "staged_object": "approval-staging/101/1/1-b-b.md",
                    "state": UploadApprovalItemState.STAGED,
                }
            ],
        )
        existing: dict[tuple[str, str], object] = {}

        async def aget_folder_by_name(space_id, name, path):
            return existing.get((name, path))

        async def acreate_folder(self, *, knowledge, parent_id, folder_name):
            self.created_folders.append((parent_id, folder_name))
            return SimpleNamespace(id=700 + len(self.created_folders), file_level_path="", level=0)

        monkeypatch.setattr(
            "bisheng.knowledge.domain.models.knowledge_space_file.SpaceFileDao.aget_folder_by_name",
            aget_folder_by_name,
        )
        monkeypatch.setattr(FakeService, "acreate_folder", acreate_folder)
        _ = service

        await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert service.created_folders == [(None, "demo"), (701, "sub")]

    async def test_a_second_attempt_does_not_create_the_folder_twice(self, session, fake_service_factory, monkeypatch):
        service = fake_service_factory()
        manifest = [
            {
                "index": 0,
                "name": "b.md",
                "size": 4,
                "sha256": "b" * 64,
                "relative_path": "demo/b.md",
                "staged_object": "approval-staging/101/1/1-b-b.md",
                "state": UploadApprovalItemState.STAGED,
            }
        ]
        await _seed(session, file_count=1, total_bytes=4, file_manifest=manifest)
        created: dict[tuple[str, str], object] = {}

        async def aget_folder_by_name(space_id, name, path):
            return created.get((name, path))

        async def acreate_folder(self, *, knowledge, parent_id, folder_name):
            row = SimpleNamespace(id=700, file_level_path="", level=0)
            created[(folder_name, "")] = row
            self.created_folders.append((parent_id, folder_name))
            return row

        monkeypatch.setattr(
            "bisheng.knowledge.domain.models.knowledge_space_file.SpaceFileDao.aget_folder_by_name",
            aget_folder_by_name,
        )
        monkeypatch.setattr(FakeService, "acreate_folder", acreate_folder)

        service.fail_on = {"b.md"}
        with pytest.raises(RuntimeError):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())
        service.fail_on = set()
        await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert [name for _, name in service.created_folders] == ["demo"]


class TestProviderBatch:
    """WeKnora spaces replay through the provider port, never the local pipeline."""

    @staticmethod
    def _admission():
        return SimpleNamespace(
            port=SimpleNamespace(context=SimpleNamespace(operation="upload"), send=None),
            user_limit=100,
            tenant_limit=1000,
        )

    async def test_each_file_is_sent_once_with_a_stable_request_key(self, session, fake_service_factory, monkeypatch):
        service = fake_service_factory()
        row = await _seed(session, parent_id=77)

        async def admission(service_arg, space_id):
            return self._admission()

        async def tree(service_arg, row_arg, items):
            return {}

        monkeypatch.setattr(exe, "_provider_admission", admission)
        monkeypatch.setattr(exe, "_prepare_provider_tree", tree)
        monkeypatch.setattr(
            "bisheng.knowledge.application.upload_approval_staging.open_item",
            lambda item: _bytes(b"provider-bytes"),
        )

        result = await exe.execute_approved_upload(
            instance_id=INSTANCE,
            payload_snapshot={**_payload(), "parent_id": 77},
        )

        assert result["status"] == "executed"
        assert [call["name"] for call in service.added] == ["a.md", "b.md"]
        assert service.added[0]["request_key"] == f"f027:{row.id}:0"
        assert service.added[0]["body"] == b"provider-bytes"
        assert service.added[0]["parent_id"] == 77

    async def test_a_provider_failure_fails_the_batch_and_resumes(self, session, fake_service_factory, monkeypatch):
        service = fake_service_factory(fail_on={"b.md"})
        await _seed(session)

        async def admission(service_arg, space_id):
            return self._admission()

        async def tree(service_arg, row_arg, items):
            return {}

        monkeypatch.setattr(exe, "_provider_admission", admission)
        monkeypatch.setattr(exe, "_prepare_provider_tree", tree)
        monkeypatch.setattr(
            "bisheng.knowledge.application.upload_approval_staging.open_item",
            lambda item: _bytes(b"provider-bytes"),
        )

        with pytest.raises(RuntimeError, match=r"provider refused b\.md"):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        service.fail_on = set()
        service.added.clear()
        await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert [call["name"] for call in service.added] == ["b.md"]

    async def test_a_directory_batch_is_placed_in_the_prepared_folders(
        self, session, fake_service_factory, monkeypatch
    ):
        service = fake_service_factory()
        await _seed(session)

        async def admission(service_arg, space_id):
            return self._admission()

        async def tree(service_arg, row_arg, items):
            return {"sub": 321}

        monkeypatch.setattr(exe, "_provider_admission", admission)
        monkeypatch.setattr(exe, "_prepare_provider_tree", tree)
        monkeypatch.setattr(
            "bisheng.knowledge.application.upload_approval_staging.open_item",
            lambda item: _bytes(b"provider-bytes"),
        )

        await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        by_name = {call["name"]: call for call in service.added}
        assert by_name["a.md"]["parent_id"] is None
        assert by_name["b.md"]["parent_id"] == 321

    async def test_an_unusable_external_binding_fails_without_uploading(
        self, session, fake_service_factory, monkeypatch
    ):
        service = fake_service_factory()
        row = await _seed(session)

        async def unusable(service_arg, space_id):
            raise exe.UploadApprovalEvidenceMismatch("external upload unusable")

        monkeypatch.setattr(exe, "_provider_admission", unusable)

        with pytest.raises(exe.UploadApprovalEvidenceMismatch):
            await exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=_payload())

        assert service.added == []
        assert (await _reload(session, row)).status == UploadApprovalStatus.FAILED


def _bytes(data: bytes):
    async def factory():
        return data

    return factory()


class TestEntry:
    """``add_file`` swaps exactly one check when the batch carries evidence."""

    @staticmethod
    def _service(allowed: set[tuple[str, str]]):
        from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

        service = KnowledgeSpaceService(
            request=None, login_user=SimpleNamespace(user_id=APPLICANT, user_name="viewer-a", tenant_id=TENANT)
        )
        seen: list[tuple] = []

        async def require(resource_type, resource_id, action):
            seen.append((resource_type, resource_id, action))
            if (resource_type, action) not in allowed:
                raise SpacePermissionDeniedError()

        service._require_action = require
        service.seen = seen
        return service

    async def test_a_viewer_without_evidence_is_still_refused(self):
        service = self._service(allowed=set())

        with pytest.raises(SpacePermissionDeniedError):
            await service.add_file(SPACE, ["/tmp/x.md"])

        assert service.seen == [("knowledge_space", SPACE, "upload_file")]

    async def test_the_legacy_skip_approval_flag_grants_nothing(self):
        """AC-27: the old department system's flag keeps its (inert) meaning."""
        service = self._service(allowed=set())

        with pytest.raises(SpacePermissionDeniedError):
            await service.add_file(SPACE, ["/tmp/x.md"], skip_approval=True)

        assert service.seen == [("knowledge_space", SPACE, "upload_file")]

    async def test_evidence_replaces_only_the_upload_file_check(self):
        service = self._service(allowed={("knowledge_space", "visible")})

        class Mismatch:
            async def verify_target(self, *, space_id, parent_id):
                raise exe.UploadApprovalEvidenceMismatch("wrong destination")

        with pytest.raises(exe.UploadApprovalEvidenceMismatch):
            await service.add_file(SPACE, ["/tmp/x.md"], _approved_upload=Mismatch())

        # ``upload_file`` was never asked; visibility was.
        assert service.seen == [("knowledge_space", SPACE, "visible")]

    async def test_evidence_still_requires_visibility(self):
        service = self._service(allowed=set())

        class Passing:
            async def verify_target(self, *, space_id, parent_id):
                return None

        with pytest.raises(SpacePermissionDeniedError):
            await service.add_file(SPACE, ["/tmp/x.md"], _approved_upload=Passing())

        assert service.seen == [("knowledge_space", SPACE, "visible")]

    async def test_a_folder_target_is_checked_as_a_folder(self):
        service = self._service(allowed={("folder", "visible")})
        calls: list[tuple] = []

        class Passing:
            async def verify_target(self, *, space_id, parent_id):
                calls.append((space_id, parent_id))

        class Recording:
            async def verify_target(self, *, space_id, parent_id):
                calls.append((space_id, parent_id))

        # Past the entry check the pipeline needs a real environment (tenant
        # scope, DAO); the entry decision is what this test is about.
        with contextlib.suppress(Exception):
            await service.add_file(SPACE, ["/tmp/x.md"], parent_id=33, _approved_upload=Recording())

        assert ("folder", 33, "visible") in service.seen
        assert calls == [(SPACE, 33)]


class TestEvidence:
    async def test_evidence_refuses_another_space(self, session):
        evidence = exe.ApprovedUploadEvidence(
            tenant_id=TENANT, request_id=1, instance_id=INSTANCE, space_id=SPACE, parent_id=None
        )

        with pytest.raises(exe.UploadApprovalEvidenceMismatch):
            await evidence.verify_target(space_id=SPACE + 1, parent_id=None)

    async def test_a_root_batch_admits_any_folder_of_the_space(self, session):
        evidence = exe.ApprovedUploadEvidence(
            tenant_id=TENANT, request_id=1, instance_id=INSTANCE, space_id=SPACE, parent_id=None
        )

        await evidence.verify_target(space_id=SPACE, parent_id=123)

    async def test_a_folder_batch_refuses_the_space_root(self, session):
        evidence = exe.ApprovedUploadEvidence(
            tenant_id=TENANT, request_id=1, instance_id=INSTANCE, space_id=SPACE, parent_id=33
        )

        with pytest.raises(exe.UploadApprovalEvidenceMismatch):
            await evidence.verify_target(space_id=SPACE, parent_id=None)

    async def test_a_folder_batch_refuses_an_unrelated_folder(self, session, monkeypatch):
        evidence = exe.ApprovedUploadEvidence(
            tenant_id=TENANT, request_id=1, instance_id=INSTANCE, space_id=SPACE, parent_id=33
        )

        async def unrelated(folder_id):
            return SimpleNamespace(id=folder_id, knowledge_id=SPACE, file_level_path="/88/99")

        monkeypatch.setattr("bisheng.knowledge.domain.models.knowledge_file.KnowledgeFileDao.query_by_id", unrelated)

        with pytest.raises(exe.UploadApprovalEvidenceMismatch):
            await evidence.verify_target(space_id=SPACE, parent_id=444)

    async def test_a_folder_batch_admits_its_own_descendant(self, session, monkeypatch):
        evidence = exe.ApprovedUploadEvidence(
            tenant_id=TENANT, request_id=1, instance_id=INSTANCE, space_id=SPACE, parent_id=33
        )

        async def child(folder_id):
            return SimpleNamespace(id=folder_id, knowledge_id=SPACE, file_level_path="/33")

        monkeypatch.setattr("bisheng.knowledge.domain.models.knowledge_file.KnowledgeFileDao.query_by_id", child)

        await evidence.verify_target(space_id=SPACE, parent_id=444)
