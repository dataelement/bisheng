import json
import re
from hashlib import sha256
from typing import TYPE_CHECKING

from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.knowledge.domain.models.folder_deletion import FolderStatus
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile, KnowledgeFileDao
from bisheng.knowledge.domain.repositories.knowledge_space_download_cursor import (
    read_download_cursor,
    write_download_cursor,
)
from bisheng.knowledge.domain.schemas.knowledge_space_download_schema import DownloadManifestEntry, DownloadManifestPage
from bisheng.knowledge.domain.services.knowledge_space_download_paths import (
    download_ancestor_ids,
    download_parent_prefixes,
    download_revision,
    download_source,
    safe_download_path,
)

if TYPE_CHECKING:
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

_PERMISSION_BATCH_SIZE = 32


async def _active_download_lineages(
    service: "KnowledgeSpaceService",
    space_id: int,
    records: list[KnowledgeFile],
) -> list[list[KnowledgeFile]]:
    records = [
        record
        for record in records
        if record.knowledge_id == space_id
        and (
            record.file_type == FileType.FILE.value
            or (record.file_type == FileType.DIR.value and record.status != FolderStatus.DELETING)
        )
    ]
    if not records:
        return []

    lineages = {record.id: download_ancestor_ids(record.file_level_path) for record in records}
    ancestor_ids = {folder_id for lineage in lineages.values() if lineage for folder_id in lineage}
    ancestors = await KnowledgeFileDao.aget_file_by_ids(list(ancestor_ids)) if ancestor_ids else []
    folders = {
        folder.id: folder
        for folder in ancestors
        if folder.knowledge_id == space_id
        and folder.file_type == FileType.DIR.value
        and folder.status != FolderStatus.DELETING
    }
    visibility = service._file_change_visibility_service()
    active_ids = await visibility.filter_file_change_visible_ids(
        space_ids=[space_id],
        resource_ids=set(lineages) | set(folders),
    )
    authoritative = await visibility.authoritative_mutation_space_ids(
        space_ids=[space_id],
        resource_ids=active_ids,
    )
    active_ids.difference_update(resource_id for resource_id, owner in authoritative.items() if owner != space_id)
    candidates = []
    for record in records:
        lineage = lineages[record.id]
        if record.id not in active_ids or lineage is None:
            continue
        hierarchy = [folders[folder_id] for folder_id in lineage if folder_id in folders]
        if len(hierarchy) != len(lineage) or any(
            folder.id not in active_ids
            or folder.id == record.id
            or download_ancestor_ids(folder.file_level_path) != lineage[:index]
            for index, folder in enumerate(hierarchy)
        ):
            continue
        candidates.append([*hierarchy, record])
    return candidates


async def _download_actions(
    service: "KnowledgeSpaceService",
    lineages: list[list[KnowledgeFile]],
    actions: tuple[str, ...],
) -> dict[int, frozenset[str]]:
    folders = set()
    files = set()
    for lineage in lineages:
        for item in lineage:
            (folders if item.file_type == FileType.DIR.value else files).add(item.id)

    decisions: dict[int, frozenset[str]] = {}
    for resource_type, resource_ids in (("folder", folders), ("knowledge_file", files)):
        ids = sorted(resource_ids)
        for start in range(0, len(ids), _PERMISSION_BATCH_SIZE):
            batch = await service._batch_actions(resource_type, ids[start : start + _PERMISSION_BATCH_SIZE], actions)
            decisions.update((int(resource_id), grants) for resource_id, grants in batch.items())
    return decisions


def _lineage_allows(lineage: list[KnowledgeFile], decisions: dict[int, frozenset[str]], action: str) -> bool:
    return all(action in decisions.get(item.id, ()) for item in lineage)


