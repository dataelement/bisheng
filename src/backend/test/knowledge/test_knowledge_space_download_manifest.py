from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.requests import ClientDisconnect

from bisheng.common.errcode.knowledge_space import (
    KnowledgeSpaceInvalidCursorError,
    SpaceFileNotFoundError,
    SpacePermissionDeniedError,
)
from bisheng.common.errcode.permission import PermissionServiceUnavailableError
from bisheng.knowledge.api.endpoints.knowledge_space import KnowledgeFileDownloadResponse
from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile, KnowledgeFileDao
from bisheng.knowledge.domain.repositories import knowledge_space_download_repository as download_repository
from bisheng.knowledge.domain.services import knowledge_space_download_manifest as download_manifest
from bisheng.knowledge.domain.services import knowledge_space_download_stream as download_stream
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService


def _folder(resource_id: int, name: str, path: str = "") -> KnowledgeFile:
    return KnowledgeFile(
        id=resource_id,
        knowledge_id=8,
        file_name=name,
        file_level_path=path,
        file_type=FileType.DIR.value,
    )


def _file(resource_id: int, name: str, path: str = "") -> KnowledgeFile:
    return KnowledgeFile(
        id=resource_id,
        knowledge_id=8,
        file_name=name,
        file_level_path=path,
        file_type=FileType.FILE.value,
        object_name=f"test/{resource_id}",
    )


@pytest.fixture
def downloads(monkeypatch):
    records = [
        _folder(10, "Reports"),
        _file(11, "summary.pdf", "/10"),
        _folder(12, "Empty", "/10"),
        _folder(13, "Restricted", "/10"),
        _file(14, "secret.pdf", "/10/13"),
        _file(15, "recycled.pdf", "/10"),
        _file(16, "../escape.pdf", "/10"),
        _file(17, "denied.pdf", "/10"),
        _file(18, "pending.pdf", "/10"),
    ]
    indexed = {item.id: item for item in records}
    service = KnowledgeSpaceService(request=MagicMock(), login_user=SimpleNamespace(user_id=4, tenant_id=1))
    service._require_read_permission = AsyncMock()
    service._check_action = AsyncMock(
        side_effect=lambda kind, resource_id, action: (
            (resource_id, action)
            not in {
                (13, "download"),
                (17, "download"),
            }
        )
    )

    async def batch_actions(resource_type, resource_ids, actions):
        return {
            str(resource_id): frozenset(
                [action for action in actions if await service._check_action(resource_type, resource_id, action)]
            )
            for resource_id in resource_ids
        }

    service._batch_actions = batch_actions
    visibility = MagicMock()
    visibility.filter_file_change_visible_ids = AsyncMock(
        side_effect=lambda *, space_ids, resource_ids: set(resource_ids) - {15, 18},
    )
    visibility.authoritative_mutation_space_ids = AsyncMock(return_value={})
    visibility.old_name_projection = AsyncMock(return_value={})
    visibility.require_file_change_visible = AsyncMock()
    service._knowledge_file_visibility_service = visibility

    async def selected(ids):
        return [indexed[resource_id] for resource_id in ids if resource_id in indexed]

    async def scan(space_id, file_ids, prefixes, *, after_id, limit):
        return [
            item
            for item in records
            if item.id > after_id
            and (
                item.id in file_ids
                or any(
                    item.file_level_path == prefix or item.file_level_path.startswith(prefix + "/")
                    for prefix in prefixes
                )
            )
        ][:limit]

    cursors = {}

    async def write_cursor(context, after_id, *, has_entries):
        token = f"{len(cursors) + 1:032x}"
        cursors[token] = {"context": context, "after_id": after_id, "has_entries": has_entries}
        return token

    monkeypatch.setattr(KnowledgeFileDao, "aget_file_by_ids", selected)
    monkeypatch.setattr(KnowledgeFileDao, "query_by_id", AsyncMock(side_effect=indexed.get))
    monkeypatch.setattr(download_manifest, "read_download_cursor", AsyncMock(side_effect=cursors.get))
    monkeypatch.setattr(download_manifest, "write_download_cursor", write_cursor)
    service._scan_download_candidates = scan
    return service, records


async def test_manifest_keeps_nested_paths_and_empty_directories_across_pages(downloads):
    service, _ = downloads
    cursor = None
    entries = []
    skipped = 0
    failed = 0

    while True:
        page = await service.get_download_manifest(8, [11, 14, 11], [10, 12, 10], cursor=cursor, page_size=2)
        entries.extend((entry.file_id, entry.path) for entry in page.entries)
        skipped += page.skipped
        failed += page.failed
        cursor = page.next_cursor
        if cursor is None:
            break

    assert entries == [
        (None, ["Reports"]),
        (11, ["Reports", "summary.pdf"]),
        (None, ["Reports", "Empty"]),
    ]
    assert skipped == 2
    assert failed == 1


