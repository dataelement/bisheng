import tempfile
from datetime import datetime
from itertools import chain
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from loguru import logger
from starlette.concurrency import run_in_threadpool

from bisheng.common.errcode.knowledge_space import SpaceFileNotFoundError, SpacePermissionDeniedError
from bisheng.common.errcode.permission import InvalidCatalogActionError, PermissionDeniedError
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao
from bisheng.knowledge.domain.schemas.knowledge_space_download_schema import DownloadArchiveResult, DownloadManifestEntry
from bisheng.knowledge.domain.services.knowledge_space_download_manifest import collect_download_entries
from bisheng.knowledge.domain.services.knowledge_space_download_paths import download_revision, download_source
from bisheng.utils import generate_uuid

if TYPE_CHECKING:
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService


_CHECK_SIZE = 8
_CHECK_SECONDS = 1.0
_MEMORY_LIMIT = 1024 * 1024
_STORED_SUFFIXES = {".zip", ".gz", ".7z", ".rar", ".docx", ".pptx", ".xlsx", ".jpg", ".jpeg", ".png", ".mp4", ".mp3"}


class _ArchiveSources:
    """Share hierarchy checks for a small window, never across pages or requests."""

    def __init__(self, service: "KnowledgeSpaceService", space_id: int, entries: list[DownloadManifestEntry]):
        self.service = service
        self.space_id = space_id
        self.entries = entries
        self.until = 0
        self.expires = 0.0
        self.revisions: dict[int, str] = {}
        self.denied: set[int] = set()

    async def resolve(self, index: int) -> str:
        entry = self.entries[index]
        if entry.file_id is None or not entry.revision:
            raise SpaceFileNotFoundError()
        if index >= self.until or perf_counter() >= self.expires:
            batch = self.entries[index : index + _CHECK_SIZE]
            ids = [item.file_id for item in batch if item.file_id is not None]
            if len(ids) == 1:
                return await self.service.get_file_download_source(self.space_id, entry.file_id, entry.revision)
            await self.service._require_read_permission(self.space_id)
            records = await KnowledgeFileDao.aget_file_by_ids(ids)
            denied: set[int] = set()
            current, _, _ = await collect_download_entries(self.service, self.space_id, records, denied_ids=denied)
            self.revisions = {e.file_id: e.revision for e in current if e.file_id is not None and e.revision}
            self.denied = denied
            self.until = index + len(batch)
            self.expires = perf_counter() + _CHECK_SECONDS

        if entry.file_id in self.denied:
            raise SpacePermissionDeniedError()
        if self.revisions.get(entry.file_id) != entry.revision:
            raise SpaceFileNotFoundError()
        # Recheck the actual file, including its delivery policy, immediately before reading it.
        record = await self.service._get_file_for_action(entry.file_id, space_id=self.space_id)
        await self.service._require_original_download(record)
        _, object_name = download_source(record, record.file_name)
        if not object_name or download_revision(record, entry.path, object_name) != entry.revision:
            raise SpaceFileNotFoundError()
        return object_name


def _add_file(archive: ZipFile, staging_path: Path, archive_name: str, object_name: str) -> None:
    compression = ZIP_STORED if Path(archive_name).suffix.lower() in _STORED_SUFFIXES else ZIP_DEFLATED
    source = get_minio_storage_sync().download_object_sync(object_name=object_name)
    # Stage the complete source before opening a ZIP entry. A failed read must not leave a partial file.
    small = bytearray()
    try:
        chunks = iter(source.stream(65536, decode_content=False))
        for chunk in chunks:
            if len(small) + len(chunk) > _MEMORY_LIMIT:
                with staging_path.open("wb") as output:
                    output.writelines(chain((small, chunk), chunks))
                break
            small.extend(chunk)
        else:
            archive.writestr(archive_name, small, compress_type=compression, compresslevel=1)
            return
    finally:
        source.close()
        source.release_conn()
    archive.write(staging_path, archive_name, compress_type=compression, compresslevel=1)


async def build_download_archive(
    service: "KnowledgeSpaceService",
    space_id: int,
    file_ids: list[int],
    folder_ids: list[int],
) -> DownloadArchiveResult:
    started = perf_counter()
    pack_seconds = 0.0
    result = DownloadArchiveResult()
    first_page = await service.get_download_manifest(space_id, file_ids, folder_ids)
    minio = get_minio_storage_sync()
    archive_id = generate_uuid()
    name = f"{datetime.now():%Y%m%d%H%M%S}_{archive_id[:6]}.zip"
    seen_ids: set[int] = set()
    used_names: set[str] = set()
    with tempfile.TemporaryDirectory() as directory:
        archive_path = Path(directory) / name
        staging_path = Path(directory) / "source"
        with ZipFile(archive_path, "w", ZIP_DEFLATED) as archive:
            page = first_page
            while True:
                result.skipped += page.skipped
                result.failed += page.failed
                sources = _ArchiveSources(service, space_id, page.entries)
                for index, entry in enumerate(page.entries):
                    archive_name = "/".join(entry.path)
                    normalized_name = normalize("NFC", archive_name).casefold()
                    if entry.file_id is None:
                        if normalized_name not in used_names:
                            archive.writestr(archive_name + "/", b"")
                            used_names.add(normalized_name)
                            result.folder_count += 1
                        continue
                    if entry.file_id in seen_ids:
                        continue
                    seen_ids.add(entry.file_id)
                    if normalized_name in used_names or entry.revision is None:
                        result.failed += 1
                        continue
                    try:
                        object_name = await sources.resolve(index)
                        packing = perf_counter()
                        try:
                            await run_in_threadpool(_add_file, archive, staging_path, archive_name, object_name)
                        finally:
                            pack_seconds += perf_counter() - packing
                    except (InvalidCatalogActionError, PermissionDeniedError, SpacePermissionDeniedError):
                        result.skipped += 1
                    except Exception as exc:
                        logger.warning("Unable to add knowledge file {} to ZIP: {}", entry.file_id, type(exc).__name__)
                        result.failed += 1
                    else:
                        used_names.add(normalized_name)
                        result.file_count += 1
                if not page.next_cursor:
                    break
                page = await service.get_download_manifest(space_id, file_ids, folder_ids, cursor=page.next_cursor)
        uploading = perf_counter()
        if result.file_count or result.folder_count:
            object_name = f"download/{archive_id}/{name}"
            await minio.put_object_tmp(object_name, archive_path, content_type="application/zip")
            result.url = await minio.get_share_link(
                object_name,
                bucket=minio.tmp_bucket,
                clear_host=True,
                expire_days=7,
            )
        finished = perf_counter()
        logger.info(
            "Knowledge ZIP space={} files={} folders={} skipped={} failed={} "
            "prepare_ms={:.0f} fetch_pack_ms={:.0f} upload_link_ms={:.0f} total_ms={:.0f}",
            space_id, result.file_count, result.folder_count, result.skipped, result.failed,
            (uploading - started - pack_seconds) * 1000, pack_seconds * 1000,
            (finished - uploading) * 1000, (finished - started) * 1000,
        )
    return result
