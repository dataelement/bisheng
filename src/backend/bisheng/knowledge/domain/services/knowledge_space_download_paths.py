import json
import re
from hashlib import sha256
from pathlib import PurePosixPath

from bisheng.knowledge.domain.models.knowledge_file import FileSource, FileType, KnowledgeFile
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils

_LINEAGE = re.compile(r"(?:/[1-9][0-9]*){1,10}")
_UNSAFE_SEGMENT = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_DEVICE_NAME = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.IGNORECASE)


def download_ancestor_ids(path: str | None) -> tuple[int, ...] | None:
    if not path:
        return ()
    if not _LINEAGE.fullmatch(path):
        return None
    return tuple(int(segment) for segment in path[1:].split("/"))


def download_parent_prefixes(path: str | None) -> set[str]:
    lineage = download_ancestor_ids(path)
    if not lineage:
        return set()
    prefixes = set()
    prefix = ""
    for folder_id in lineage:
        prefix += f"/{folder_id}"
        prefixes.add(prefix)
    return prefixes


def safe_download_path(path: list[str]) -> bool:
    return all(
        name and not name.endswith((".", " ")) and not _UNSAFE_SEGMENT.search(name) and not _DEVICE_NAME.match(name)
        for name in path
    )


def download_source(record: KnowledgeFile, name: str) -> tuple[str, str | None]:
    if record.file_type == FileType.DIR.value:
        return name, None
    if record.file_source == FileSource.CHANNEL.value and record.preview_file_object_name:
        return f"{PurePosixPath(name).stem}.html", record.preview_file_object_name
    return name, record.object_name or KnowledgeUtils.resolve_source_object_name(record.id, record.file_name)


def download_revision(record: KnowledgeFile, path: list[str], object_name: str) -> str:
    update_time = record.update_time.isoformat() if record.update_time else None
    value = json.dumps(
        [
            record.knowledge_id,
            record.id,
            record.file_level_path,
            path,
            object_name,
            record.md5,
            record.file_size,
            update_time,
        ]
    )
    return sha256(value.encode()).hexdigest()