async def test_manifest_propagates_permission_service_outage(downloads):
    service, _ = downloads
    service._check_action.side_effect = PermissionServiceUnavailableError()

    with pytest.raises(PermissionServiceUnavailableError):
        await service.get_download_manifest(8, [], [10])


async def test_cursor_remains_valid_when_earlier_record_leaves_selection(downloads):
    service, records = downloads
    first = await service.get_download_manifest(8, [], [10], page_size=2)
    records[1].file_level_path = ""

    second = await service.get_download_manifest(8, [], [10], cursor=first.next_cursor, page_size=2)

    assert [entry.path for entry in second.entries] == [["Reports", "Empty"]]


async def test_cursor_cannot_be_reused_for_a_different_selection(downloads):
    service, _ = downloads
    first = await service.get_download_manifest(8, [], [10], page_size=2)

    with pytest.raises(KnowledgeSpaceInvalidCursorError):
        await service.get_download_manifest(8, [], [12], cursor=first.next_cursor, page_size=2)


async def test_stream_rechecks_that_manifest_file_has_not_moved(downloads):
    service, records = downloads
    page = await service.get_download_manifest(8, [11], [])
    assert await service.get_file_download_source(8, 11, page.entries[0].revision) == "test/11"
    records[1].file_level_path = "/10/12"

    with pytest.raises(SpaceFileNotFoundError):
        await service.get_file_download_source(8, 11, page.entries[0].revision)


async def test_stream_rechecks_file_update_time_when_object_key_is_reused(downloads):
    service, records = downloads
    page = await service.get_download_manifest(8, [11], [])
    records[1].update_time = datetime(2026, 12, 12)

    with pytest.raises(SpaceFileNotFoundError):
        await service.get_file_download_source(8, 11, page.entries[0].revision)


async def test_stream_rechecks_ancestor_download_permission(downloads):
    service, _ = downloads
    page = await service.get_download_manifest(8, [11], [])
    service._check_action.side_effect = lambda kind, resource_id, action: (resource_id, action) != (10, "download")

    with pytest.raises(SpacePermissionDeniedError):
        await service.get_file_download_source(8, 11, page.entries[0].revision)


async def test_manifest_does_not_scan_an_invisible_selected_folder(downloads):
    service, _ = downloads
    service._check_action.side_effect = lambda kind, resource_id, action: (resource_id, action) != (10, "visible")

    page = await service.get_download_manifest(8, [], [10], page_size=2)

    assert page.entries == []
    assert page.next_cursor is None
    assert page.skipped == 0


async def test_stream_releases_minio_connection_if_client_disconnects_before_headers(monkeypatch):
    source = MagicMock(headers={"Content-Length": "32"})
    storage = MagicMock()
    storage.download_object_sync.return_value = source
    monkeypatch.setattr(download_stream, "get_minio_storage_sync", lambda: storage)

    async def disconnect_on_headers(message):
        assert message["type"] == "http.response.start"
        raise OSError("client disconnected")

    stream = await download_stream.open_download_stream("test/11")
    response = KnowledgeFileDownloadResponse(stream)
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}

    with pytest.raises(ClientDisconnect):
        await response(scope, AsyncMock(), disconnect_on_headers)

    assert response.headers["content-length"] == "32"
    source.read.assert_not_called()
    source.close.assert_called_once()
    source.release_conn.assert_called_once()


async def test_folder_scan_uses_primary_revision_and_preserves_explicit_file_choice(async_db_session, monkeypatch):
    async_db_session.add_all(
        [
            _folder(10, "Reports"),
            _file(11, "summary.pdf", "/10"),
            _file(12, "summary.pdf", "/10"),
            _file(13, "legacy.pdf", "/10"),
            KnowledgeDocument(id=1, knowledge_id=8, level=1),
            KnowledgeDocumentVersion(document_id=1, knowledge_file_id=11, version_no=1, is_primary=False),
            KnowledgeDocumentVersion(document_id=1, knowledge_file_id=12, version_no=2, is_primary=True),
        ]
    )
    await async_db_session.commit()

    @asynccontextmanager
    async def db_session():
        yield async_db_session

    monkeypatch.setattr(download_repository, "get_async_db_session", db_session)

    folder_rows = await download_repository.scan_download_candidates(8, {10}, ["/10"], after_id=0, limit=10)
    picked_rows = await download_repository.scan_download_candidates(8, {10, 11}, ["/10"], after_id=0, limit=10)

    assert [row.id for row in folder_rows] == [10, 12, 13]
    assert [row.id for row in picked_rows] == [10, 11, 12, 13]