async def collect_download_entries(
    service: "KnowledgeSpaceService",
    space_id: int,
    records: list[KnowledgeFile],
    *,
    count_invisible_denials: bool = False,
    denied_ids: set[int] | None = None,
) -> tuple[list[DownloadManifestEntry], int, int]:
    lineages = await _active_download_lineages(service, space_id, records)
    decisions = await _download_actions(service, lineages, ("visible", "download"))
    visible = [lineage for lineage in lineages if _lineage_allows(lineage, decisions, "visible")]
    downloadable = [lineage for lineage in visible if _lineage_allows(lineage, decisions, "download")]
    if denied_ids is not None:
        allowed = {lineage[-1].id for lineage in downloadable}
        denied_ids.update(lineage[-1].id for lineage in lineages if lineage[-1].id not in allowed)
    skip_candidates = lineages if count_invisible_denials else visible
    skipped = sum(lineage[-1].file_type == FileType.FILE.value for lineage in skip_candidates)
    skipped -= sum(lineage[-1].file_type == FileType.FILE.value for lineage in downloadable)
    if not downloadable:
        return [], skipped, 0

    projected_names = await service._file_change_visibility_service().old_name_projection(
        space_id=space_id,
        resource_ids={item.id for lineage in downloadable for item in lineage},
    )
    entries = []
    failed = 0
    for resources in downloadable:
        record = resources[-1]
        is_file = record.file_type == FileType.FILE.value
        path = [projected_names.get(item.id, (item.file_name, ""))[0] for item in resources]
        if not safe_download_path(path):
            failed += 1
            continue
        path[-1], object_name = download_source(record, path[-1])
        if not safe_download_path(path) or (is_file and not object_name):
            failed += 1
            continue
        entries.append(
            DownloadManifestEntry(
                path=path,
                file_id=record.id if is_file else None,
                revision=download_revision(record, path, object_name) if object_name else None,
            )
        )
    return entries, skipped, failed


async def get_download_manifest_page(
    service: "KnowledgeSpaceService",
    space_id: int,
    file_ids: list[int],
    folder_ids: list[int],
    *,
    cursor: str | None,
    page_size: int,
) -> DownloadManifestPage:
    await service._require_read_permission(space_id)
    selected_files, selected_folders = set(file_ids), set(folder_ids)
    selection_hash = sha256(json.dumps([sorted(selected_files), sorted(selected_folders)]).encode()).hexdigest()
    tenant_id = get_current_tenant_id() or service.login_user.tenant_id
    context = f"{tenant_id}:{space_id}:{service.login_user.user_id}:{selection_hash}"
    after_id = 0
    has_entries = False
    if cursor is not None:
        if not re.fullmatch(r"[0-9a-f]{32}", cursor):
            raise KnowledgeSpaceInvalidCursorError()
        position = await read_download_cursor(cursor)
        if not position or position["context"] != context:
            raise KnowledgeSpaceInvalidCursorError()
        after_id = position["after_id"]
        has_entries = position["has_entries"]

    roots = await KnowledgeFileDao.aget_file_by_ids(list(selected_folders)) if selected_folders else []
    root_lineages = await _active_download_lineages(
        service,
        space_id,
        [root for root in roots if root.file_type == FileType.DIR.value],
    )
    root_actions = await _download_actions(service, root_lineages, ("visible",))
    visible_roots = [lineage[-1] for lineage in root_lineages if _lineage_allows(lineage, root_actions, "visible")]
    folder_paths = {folder.id: f"{folder.file_level_path or ''}/{folder.id}" for folder in visible_roots}
    records = await service._scan_download_candidates(
        space_id,
        selected_files | set(folder_paths),
        list(folder_paths.values()),
        after_id=after_id,
        limit=page_size + 1,
    )
    prefixes = set(folder_paths.values())
    candidates = [
        record
        for record in records[:page_size]
        if (record.file_type == FileType.FILE.value and record.id in selected_files)
        or record.id in folder_paths
        or bool(prefixes & download_parent_prefixes(record.file_level_path))
    ]
    entries, skipped, failed = await collect_download_entries(service, space_id, candidates)
    has_entries = has_entries or bool(entries)
    next_cursor = None
    if len(records) > page_size:
        next_cursor = await write_download_cursor(context, records[page_size - 1].id, has_entries=has_entries)
    return DownloadManifestPage(
        entries=entries,
        next_cursor=next_cursor,
        skipped=skipped,
        failed=failed,
        empty_reason="no_downloadable_items" if not has_entries and not next_cursor else None,
    )
