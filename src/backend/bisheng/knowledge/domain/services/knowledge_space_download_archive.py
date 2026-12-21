import tempfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZipFile

from loguru import logger
from starlette.concurrency import run_in_threadpool

from bisheng.common.errcode.knowledge_space import SpacePermissionDeniedError
from bisheng.common.errcode.permission import InvalidCatalogActionError, PermissionDeniedError
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.knowledge.domain.schemas.knowledge_space_download_schema import DownloadArchiveResult
from bisheng.utils import generate_uuid

if TYPE_CHECKING:
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService


def _add_file(archive: ZipFile, staging_path: Path, archive_name: str, object_name: str) -> None:
    source = get_minio_storage_sync().download_object_sync(object_name=object_name)
    try:
        with staging_path.open("wb") as output:
            for chunk in source.stream(65536, decode_content=False):
                output.write(chunk)
    finally:
        source.close()
        source.release_conn()
    archive.write(staging_path, archive_name)


async def build_download_archive(
    service: "KnowledgeSpaceService",
    space_id: int,
    file_ids: list[int],
    folder_ids: list[int],
) -> DownloadArchiveResult:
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
                for entry in page.entries:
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
                        object_name = await service.get_file_download_source(space_id, entry.file_id, entry.revision)
                        await run_in_threadpool(_add_file, archive, staging_path, archive_name, object_name)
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
        if result.file_count or result.folder_count:
            object_name = f"download/{archive_id}/{name}"
            await minio.put_object_tmp(object_name, archive_path, content_type="application/zip")
            result.url = await minio.get_share_link(
                object_name,
                bucket=minio.tmp_bucket,
                clear_host=True,
                expire_days=7,
            )
    return result
