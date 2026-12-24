"""Actual SPACE registration and grant. Only transport and permission ports are isolated."""

import asyncio
import threading
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.knowledge.domain.services.preview_source_service import PreviewSource
from bisheng.knowledge.domain.services.upload_io import upload_io
from test.knowledge_unification import test_kn_upload as fixtures
from test.knowledge_unification import test_legacy_space_retry as retry_fixtures

store = fixtures.store
tenant = fixtures.tenant
business = fixtures.business
admission = fixtures.admission
processing = fixtures.processing
application = fixtures.application
files = fixtures.files
legacy = fixtures.legacy
upload = fixtures.upload
retry = retry_fixtures.retry


@pytest.mark.parametrize("failure", [None, "store", "grant", "queue"])
async def test_copy_uses_owned_staging_and_only_hands_off_an_authorized_blob(upload, failure):
    service = upload.service
    storage = upload.legacy.storage
    events = []
    staging = []
    loop_thread = threading.get_ident()

    def download(*args):
        assert threading.get_ident() != loop_thread
        events.append("get")
        return response

    response = Mock()
    del response.seek
    response.stream.return_value = iter([b"document"])
    storage.download_object_sync.side_effect = download

    async def registered(session, ident):
        assert session.in_transaction()
        events.append(("registered", ident))

    def put(**kwargs):
        assert threading.get_ident() != loop_thread
        path = Path(kwargs["file"])
        assert path.read_bytes() == b"document"
        staging.append(path)
        events.append("put")
        if failure == "store":
            raise OSError("store")

    async def ready(ident):
        upload.projection._permission.authorize_created.assert_awaited_once()
        assert events == ["get", ("registered", ident), "put"]
        events.append("ready")

    def dispatch(**kwargs):
        assert threading.get_ident() != loop_thread
        assert events[-1] == "ready"
        events.append("dispatch")
        if failure == "queue":
            raise OSError("queue")

    service._upload_registration_hook = registered
    service._upload_ready_hook = ready
    service._upload_execution_guard = AsyncMock()
    storage.put_object_sync.side_effect = put
    if failure == "grant":
        upload.projection._permission.authorize_created.side_effect = OSError("grant")
    upload.publish.side_effect = dispatch
    source = PreviewSource("fixture", "immutable/object.txt", "report.txt", "", "")
    operation = service.add_file(40, ["report.txt"], trusted_sources=[source], skip_dedup=True)
    if failure:
        with pytest.raises(OSError, match=failure):
            await operation
    else:
        (file,) = await operation
        assert events[1] == ("registered", file.id)
    response.close.assert_called_once()
    response.release_conn.assert_called_once()
    assert len(staging) == 1 and not staging[0].parent.exists()
    if failure in ("store", "grant"):
        assert "ready" not in events
        upload.publish.assert_not_called()
    else:
        upload.publish.assert_called_once()
        storage.remove_object_sync.assert_not_called()


async def test_cancel_waits_for_put_before_compensation():
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    completed = threading.Event()

    def put():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(3)
        completed.set()

    task = asyncio.create_task(upload_io(True, put))
    try:
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert completed.is_set()


