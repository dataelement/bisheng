import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as WorkerTimeout
from threading import BoundedSemaphore

import fitz
from fastapi import UploadFile
from loguru import logger

from bisheng.knowledge.domain.parse_eta_types import is_parse_image

_TIMEOUT_SECONDS = 1
_MAX_IN_MEMORY_PDF_BYTES = 64 * 1024 * 1024
_SLOT = BoundedSemaphore()
_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-page-count")


def _page_count(open_document: Callable[[], fitz.Document]) -> int | None:
    try:
        with open_document() as document:
            return document.page_count if not document.needs_pass and document.page_count > 0 else None
    except Exception:
        # Encrypted, truncated and unsupported PDFs still follow normal parsing.
        logger.debug("PDF page count could not be read")
        return None


def _bounded_count(open_document: Callable[[], fitz.Document]) -> int | None:
    if not _SLOT.acquire(blocking=False):
        return None
    try:
        future = _EXECUTOR.submit(_page_count, open_document)
    except RuntimeError:
        _SLOT.release()
        return None
    future.add_done_callback(lambda _: _SLOT.release())
    try:
        return future.result(timeout=_TIMEOUT_SECONDS)
    except WorkerTimeout:
        logger.warning("PDF page count exceeded the observation deadline")
        return None


def count_pdf_pages_at_path(path: str) -> int | None:
    return _bounded_count(lambda: fitz.open(filename=path, filetype="pdf"))


async def count_uploaded_parse_pages(file: UploadFile) -> int | None:
    if file.filename and is_parse_image(file.filename):
        return 1
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        return None
    if file.size is not None and file.size > _MAX_IN_MEMORY_PDF_BYTES:
        return None
    try:
        position = file.file.tell()
        try:
            await file.seek(0)
            content = await file.read(_MAX_IN_MEMORY_PDF_BYTES + 1)
        finally:
            await file.seek(position)
    except (OSError, ValueError):
        logger.warning("Could not read uploaded bytes for PDF page count")
        return None
    if len(content) > _MAX_IN_MEMORY_PDF_BYTES:
        return None
    return await asyncio.to_thread(_bounded_count, lambda: fitz.open(stream=content, filetype="pdf"))
