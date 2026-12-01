"""接口原件的保守校验; 未知错误和基础设施错误不作为删除依据."""

from __future__ import annotations

import io
import json
import logging
import os
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import fitz
from xlrd.compdoc import CompDoc, CompDocError

from bisheng.common.errcode.knowledge import KnowledgeSourceFileUnreadableError
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile

logger = logging.getLogger(__name__)

_OFFICE_ROOTS = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}
_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MAX_VALIDATION_BYTES = 128 * 1024 * 1024
_MAX_PACKAGE_ENTRIES = 10000


def is_sync_file(file: KnowledgeFile) -> bool:
    metadata = file.user_metadata or {}
    if not isinstance(metadata, dict):
        return False
    token_id = metadata.get("developer_token_id")
    return bool(metadata.get("filelib_sync_endpoint")) and type(token_id) is int and token_id > 0


def unreadable_reason(file: KnowledgeFile) -> str | None:
    if file.status != 3 or not is_sync_file(file):
        return None
    try:
        failure = json.loads(file.remark or "{}")
        if failure.get("status_code") == KnowledgeSourceFileUnreadableError.Code:
            reason = failure.get("data", {}).get("reason")
            if reason in {"encrypted", "damaged"}:
                return reason
    except (ValueError, TypeError, AttributeError):
        return None
    return None


def classify_original_unreadable(path: str, file_name: str) -> str | None:
    """Return encrypted/damaged only for clear structural evidence.

    Unknown errors, I/O problems and validation-budget limits are not evidence
    of unreadability and return None.
    """
    if not path or not file_name or not os.path.exists(path):
        return None
    extension = file_name.rsplit(".", 1)[-1].lower()
    try:
        if extension == "pdf":
            return _classify_pdf(path)
        if extension in {*_OFFICE_ROOTS, "doc", "xls", "ppt"}:
            return _classify_office(Path(path), extension)
    except OSError:
        logger.warning("source file classification skipped for %s: I/O error", file_name)
        return None
    except Exception:
        logger.exception("source file classification failed for %s", file_name)
        return None
    return None


def _classify_pdf(path: str) -> str | None:
    try:
        with fitz.open(path) as document:
            if document.needs_pass or document.is_encrypted:
                return "encrypted"
            if document.page_count <= 0:
                return "damaged"
            return None
    except (fitz.FileDataError, fitz.EmptyFileError):
        return "damaged"
    except Exception:
        logger.warning("pdf classification inconclusive for %s", path, exc_info=True)
        return None


def _classify_office(path: Path, extension: str) -> str | None:
    # 超出校验预算时仍走原有解析器, 不能把资源限制误判成文件损坏。
    if path.stat().st_size > _MAX_VALIDATION_BYTES:
        return None
    with path.open("rb") as source:
        signature = source.read(8)
    if signature == _OLE_SIGNATURE:
        return _classify_ole(path, extension)
    if extension not in _OFFICE_ROOTS:
        # 老 Office 和第三方兼容格式无法可靠判定时保留原记录。
        return None
    return _classify_modern_office(path, extension)


def _classify_ole(path: Path, extension: str) -> str | None:
    # 复用现有 xlrd 的 OLE 目录读取, 不引入额外解析依赖。
    try:
        container = CompDoc(path.read_bytes(), logfile=io.StringIO())
        if (
            container.get_named_stream("EncryptionInfo") is not None
            and container.get_named_stream("EncryptedPackage") is not None
        ):
            return "encrypted"
        if extension in _OFFICE_ROOTS:
            # 标准现代 Office 应为 ZIP, OLE 只能在已识别的加密包装下成立。
            return "damaged"
        if extension == "xls":
            import xlrd

            try:
                with xlrd.open_workbook(filename=str(path), on_demand=True):
                    pass
            except xlrd.XLRDError as exc:
                if str(exc) == "Workbook is encrypted":
                    return "encrypted"
                # 其他工作簿错误可能是能力限制, 仍交给既有解析器。
        return None
    except CompDocError:
        return "damaged"


def _classify_modern_office(path: Path, extension: str) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if any(item.flag_bits & 1 for item in entries):
                return "encrypted"
            if len(entries) > _MAX_PACKAGE_ENTRIES or sum(item.file_size for item in entries) > _MAX_VALIDATION_BYTES:
                return None
            if archive.testzip() is not None:
                return "damaged"
            root = _OFFICE_ROOTS[extension]
            if root not in archive.namelist() or "[Content_Types].xml" not in archive.namelist():
                return "damaged"
            for name in (root, "[Content_Types].xml"):
                with archive.open(name) as source:
                    for _, element in ElementTree.iterparse(source, events=("end",)):
                        element.clear()
    except (zipfile.BadZipFile, ElementTree.ParseError):
        return "damaged"
    return None


def _unreadable(reason: str) -> None:
    raise KnowledgeSourceFileUnreadableError(reason=reason)


def validate_sync_original(path: str, file: KnowledgeFile) -> None:
    if not is_sync_file(file):
        return
    if not os.path.exists(path):
        # Preserve the previous OSError behaviour for a missing sync original.
        raise FileNotFoundError(path)
    reason = classify_original_unreadable(path, file.file_name)
    if reason is not None:
        _unreadable(reason)
