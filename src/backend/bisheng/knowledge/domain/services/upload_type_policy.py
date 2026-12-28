"""Authoritative GUI and formal knowledge upload type policy.

No credentials, parser endpoints, or configuration values leave this module.
Callers must authorize the business target before evaluating the policy.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from loguru import logger

from bisheng.common.errcode.knowledge import (
    KnowledgeFileNotSupportedError,
    KnowledgeUploadCapabilitiesUnavailableError,
)
from bisheng.common.services.config_service import settings

UPLOAD_TYPES = json.loads((Path(__file__).parents[1] / "upload_types.json").read_text(encoding="utf-8"))


def current_upload_extensions() -> tuple[str, ...]:
    """Use the same hot-reloadable parser and media switches as GET /env."""
    try:
        images = settings.get_knowledge().image_parser_enabled
        env = settings.get_from_db("env")
        if not isinstance(images, bool) or not isinstance(env, dict):
            raise ValueError("Invalid upload capability declaration")
        media = env.get("enable_media_upload", False)
        if not isinstance(media, bool):
            raise ValueError("Invalid media capability declaration")
    except Exception as exc:
        # Configuration exceptions can contain connection details; never reflect them.
        logger.warning("Knowledge upload capability source unavailable ({})", type(exc).__name__)
        raise KnowledgeUploadCapabilitiesUnavailableError() from exc
    return tuple(
        UPLOAD_TYPES["documents"]
        + (UPLOAD_TYPES["images"] if images else [])
        + (UPLOAD_TYPES["audio"] + UPLOAD_TYPES["video"] if media else [])
    )


def require_upload_type(file_name: str) -> None:
    """Match the GUI's last-suffix rule without MIME guesses or normalization."""
    extensions = current_upload_extensions()
    extension = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    if not extension or extension not in extensions:
        raise KnowledgeFileNotSupportedError()


def upload_capabilities(*, knowledge_id: int, parent_id: int | None, resource_type: int) -> dict:
    extensions = current_upload_extensions()
    revision = hashlib.sha256(json.dumps([1, resource_type, extensions]).encode()).hexdigest()
    return {
        "schema_version": 1,
        "status": "known",
        "knowledge_id": knowledge_id,
        "parent_id": parent_id,
        "resource_type": resource_type,
        "supported_extensions": list(extensions),
        "filename_rule": "last_suffix_case_insensitive",
        "rule_version": revision,
    }