@pytest.fixture
def archive_downloads(downloads, monkeypatch):
    from zipfile import ZipFile

    from bisheng.knowledge.domain.services import knowledge_space_download_archive as archive

    service, records = downloads
    files = [_file(i, f"part-{i}.docx", "/10") for i in range(20, 28)]
    records.extend(files)
    indexed = {item.id: item for item in records}
    monkeypatch.setattr(KnowledgeFileDao, "aget_file_by_ids", AsyncMock(side_effect=lambda ids: [indexed[i] for i in ids]))
    monkeypatch.setattr(KnowledgeFileDao, "query_by_id", AsyncMock(side_effect=indexed.get))
    storage = MagicMock()
    contents = {}

    def capture_zip(name, path, **kwargs):
        with ZipFile(path) as zipped:
            contents.update({key: zipped.read(key) for key in zipped.namelist()})

    def download(*, object_name):
        response = MagicMock()
        response.stream.return_value = [object_name.encode()]
        return response

    storage.download_object_sync.side_effect = download
    storage.put_object_tmp = AsyncMock(side_effect=capture_zip)
    storage.get_share_link = AsyncMock(return_value="download/test.zip")
    monkeypatch.setattr(archive, "get_minio_storage_sync", lambda: storage)
    return service, files, contents


async def test_archive_batches_path_checks_but_verifies_every_file(archive_downloads):
    service, files, contents = archive_downloads
    result = await service.batch_download(8, [item.id for item in files], [])
    assert result.file_count == 8 and result.failed == result.skipped == 0
    assert contents == {f"Reports/{item.file_name}": item.object_name.encode() for item in files}
    assert service._require_read_permission.await_count == 2  # manifest and one recheck
    visibility = service._file_change_visibility_service()
    assert visibility.filter_file_change_visible_ids.await_count == 2
    assert visibility.require_file_change_visible.await_count == 8


async def test_archive_rejects_revoked_parent(archive_downloads):
    service, files, contents = archive_downloads
    ids = [item.id for item in files]
    page = await service.get_download_manifest(8, ids, [])
    service.get_download_manifest = AsyncMock(return_value=page)
    service._check_action.side_effect = lambda kind, rid, action: (rid, action) != (10, "download")
    result = await service.batch_download(8, ids, [])
    assert result.skipped == len(ids) and result.file_count == result.failed == 0
    assert not contents and not result.url


async def test_archive_skips_revoked_file_and_detects_mid_batch_replacement(archive_downloads):
    service, files, contents = archive_downloads

    async def guard(record):
        if record.id == 20:
            files[1].update_time = datetime(2026, 12, 24)
        if record.id == 22:
            raise SpacePermissionDeniedError()

    service._require_original_download = guard
    result = await service.batch_download(8, [item.id for item in files], [])
    assert (result.file_count, result.failed, result.skipped) == (6, 1, 1)
    assert "Reports/part-21.docx" not in contents
    assert "Reports/part-22.docx" not in contents


async def test_archive_preserves_empty_folders_and_hidden_file_counts(downloads, monkeypatch):
    from bisheng.knowledge.domain.services import knowledge_space_download_archive as archive

    service, _ = downloads
    storage = MagicMock(put_object_tmp=AsyncMock(), get_share_link=AsyncMock(return_value="test.zip"))
    monkeypatch.setattr(archive, "get_minio_storage_sync", lambda: storage)
    result = await service.batch_download(8, [11, 11], [10])
    assert (result.folder_count, result.file_count, result.skipped, result.failed) == (2, 1, 2, 1)


async def test_archive_rechecks_parent_after_slow_file(archive_downloads, monkeypatch):
    from bisheng.knowledge.domain.services import knowledge_space_download_archive as archive

    service, files, contents = archive_downloads
    now = [0.0]
    monkeypatch.setattr(archive, "perf_counter", lambda: now[0])

    async def guard(record):
        now[0] += 2
        service._check_action.side_effect = lambda kind, rid, action: (rid, action) != (10, "download")

    service._require_original_download = guard
    result = await service.batch_download(8, [item.id for item in files], [])
    assert (result.file_count, result.skipped) == (1, 7)
    assert list(contents) == ["Reports/part-20.docx"]


def test_archive_spills_large_sources_and_never_adds_partial_reads(tmp_path, monkeypatch):
    from zipfile import ZipFile

    from bisheng.knowledge.domain.services import knowledge_space_download_archive as archive

    def broken():
        yield b"12345"
        raise OSError("incomplete source")

    storage = MagicMock()
    source = storage.download_object_sync.return_value
    source.stream.side_effect = [[b"abc"], [b"abc", b"def", b"ghi"], broken()]
    monkeypatch.setattr(archive, "_MEMORY_LIMIT", 4)
    monkeypatch.setattr(archive, "get_minio_storage_sync", lambda: storage)
    staging = tmp_path / "source"
    with ZipFile(tmp_path / "test.zip", "w") as zipped:
        archive._add_file(zipped, staging, "small.txt", "one")
        assert not staging.exists()
        archive._add_file(zipped, staging, "large.zip", "two")
        with pytest.raises(OSError):
            archive._add_file(zipped, staging, "partial.txt", "three")
    with ZipFile(tmp_path / "test.zip") as zipped:
        assert zipped.namelist() == ["small.txt", "large.zip"]
        assert zipped.read("small.txt") == b"abc"
        assert zipped.read("large.zip") == b"abcdefghi"
    assert source.release_conn.call_count == source.close.call_count == 3