@pytest.mark.parametrize("outcome", ["success", "revoked", "lost_ack", "cancel_during_dispatch"])
async def test_work_copy_keeps_dispatch_after_source_removed_during_projection(retry, outcome, monkeypatch):
    from fastapi import HTTPException

    from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion
    from bisheng.dsh.domain.repositories.work_files import WorkFiles
    from bisheng.dsh.domain.schemas.work_files import Copy
    from bisheng.dsh.domain.services.work_files import WorkFileService
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile, KnowledgeFileStatus

    upload = retry.upload
    for model in (WorkFile, WorkTask, WorkVersion):
        model.__table__.create(upload.context.sync, checkfirst=True)
    repo = WorkFiles(101, 7, upload.context.sessions)
    files = WorkFileService(repo, upload.legacy.storage, tenant_limit=0, clock=lambda: 1000)
    file_id, version_id = "f" * 32, "e" * 32
    async with repo.transaction() as rows:
        rows.add(
            WorkFile,
            file_id=file_id,
            desktop_id="desktop",
            session_id="session",
            source_id="source",
            current_version=version_id,
            state="ready",
            expires_at=2000,
            active_source="snapshot",
        )
        rows.add(
            WorkVersion,
            file_id=file_id,
            version_id=version_id,
            source_version="1",
            state="ready",
            created_at=999,
            size=8,
            filename="report.txt",
            sha256="e" * 64,
        )
    response = Mock()
    del response.seek
    response.stream.return_value = iter([b"document"])
    upload.legacy.storage.download_object_sync.return_value = response
    upload.service._require_container_read_permission = AsyncMock()

    async def remove_source(**kwargs):
        await files.remove(file_id, version_id, "remove")
        if outcome == "revoked":
            upload.service._require_action.side_effect = HTTPException(403)

    upload.projection._permission.authorize_created.side_effect = remove_source
    request = Copy(request_id="add", version_id=version_id, space_id=40)
    accepted = []
    if outcome == "lost_ack":

        def receive_then_timeout(**message):
            accepted.append(message)
            raise TimeoutError("publisher timed out")

        upload.publish.side_effect = receive_then_timeout
    elif outcome == "cancel_during_dispatch":
        loop = asyncio.get_running_loop()

        def published(**kwargs):
            loop.call_soon_threadsafe(operation.cancel)

        upload.publish.side_effect = published
    operation = asyncio.create_task(files.copy(file_id, request, upload.service))
    if outcome == "success":
        await operation
    elif outcome == "revoked":
        with pytest.raises(HTTPException) as exc:
            await operation
        assert exc.value.status_code == 403
    elif outcome == "lost_ack":
        with pytest.raises(TimeoutError, match="publisher timed out"):
            await operation
    else:
        with pytest.raises(asyncio.CancelledError):
            await operation
    result = await files.task(files.operation("add"))
    assert result["status"] == "committed"
    if outcome == "revoked":
        upload.publish.assert_not_called()
    else:
        upload.publish.assert_called_once()
        assert upload.publish.call_args.kwargs["file_id"] == result["file_id"]
    async with repo.transaction() as rows:
        assert (await rows.one(WorkFile, file_id=file_id)).state == "removed"
        row = await rows.one(KnowledgeFile, id=result["file_id"])
        expected = KnowledgeFileStatus.FAILED if outcome == "revoked" else KnowledgeFileStatus.WAITING
        assert row.status == result["processing_status"] == expected.value

    if outcome == "revoked":
        # Once allowed again, the existing SPACE retry route reuses the registered target.
        upload.service._require_action.side_effect = None
        await upload.service.retry_space_files(40, {"file_objs": [{"id": result["file_id"]}]})
        upload.legacy.publish.assert_called_once()
        assert upload.legacy.publish.call_args.args[0] == result["file_id"]
        retry.storage.copy_object.assert_not_awaited()
        async with repo.transaction() as rows:
            retried = await rows.one(KnowledgeFile, id=result["file_id"])
            assert retried.status == KnowledgeFileStatus.WAITING.value
            assert retried.object_name == row.object_name
    if outcome == "lost_ack":
        from bisheng.worker.knowledge import file_worker

        # Exercise the real worker's status gate, tenant fence and PROCESSING write.
        (message,) = accepted
        parse = Mock()
        monkeypatch.setattr(file_worker, "process_file_task", parse)
        await asyncio.to_thread(
            file_worker._parse_knowledge_file, message["file_id"], message["preview_cache_key"], message["callback_url"]
        )
        parse.assert_called_once()
        assert parse.call_args.kwargs["db_files"][0].id == result["file_id"]
        async with repo.transaction() as rows:
            assert (await rows.one(KnowledgeFile, id=result["file_id"])).status == KnowledgeFileStatus.PROCESSING.value
        upload.publish.assert_called_once()
