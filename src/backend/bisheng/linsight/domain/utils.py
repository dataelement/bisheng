import asyncio
import json
import os
import re
import uuid
from typing import Any

from loguru import logger

from bisheng.api.services.invite_code.invite_code import InviteCodeService
from bisheng.chat_session.domain.schemas.user_message import ComposerReference, serialize_user_question
from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.linsight.domain.models.linsight_execute_task import (
    ExecuteTaskStatusEnum,
    LinsightExecuteTask,
    LinsightExecuteTaskDao,
)
from bisheng.linsight.domain.models.linsight_session_version import (
    LinsightSessionVersion,
    LinsightSessionVersionDao,
    SessionVersionStatusEnum,
)
from bisheng.linsight.domain.services.task_failure_payload import task_failure_payload
from bisheng.utils import util


# Get all manipulated files in a task
async def get_all_files_from_session(
    execution_tasks: list[LinsightExecuteTask], file_details: list[dict]
) -> list[Any] | list[Exception | BaseException | None]:
    """
    Get all manipulated files in a session
    :param file_details:
    :param execution_tasks: Execute Task List
    :return: List with file details
    """
    # Platform-provided skills, user uploads and scratch files are not session
    # output. Recording them put thousands of skill files into output_result and
    # uploaded each one again when the task finished.
    all_from_session_files = [
        file for file in file_details if _zone_of(file.get("rel_path") or "") not in NON_DELIVERABLE_ZONES
    ]

    # Deduplication
    seen = set()
    all_from_session_files = [
        file
        for file in all_from_session_files
        if (file_tuple := (file["file_name"], file["file_path"], file["file_md5"])) not in seen
        and not seen.add(file_tuple)
    ]

    if not all_from_session_files:
        logger.warning("No files found that were manipulated in the session")
        return []

    # Upload files toMinIO
    async def upload_file_to_minio(file_info: dict) -> dict | None:
        """Upload files toMinIOand returns file information"""
        try:
            minio_client = await get_minio_storage()
            # ASCII-only object key (file_id + ext). A non-ASCII key breaks presigned
            # URL signatures on some S3-compatible backends (e.g. Huawei OBS → 403
            # SignatureDoesNotMatch). The original name stays on file_info["file_name"]
            # for display/download — the object key never needs to be human-readable.
            ext = os.path.splitext(file_info["file_name"])[1]
            object_name = f"linsight/session_files/{execution_tasks[0].session_version_id}/{file_info['file_id']}{ext}"
            # Use async upload if available, otherwise wrap sync call
            await minio_client.put_object(
                bucket_name=minio_client.bucket, object_name=object_name, file=file_info["file_path"]
            )
            file_info["file_url"] = object_name
            return file_info
        except Exception as e:
            logger.error(f"Upload files toMinIOKalah {file_info['file_name']}: {e}")
            return None

    # Upload files in parallel toMinIO
    upload_tasks = [upload_file_to_minio(file_info) for file_info in all_from_session_files]
    upload_results = await asyncio.gather(*upload_tasks, return_exceptions=True)
    # Filter failed uploads
    all_from_session_files = [
        result for result in upload_results if result is not None and not isinstance(result, Exception)
    ]
    # Record failed uploads
    failed_uploads = [result for result in upload_results if isinstance(result, Exception)]

    if failed_uploads:
        logger.warning(f"Some files failed to upload: {len(failed_uploads)} files")

    logger.debug(
        f"Number of files manipulated in the session: {len(all_from_session_files)}Document Description: {all_from_session_files}"
    )

    return all_from_session_files


# Workspace zones of the task working dir (design §9.3.2). ``output/`` is the
# delivery zone. Everything in NON_DELIVERABLE_ZONES is provisioned or scratch
# state that the agent did not author as a product:
#   scratch/ — intermediate files the agent explicitly marked as throwaway
#   uploads/ — the user's own source files
#   skills/  — skill bundles the platform copies in at task start
#              (skill_provisioning.WORKSPACE_SKILLS_DIR)
#
# The last two are written by deepagents itself, through the same WorkspaceBackend:
#   large_tool_results/   — a tool result too big to inline (FilesystemMiddleware)
#   conversation_history/ — history evicted by the summarization middleware
# They are context-overflow spill, not something the agent authored. Without them
# here, a run that ends with an empty output/ falls through to the baseline-diff
# branch of ``select_deliverables`` and hands the user a raw tool dump as its
# "deliverable" — and because an offloaded file is named after a tool_call_id it
# usually has NO extension, which sorts it AHEAD of any real .png chart. bisheng
# cannot stop deepagents writing these, so they are excluded here instead.
OUTPUT_ZONE = "output"
SCRATCH_ZONE = "scratch"
UPLOADS_ZONE = "uploads"
SKILLS_ZONE = "skills"
LARGE_TOOL_RESULTS_ZONE = "large_tool_results"
CONVERSATION_HISTORY_ZONE = "conversation_history"
NON_DELIVERABLE_ZONES = frozenset(
    {SCRATCH_ZONE, UPLOADS_ZONE, SKILLS_ZONE, LARGE_TOOL_RESULTS_ZONE, CONVERSATION_HISTORY_ZONE}
)


def snapshot_file_paths(file_dir: str) -> set[str]:
    """Absolute paths of every file currently in ``file_dir``.

    Taken once at task start (right after the uploaded sources are prefetched) so
    the deliverable scan can later tell "the agent produced this" from "this was
    already here". Without the baseline the working dir is undifferentiated: the
    prefetched upload sources sit at the root next to anything the agent writes.
    """
    if not file_dir or not os.path.exists(file_dir):
        return set()
    return set(util.read_files_in_directory(file_dir))


def snapshot_file_fingerprints(file_dir: str) -> dict[str, str]:
    """Absolute path → md5 for every file currently in ``file_dir``.

    Same moment as :func:`snapshot_file_paths`, plus the digest so a later
    overwrite of an inherited ``output/*.md`` is distinguishable from a leftover.
    """
    if not file_dir or not os.path.exists(file_dir):
        return {}
    fingerprints: dict[str, str] = {}
    for path in util.read_files_in_directory(file_dir):
        try:
            fingerprints[path] = util.calculate_md5(path)
        except OSError:
            continue
    return fingerprints


def fingerprint_file(path: str) -> str:
    """md5 of one file; empty string when the path cannot be read."""
    try:
        return util.calculate_md5(path)
    except OSError:
        return ""


def _baseline_path_set(
    baseline_paths: set[str] | dict[str, str] | None,
) -> set[str] | None:
    if baseline_paths is None:
        return None
    if isinstance(baseline_paths, dict):
        return set(baseline_paths)
    return baseline_paths


def _is_unmodified_leftover(
    file_info: dict,
    baseline_paths: set[str] | dict[str, str] | None,
) -> bool:
    """True when this path was already present at start with the same bytes."""
    if not isinstance(baseline_paths, dict):
        return False
    path = file_info.get("file_path") or ""
    start_md5 = baseline_paths.get(path) or baseline_paths.get(os.path.normpath(path))
    current_md5 = file_info.get("file_md5")
    return bool(start_md5) and bool(current_md5) and start_md5 == current_md5


# Text deliverables whose body can link to sibling files (charts, images).
_REFERENCING_EXTS = frozenset({".md", ".markdown", ".html", ".htm"})
# Reports are small; the cap only guards against a pathological file.
_REFERENCE_SCAN_LIMIT = 2 * 1024 * 1024


def _leftovers_referenced_by(fresh: list[dict], leftovers: list[dict]) -> list[dict]:
    """Leftover files that a fresh markdown/html deliverable links to.

    Matched by the leftover's path relative to the referencing file's directory
    (``charts/x.png`` from ``output/report.md``) or by its workspace-relative path.
    """
    if not leftovers:
        return []
    texts: list[tuple[str, str]] = []
    for info in fresh:
        path = info.get("file_path") or ""
        if os.path.splitext(path)[1].lower() not in _REFERENCING_EXTS:
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                texts.append((os.path.dirname(info.get("rel_path") or ""), f.read(_REFERENCE_SCAN_LIMIT)))
        except OSError:
            continue
    if not texts:
        return []
    referenced = []
    for info in leftovers:
        rel_path = (info.get("rel_path") or "").replace(os.sep, "/")
        if not rel_path:
            continue
        for base_dir, text in texts:
            relative = os.path.relpath(rel_path, base_dir or ".").replace(os.sep, "/")
            if relative in text or rel_path in text:
                referenced.append(info)
                break
    return referenced


def _zone_of(rel_path: str) -> str:
    """First path segment of a workspace-relative path ('' for root-level files)."""
    head = rel_path.replace(os.sep, "/").split("/", 1)
    return head[0] if len(head) > 1 else ""


# How likely a file type is to BE the deliverable rather than a part of one.
# A task's output/ zone is almost always "one main artifact + its ingredients":
# charts and images belong to the report, not the other way round. Ranking by type
# therefore picks the headline artifact far more reliably than recency does — a run
# that writes 报告.docx and then renders three charts ends with a PNG as its newest
# file, which is exactly the wrong thing to put in "已为您整理好 X".
_DELIVERABLE_TYPE_RANK: dict[str, int] = {
    # documents — the headline artifact in almost every task
    ".md": 0,
    ".markdown": 0,
    ".docx": 0,
    ".doc": 0,
    ".pdf": 0,
    ".html": 0,
    ".htm": 0,
    ".rtf": 0,
    ".odt": 0,
    # spreadsheets
    ".xlsx": 1,
    ".xls": 1,
    ".csv": 1,
    ".ods": 1,
    # presentations
    ".pptx": 2,
    ".ppt": 2,
    ".odp": 2,
    # images / charts — nearly always an ingredient of a report, not the report
    ".png": 4,
    ".jpg": 4,
    ".jpeg": 4,
    ".gif": 4,
    ".svg": 4,
    ".webp": 4,
    ".bmp": 4,
}
# Unknown extensions (.zip, .ipynb, …) sit between presentations and images: they
# can legitimately be the deliverable, so they must not lose to a chart.
_DEFAULT_TYPE_RANK = 3


def _type_rank(file_info: dict) -> int:
    ext = os.path.splitext(file_info.get("file_name") or "")[1].lower()
    return _DELIVERABLE_TYPE_RANK.get(ext, _DEFAULT_TYPE_RANK)


# Plain-text formats a task writes first and then renders into what the user asked
# for: the office skills draft 报告.md and build 报告.docx / .pptx from it. When the
# rendered sibling exists, the draft is an intermediate, not the deliverable.
_DRAFT_EXTS = frozenset({".md", ".markdown", ".txt"})
_IMAGE_TYPE_RANK = 4


def _draft_key(file_info: dict) -> tuple[str, str]:
    rel_path = (file_info.get("rel_path") or file_info.get("file_name") or "").replace(os.sep, "/")
    stem = os.path.splitext(os.path.basename(rel_path))[0].lower()
    return os.path.dirname(rel_path), stem


def _deliverable_sort_keys(selected: list[dict]) -> dict[int, tuple[int, int, float]]:
    """Sort key per file: (effective type rank, is demoted draft, -mtime).

    Recency cannot separate a draft from its rendering: both are written in the
    same run, and the draft is often touched last (a final edit, or a workspace
    sync that rewrites mtimes). So a draft that has a rendered sibling — same
    directory, same stem, a non-draft and non-image extension — takes that
    sibling's rank and sorts right after it. A draft without one keeps its own rank.
    """
    rendered_rank: dict[tuple[str, str], int] = {}
    for info in selected:
        ext = os.path.splitext(info.get("file_name") or "")[1].lower()
        rank = _type_rank(info)
        if ext in _DRAFT_EXTS or rank >= _IMAGE_TYPE_RANK:
            continue
        key = _draft_key(info)
        rendered_rank[key] = min(rank, rendered_rank.get(key, rank))

    keys: dict[int, tuple[int, int, float]] = {}
    for info in selected:
        ext = os.path.splitext(info.get("file_name") or "")[1].lower()
        mtime = -(info.get("file_mtime") or 0.0)
        sibling_rank = rendered_rank.get(_draft_key(info)) if ext in _DRAFT_EXTS else None
        if sibling_rank is not None:
            keys[id(info)] = (sibling_rank, 1, mtime)
        else:
            keys[id(info)] = (_type_rank(info), 0, mtime)
    return keys


# --- Deliverable format guard ------------------------------------------------
# Leading bytes every container format is REQUIRED to start with. A run that
# cannot actually build one of these has been observed writing prose under the
# name instead — a 310-byte outline opening with 「虚拟生成的PPT文件内容」 saved as
# ``output/presentation.pptx`` — and every downstream check passed it: right zone,
# new file, non-empty. The user downloads something PowerPoint refuses to open and
# nothing in the run says why.
#
# Only formats whose first bytes are FIXED appear here. A text deliverable
# (.md / .csv / .html / .svg / .txt) may legitimately begin with any byte, so it
# has no entry and is never judged; neither is an extension outside this table.
# Being narrow is the point: a wrongly dropped real deliverable is worse than a
# fake one getting through, since the fake at least leaves the answer to explain.
_ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_OLE2_SIGNATURE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)
_FORMAT_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    # OOXML and OpenDocument are zip containers
    ".docx": _ZIP_SIGNATURES,
    ".xlsx": _ZIP_SIGNATURES,
    ".pptx": _ZIP_SIGNATURES,
    ".odt": _ZIP_SIGNATURES,
    ".ods": _ZIP_SIGNATURES,
    ".odp": _ZIP_SIGNATURES,
    # legacy Office is an OLE2 compound file
    ".doc": _OLE2_SIGNATURE,
    ".xls": _OLE2_SIGNATURE,
    ".ppt": _OLE2_SIGNATURE,
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
}
_SIGNATURE_READ_BYTES = 8


def deliverable_format_error(file_info: dict) -> str | None:
    """Why this file cannot be what its name promises — ``None`` when it can.

    Reads the first few bytes only. Deliberately silent (returns ``None``) for
    formats with no fixed header, extensions outside the table, and files that
    could not be opened at all: an unreadable file is a different failure that the
    upload reports on its own, and accusing it here would just add noise.
    """
    name = file_info.get("file_name") or os.path.basename(file_info.get("file_path") or "")
    ext = os.path.splitext(name)[1].lower()
    signatures = _FORMAT_SIGNATURES.get(ext)
    if not signatures:
        return None
    try:
        with open(file_info.get("file_path") or "", "rb") as fh:
            head = fh.read(_SIGNATURE_READ_BYTES)
    except OSError:
        return None
    if any(head.startswith(signature) for signature in signatures):
        return None
    return f"content does not match its {ext} extension (starts with {head!r})"


def detect_invalid_deliverables(
    file_details: list[dict], baseline_paths: set[str] | dict[str, str] | None = None
) -> list[dict]:
    """Selected deliverables whose bytes contradict the format their name promises.

    The diagnostic twin of :func:`detect_phantom_deliverables`: that one reports a
    file the answer claims but the run never wrote, this one reports a file that
    exists but is not what it says it is. Both only ever describe — the fake is
    dropped from the result, never "repaired" into something it isn't, because a
    repair would once again leave the run looking healthy.

    Judged over :func:`select_deliverables` rather than the whole listing: a stray
    half-written file under ``scratch/`` is not being delivered to anyone, and
    reporting it would bury the finding that matters.
    """
    invalid: list[dict] = []
    for file_info in select_deliverables(file_details, baseline_paths):
        reason = deliverable_format_error(file_info)
        if reason:
            invalid.append(
                {
                    "file_name": file_info.get("file_name"),
                    "rel_path": file_info.get("rel_path"),
                    "reason": reason,
                }
            )
    return invalid


# Read File Directory File Details
async def read_file_directory(file_dir: str) -> list[dict[str, Any]]:
    """Read file details in file directory"""
    if not file_dir or not os.path.exists(file_dir):
        return []

    files = util.read_files_in_directory(file_dir)
    file_details = []
    for file in files:
        file_md5 = await util.async_calculate_md5(file)
        try:
            file_mtime = os.path.getmtime(file)
        except OSError:
            # raced away between listing and stat; sorts last, still listed
            file_mtime = 0.0
        file_details.append(
            {
                "file_name": os.path.basename(file),
                "file_path": file,
                # workspace-relative path — carries the zone (output/ vs scratch/
                # vs root), which ``file_path`` alone cannot express portably
                "rel_path": os.path.relpath(file, file_dir),
                "file_mtime": file_mtime,
                "file_md5": file_md5,
                "file_id": uuid.uuid4().hex[:8],  # Generate unique filesID
            }
        )

    return file_details


_IMAGE_BATCH = re.compile(r"image_([0-9a-f]{32})_[0-9]{3}\.(?:png|jpg|webp)$")


def select_deliverables(
    file_details: list[dict], baseline_paths: set[str] | dict[str, str] | None = None
) -> list[dict]:
    """Pick the run's deliverables out of the working-dir listing, best first.

    Two ordered criteria, no text matching:

    1. **The ``output/`` zone** — the delivery contract every writer is pointed at
       (the code interpreter now relocates root-level writes into it, and the
       kernel prompt tells ``write_file`` to use it). A follow-up turn inherits
       the previous ``output/``, so an unmodified leftover (same path + md5 as
       the start-of-run fingerprint dict) is not this run's deliverable, unless
       a fresh markdown/html deliverable links to it. If nothing there is fresh,
       the zone is treated as empty so a missing ``write_file`` falls through to
       fallback instead of republishing last turn's report. A path-only ``set``
       baseline cannot tell overwrite from leftover, so this filter is skipped
       for that shape (older callers / tests).
    2. **Files this run created**, when ``output/`` came up empty — a deliverable
       written to an off-contract path is still a deliverable. Requires the task's
       start-of-run ``baseline_paths``; without it this criterion is skipped rather
       than guessed at.

    ``NON_DELIVERABLE_ZONES`` is excluded under BOTH criteria. ``skills/`` matters
    most for criterion 2: the platform copies skill bundles into the workspace at
    task start — after the baseline snapshot — so without the exclusion every
    ``SKILL.md`` in every provisioned bundle counts as "created this run" and a run
    that produced no output/ file delivers ~100 skill files as its result.

    Replaces the legacy "file name appears verbatim in the answer" heuristic, which
    was both too weak (the model routinely finishes without naming its file, so a
    real deliverable degraded into a synthesized ``报告.md``) and too strong (an
    uploaded source the model merely mentioned was promoted to deliverable — and,
    because ``os.walk`` yields the root before subdirectories, could outrank the
    real ``output/`` file and become the headline artifact).

    The two criteria are mutually exclusive. The result is ordered by file TYPE
    first and recency second (see ``_DELIVERABLE_TYPE_RANK``; a draft sorts right
    after its rendered sibling, see ``_deliverable_sort_keys``), so ``files[0]`` — the
    frontend's "已为您整理好 X" headline — is a deliberate pick rather than whatever
    ``os.walk`` happened to enumerate first (previously that was filesystem-
    dependent, and since ``os.walk`` is top-down it favoured root-level files over
    the real ``output/`` deliverable).
    """
    candidates = []
    for file_info in file_details:
        rel_path = file_info.get("rel_path") or os.path.basename(file_info.get("file_path") or "")
        zone = _zone_of(rel_path)
        if zone in NON_DELIVERABLE_ZONES:
            continue
        candidates.append((file_info, zone))

    selected = [info for info, zone in candidates if zone == OUTPUT_ZONE]
    # Fingerprint dict only: deliver what this run wrote or overwrote, per file.
    # A follow-up turn inherits the whole previous output/, so keeping the zone
    # whenever anything in it changed republished every earlier deliverable (a
    # turn asking for one docx came back with the previous turns' pptx/html/xlsx
    # too). Leftovers a fresh report links to stay: the preview resolves a
    # markdown image against the delivered file list, so dropping one breaks it.
    if selected and isinstance(baseline_paths, dict):
        fresh = [info for info in selected if not _is_unmodified_leftover(info, baseline_paths)]
        leftovers = [info for info in selected if _is_unmodified_leftover(info, baseline_paths)]
        selected = fresh + _leftovers_referenced_by(fresh, leftovers) if fresh else []

    path_set = _baseline_path_set(baseline_paths)
    if not selected and path_set is not None:
        # `is not None`, not truthiness: an EMPTY baseline is the common case (a task
        # with no uploaded files prefetches nothing), and it is precisely the case
        # where every file present was produced by this run. Only `None` — no
        # baseline captured at all — means "cannot tell", and then we do not guess.
        selected = [info for info, _ in candidates if info.get("file_path") not in path_set]

    # Type first, recency second. The frontend takes ``[0]`` as the headline file
    # and lists the rest under it, so this ordering is user-visible: it must be a
    # deliberate "which of these IS the deliverable" answer, not enumeration order.
    # A draft with a rendered sibling (报告.md next to 报告.docx) sorts after it.
    sort_keys = _deliverable_sort_keys(selected)
    selected.sort(key=lambda info: sort_keys[id(info)])
    # A provider's ordered image set occupies the same slots as before. Sorting
    # by descending file mtime alone would reverse that set on the task endpoint.
    positions = {}
    for index, info in enumerate(selected):
        if match := _IMAGE_BATCH.fullmatch(info.get("file_name") or ""):
            positions.setdefault(match[1], []).append(index)
    for indexes in positions.values():
        ordered = sorted((selected[i] for i in indexes), key=lambda item: item["file_name"])
        for index, item in zip(indexes, ordered, strict=True):
            selected[index] = item
    return selected


# Get the final result file
async def get_final_result_file(
    session_model: LinsightSessionVersion,
    file_details,
    baseline_paths: set[str] | dict[str, str] | None = None,
) -> list[dict]:
    """
    Get the final result file
    :param file_details:
    :param session_model: LinsightSessionVersion Model Instance
    :param baseline_paths: start-of-run paths (set) or path→md5 fingerprints (dict)
    :return: List containing final result file information
    """
    # Final Result File. A file whose bytes contradict its extension is dropped
    # here rather than uploaded: handing the user a .pptx PowerPoint cannot open is
    # worse than handing them nothing, and "nothing" is at least visible. The drop
    # is recorded on the session by the caller (detect_invalid_deliverables) and
    # logged here so it is never silent.
    final_result_files = []
    for file_info in select_deliverables(file_details, baseline_paths):
        reason = deliverable_format_error(file_info)
        if reason:
            if _IMAGE_BATCH.fullmatch(file_info.get("file_name") or ""):
                from bisheng_langchain.gpts.tools.image_generation.tool import ImageGenerationError

                raise ImageGenerationError("成图已损坏，无法交付。")
            logger.warning(
                "[linsight-invalid-deliverable] session={} dropping {!r}: {}",
                session_model.id,
                file_info.get("rel_path") or file_info.get("file_name"),
                reason,
            )
            continue
        final_result_files.append(
            {
                "file_name": file_info["file_name"],
                "file_path": file_info["file_path"],
                "file_md5": file_info["file_md5"],
                "file_id": file_info["file_id"],
            }
        )

    async def upload_file_to_minio(final_file_info: dict) -> dict | None:
        """Upload files toMinIOand returns file information"""
        try:
            # ASCII-only object key (file_id + ext) — non-ASCII keys break presigned
            # signatures on some S3-compatible backends (Huawei OBS → 403). Display
            # name stays on final_file_info["file_name"].
            ext = os.path.splitext(final_file_info["file_name"])[1]
            object_name = f"linsight/final_result/{session_model.id}/{final_file_info['file_id']}{ext}"
            # Use async upload if available, otherwise wrap sync call
            minio_client = await get_minio_storage()
            await minio_client.put_object(
                bucket_name=minio_client.bucket, object_name=object_name, file=final_file_info["file_path"]
            )
            final_file_info["file_url"] = object_name
            return final_file_info
        except Exception as e:
            logger.error(f"Upload files toMinIOKalah {final_file_info['file_name']}: {e}")
            return None

    # Upload files toMinIO (Parallel Processing)
    if final_result_files:
        upload_tasks = [upload_file_to_minio(final_file_info) for final_file_info in final_result_files]

        upload_results = await asyncio.gather(*upload_tasks, return_exceptions=True)
        if any(
            _IMAGE_BATCH.fullmatch(item["file_name"]) and not isinstance(uploaded, dict)
            for item, uploaded in zip(final_result_files, upload_results, strict=True)
        ):
            from bisheng_langchain.gpts.tools.image_generation.tool import ImageGenerationError

            raise ImageGenerationError("成图保存不完整，请核实任务状态。")

        # Filter failed uploads
        final_result_files = [
            result for result in upload_results if result is not None and not isinstance(result, Exception)
        ]

        # Record failed uploads
        failed_uploads = [result for result in upload_results if isinstance(result, Exception)]
        if failed_uploads:
            logger.warning(f"Some files failed to upload: {len(failed_uploads)} files")

    return final_result_files


# Filename of the synthesized fallback report (design §9.3.2 output/ zone).
FALLBACK_REPORT_NAME = "报告.md"


# --- Phantom deliverable detection ------------------------------------------
# A model sometimes signs off with "已保存为 详细分析报告.md" having never called
# write_file. That is a MODEL defect, and the kernel prompt already forbids it
# (agent_factory §3 and §风格). What the platform owes is evidence, not a repair:
# an earlier revision of this module answered the false claim by creating the
# file, which left the run looking healthy and made the defect unmeasurable.

# Extensions the delivery contract can actually produce. Deliberately the same set
# the client treats as a deliverable link (artifactUtils.DELIVERABLE_LINK_EXT) so a
# link rendered "未生成" in the UI and a phantom logged here can never disagree.
# .md alone would miss the likeliest claim of all: steps 3c/3d make export_docx /
# export_pdf the closing action, so "已导出 报告.docx" is exactly where a run that
# ran out of turns stops.
_DELIVERABLE_EXTS = (".md", ".markdown", ".html", ".htm", ".docx", ".pdf")
_DELIVERABLE_EXT_RE = "(?:md|markdown|html?|docx|pdf)"

# Markdown link, captured as a PAIR: the visible text and the target. Only the
# target carries the path, so only the target can decide the zone — see
# _is_deliverable_claim.
_CLAIMED_LINK_RE = re.compile(
    rf"\[([^\]\n]+\.{_DELIVERABLE_EXT_RE})\]\(([^)\n]+)\)|\[[^\]\n]*\]\(([^)\n]+\.{_DELIVERABLE_EXT_RE})\)",
    re.IGNORECASE,
)
# Prose claim. The save verb is load-bearing: without it a bare mention
# ("整理成 总结.md 交给团队") is a plan, not a claim.
_CLAIMED_PROSE_RE = re.compile(
    r"(?:已(?:将)?(?:保存|写入|生成|导出)|保存至|保存为|导出为|内容已保存至)"
    rf"\s*[「\"'`【\[]?((?:[^\s。，,；;\n「」\"'`】\]<>]+/)*[^\s。，,；;\n「」\"'`】\]<>/]+\.{_DELIVERABLE_EXT_RE})",
    re.IGNORECASE,
)
# Bare output/ path anywhere in the answer.
_CLAIMED_OUTPUT_PATH_RE = re.compile(
    rf"(?<![\w/])({OUTPUT_ZONE}/[^\s。，,；;\n「」\"'`】\]<>()]+\.{_DELIVERABLE_EXT_RE})",
    re.IGNORECASE,
)

# Anything with a URL scheme (http:, https:, //cdn…, data:) is a citation, not a
# claim about this run's workspace.
_URL_SCHEME_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:)?//|^[a-z][a-z0-9+.-]*:", re.IGNORECASE)


def _is_deliverable_claim(ref: str) -> bool:
    """Whether a captured reference is a claim about THIS run's deliverables.

    A model may legitimately cite an external URL ending in .pdf, quote back an
    uploaded source under uploads/, or point at an intermediate note in scratch/.
    None of those are deliverables — select_deliverables excludes those zones
    outright — so counting them as claims would make the detector fire on nearly
    every turn that reads a user file, and the signal would be worthless inside a
    week. Only a bare filename (which the delivery contract reads as output/) or
    an explicit output/ path qualifies.
    """
    ref = (ref or "").strip().replace("\\", "/")
    if not ref or _URL_SCHEME_RE.match(ref):
        return False
    return _zone_of(ref.lstrip("/")) in ("", OUTPUT_ZONE)


def _sanitize_deliverable_filename(name: str | None) -> str | None:
    """Keep only a safe deliverable basename from a model-supplied reference."""
    if not name:
        return None
    cleaned = os.path.basename(name.replace("\\", "/").strip())
    if not cleaned or cleaned in {".", ".."} or ".." in cleaned:
        return None
    if not cleaned.lower().endswith(_DELIVERABLE_EXTS):
        return None
    if len(cleaned) > 200:
        return None
    return cleaned


def extract_claimed_deliverable_filenames(answer: str) -> list[str]:
    """Deliverable filenames the answer claims to have produced, in order.

    Detection only — nothing here materialises anything.
    """
    text = (answer or "").strip()
    if not text:
        return []
    refs: list[str] = []
    for match in _CLAIMED_LINK_RE.finditer(text):
        text_ref, target, target_only = match.group(1), match.group(2), match.group(3)
        # The target decides the zone for both halves: a link written
        # [briefing.md](uploads/briefing.md) has a bare-looking text but is a
        # reference to the user's own upload, not a claim.
        if text_ref is not None:
            if _is_deliverable_claim(target):
                refs.append(text_ref)
        elif target_only is not None:
            refs.append(target_only)
    for pattern in (_CLAIMED_PROSE_RE, _CLAIMED_OUTPUT_PATH_RE):
        refs.extend(match.group(1) for match in pattern.finditer(text))

    seen: set[str] = set()
    names: list[str] = []
    for ref in refs:
        if not _is_deliverable_claim(ref):
            continue
        name = _sanitize_deliverable_filename(ref)
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        names.append(name)
    return names


def detect_phantom_deliverables(answer: str, final_files: list[dict] | None) -> list[str]:
    """Deliverables the answer claims exist that the run never actually produced.

    Compared against the REAL file list rather than only running when it is empty,
    so "wrote a.md, claimed a.md and b.md" is caught too — that is the common
    shape, and the one a fabricating fallback could never have surfaced.

    Case-insensitive on purpose: a case-only mismatch is a resolver problem, not
    evidence that the model lied, and a false accusation is worse than a miss in
    something whose only job is diagnosis.
    """
    claimed = extract_claimed_deliverable_filenames(answer)
    if not claimed:
        return []
    real = {(f.get("file_name") or "").strip().lower() for f in (final_files or [])}
    real.discard("")
    return [name for name in claimed if name.lower() not in real]


async def build_fallback_report_file(session_model: LinsightSessionVersion, answer: str, file_dir: str) -> list[dict]:
    """Backstop deliverable when the agent produced no ``output/`` file (F035).

    Weak models sometimes loop on planning (``write_todos``) and finish without
    ever calling ``write_file``, so :func:`get_final_result_file` finds nothing
    and the task ends with no report. To guarantee a deliverable, materialise the
    final answer as a markdown report under ``output/`` and upload it as a final
    result file (same MinIO scheme as real deliverables).

    Best-effort: returns ``[]`` on empty answer or any failure so the empty-handed
    completion still proceeds.
    """
    answer = (answer or "").strip()
    if not answer:
        return []
    try:
        from bisheng.citation.domain.services.citation_prompt_helper import unescape_citation_markers

        answer = unescape_citation_markers(answer)
        output_dir = os.path.join(file_dir, "output")
        os.makedirs(output_dir, exist_ok=True)
        local_path = os.path.join(output_dir, FALLBACK_REPORT_NAME)
        with open(local_path, "w", encoding="utf-8") as f:
            f.write(answer)
        file_md5 = await util.async_calculate_md5(local_path)

        # ASCII-only object key (file_id + ext): FALLBACK_REPORT_NAME is Chinese
        # ("报告.md"), and a non-ASCII key breaks presigned signatures on some
        # S3-compatible backends (Huawei OBS → 403). The Chinese name is kept as the
        # display/download file_name.
        file_id = uuid.uuid4().hex[:8]
        ext = os.path.splitext(FALLBACK_REPORT_NAME)[1]
        object_name = f"linsight/final_result/{session_model.id}/{file_id}{ext}"
        minio_client = await get_minio_storage()
        await minio_client.put_object(bucket_name=minio_client.bucket, object_name=object_name, file=local_path)
        logger.info("Fallback report synthesized from answer (no output/ deliverable was produced)")
        return [
            {
                "file_name": FALLBACK_REPORT_NAME,
                "file_path": local_path,
                "file_md5": file_md5,
                "file_id": file_id,
                "file_url": object_name,
            }
        ]
    except Exception as e:
        logger.warning(f"fallback report generation failed: {e}")
        return []


# Initiateworkerwhen checking for incomplete tasks and terminating
async def check_and_terminate_incomplete_tasks(node_id: str) -> None:
    """
    Check for incomplete tasks and terminate
    """

    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.linsight.worker import NodeManager

    redis_client = await get_redis_client()  # Get Redis Client
    node_manager = NodeManager(redis_client, node_id)  # Get Node Manager Instance

    # Worker-startup cleanup runs in the standalone Linsight worker without an
    # HTTP request, so no tenant ContextVar is set. Under multi_tenant.enabled the
    # first DAO query would otherwise raise NoTenantContextError (20004). This is a
    # deliberate cross-tenant sweep — it terminates every tenant's orphaned
    # IN_PROGRESS tasks — so bypass the tenant filter for the whole DB body.
    with bypass_tenant_filter():
        try:
            # Get all incomplete tasks from the database
            incomplete_tasks = await LinsightSessionVersionDao.get_session_versions_by_status(
                status=SessionVersionStatusEnum.IN_PROGRESS
            )

            if not incomplete_tasks:
                return

            tasks_to_terminate = []
            user_ids_to_rollback = set()
            # Sessions whose owner still had a heartbeat key on the first look.
            looks_alive: list[tuple[Any, str]] = []

            for session in incomplete_tasks:
                session_id = session.id

                # Check task ownership in Redis
                owner_key = f"linsight:task:owner:{session_id}"
                owner_node_id = await redis_client.aget(owner_key)

                if not owner_node_id:
                    # No owned node, task needs to be cleaned up.
                    logger.warning(f"Task {session_id} has no owner in Redis. Marking as failed.")
                    tasks_to_terminate.append(session_id)
                    user_ids_to_rollback.add(session.user_id)
                elif not await node_manager.is_node_alive(owner_node_id):
                    # Node is dead, task needs to be cleaned up.
                    logger.warning(f"Task {session_id} owner {owner_node_id} is dead. Marking as failed.")
                    tasks_to_terminate.append(session_id)
                    user_ids_to_rollback.add(session.user_id)
                else:
                    looks_alive.append((session, owner_node_id))

            # A heartbeat key outlives its node by up to one TTL. A replacement pod
            # usually starts within seconds of the old one being killed (eviction:
            # old pod ended 15:07:20, new one started 15:07:24), so on the first
            # look the dead node's key is still there and its tasks were skipped
            # for good: this sweep runs once, and nothing else ever fails them.
            # Wait one TTL and look again. A live node refreshes its key every
            # ``interval`` seconds and is still there; a dead node's key is gone.
            if looks_alive:
                await asyncio.sleep(node_manager.ttl + 1)
                for session, owner_node_id in looks_alive:
                    if await node_manager.is_node_alive(owner_node_id):
                        logger.info(f"Task {session.id} is running on active node {owner_node_id}. Skipping.")
                        continue
                    logger.warning(f"Task {session.id} owner {owner_node_id} stopped its heartbeat. Marking as failed.")
                    tasks_to_terminate.append(session.id)
                    user_ids_to_rollback.add(session.user_id)

            # 3. Batch-terminate only the sessions selected above.
            if tasks_to_terminate:
                await LinsightSessionVersionDao.batch_update_session_versions_status(
                    session_version_ids=tasks_to_terminate,
                    status=SessionVersionStatusEnum.FAILED,
                    output_result={"error_message": "Worker node crash detected"},
                )

                # Update the execution-task status for the terminated sessions.
                await LinsightExecuteTaskDao.batch_update_status_by_session_version_id(
                    session_version_ids=tasks_to_terminate,
                    status=ExecuteTaskStatusEnum.FAILED,
                    where=(
                        LinsightExecuteTask.status != ExecuteTaskStatusEnum.SUCCESS,
                        LinsightExecuteTask.status != ExecuteTaskStatusEnum.FAILED,
                    ),
                )

                for session_version_id in tasks_to_terminate:
                    await announce_stranded_session_failure(session_version_id)

            logger.warning(f"Terminated {len(tasks_to_terminate)} incomplete tasks due to worker node crash.")

            system_config = await settings.aget_all_config()
            # DapatkanLinsight_invitation_code
            linsight_invitation_code = system_config.get("linsight_invitation_code", False)

            # Rollback invite code
            if linsight_invitation_code:
                for user_id in user_ids_to_rollback:
                    try:
                        await InviteCodeService.revoke_invite_code(user_id=user_id)
                        logger.info(f"User Rolled Back {user_id} Invitation code for")
                    except Exception as e:
                        logger.error(f"Rollback user {user_id} Invitation code failed for: {e}")

            else:
                logger.warning(
                    "Not enabled in system configuration Linsight Invitation code function, skip rollback operation"
                )

            logger.info("Check and terminate incomplete task action completed")
        except Exception as e:
            logger.error(f"Exception occurred while checking and terminating incomplete tasks: {e}")
            return


async def announce_stranded_session_failure(session_version_id: str) -> None:
    """Deliver the terminal events of a task whose worker died before sending them.

    A failure recorded by anyone other than the run itself (the worker-startup
    crash sweep, the worker's force-fail backstop) used to write the DB only. The
    task panel learns about the end of a run solely from the task-message-stream
    queue, and its on-open DB reconcile cannot help either: when the pod restarts,
    the client relinks before the new worker's sweep has run, sees IN_PROGRESS,
    and then waits on a queue nobody will ever write to again. Measured on a
    customer site: the DB said FAILED while the page spun for two hours.

    So mirror ``_handle_task_failure``: land the failed turn in the conversation,
    overwrite the Redis copies that still say in-progress, push TASK_END for every
    converged task row and close with ERROR_MESSAGE. Caller must have already
    written the FAILED status. Best-effort: one session's failure here must not
    stop the sweep over the rest.
    """
    from bisheng.linsight.domain.services.state_message_manager import (
        LinsightStateMessageManager,
        MessageData,
        MessageEventType,
    )

    try:
        session_model = await LinsightSessionVersionDao.get_by_id(session_version_id)
        if session_model is None:
            return
        state_manager = LinsightStateMessageManager(session_version_id)

        await state_manager.set_session_version_info(session_model)
        await persist_task_turn_message(session_model)

        task_models = await LinsightExecuteTaskDao.get_by_session_version_id(session_version_id=session_version_id)
        if task_models:
            await state_manager.set_execution_tasks(task_models)
        for task_model in task_models:
            if task_model.status == ExecuteTaskStatusEnum.FAILED:
                await state_manager.push_message(
                    MessageData(event_type=MessageEventType.TASK_END, data=task_model.model_dump())
                )

        await state_manager.push_message(
            MessageData(
                event_type=MessageEventType.ERROR_MESSAGE,
                data=task_failure_payload(session_model.output_result),
            )
        )
    except Exception as e:
        logger.error(f"Failed to announce stranded session failure {session_version_id}: {e}")


async def enqueue_session_for_execution(session_model: LinsightSessionVersion, run_id: str | None = None) -> None:
    """Hand a task-mode session to the Linsight worker queue.

    Single entry point for enqueueing, shared by the unified submit path and the
    ``/workbench/start-execute`` endpoint.

    Enqueueing used to be the CLIENT's job: submit created the session, streamed a
    handoff event, and the browser then called start-execute. Anything that cut
    the stream before that second call — a refresh, a closed tab, a proxy timeout
    — left the session parked at NOT_STARTED with nothing to pick it up. That is
    not hypothetical: a task with 12 attachments spent 19 minutes parsing them
    INSIDE the submit request, the user gave up waiting, and the session sat in
    the table untouched (the conversation lost its task row too, so even the
    task-mode badge disappeared). Ingestion has since moved into the worker, so
    the submit request is short again — but server-side enqueue stays, because
    "the task runs" must not depend on the client still listening.

    Enqueueing twice is harmless: the executor re-reads the session and bails via
    ``_is_session_in_progress`` when it is already running, so the client's
    start-execute stays a safe no-op / late retry.

    ``run_id`` (F004): the run id the unified send entry reserved the
    conversation with. The worker claims the conversation under that id; without
    it the run id is the session version id and the item is exactly the legacy one.
    """
    from bisheng.linsight.worker import LinsightQueue, encode_queue_item

    redis_client = await get_redis_client()
    queue = LinsightQueue("queue", namespace="linsight", redis=redis_client)
    extra = {"run_id": run_id} if run_id is not None else {}
    await queue.put(data=encode_queue_item(session_model.id, tenant_id=session_model.tenant_id, **extra))


async def persist_task_turn_message(session_model: LinsightSessionVersion) -> ChatMessage:
    """F035 Track J (TJ-3): upsert the task turn into the unified conversation.

    A task turn is a plain bot ``ChatMessage`` in the same daily conversation
    (``chat_id == session_id``), marked ``category=\047task\047`` and carrying a
    pointer to the execution detail in ``extra.linsight_session_version_id`` so
    the frontend can lazy-load tasks/sop/files.

    Called twice in a turn's lifecycle: once at execution START (output_result
    empty -> a placeholder row with empty text, so a refresh mid-task/HITL still
    sees the in-flight turn in the stream and can re-hydrate its state by SV) and
    again at COMPLETION (success -> answer; failure -> error_message). Both find
    the existing row for this SV and UPDATE it in place; only the first call
    inserts. This keeps one bot row per task turn and avoids dangling questions.
    """
    output = session_model.output_result or {}
    answer = output.get("answer") or output.get("error_message") or ""
    svid = session_model.id

    # Find an existing bot task row for this SV (placeholder written at start).
    existing_rows = await ChatMessageDao.aget_messages_by_chat_id(
        chat_id=session_model.session_id, category_list=["task"], limit=1000
    )
    matched = []
    for row in existing_rows:
        if not row.is_bot:
            continue
        try:
            row_svid = json.loads(row.extra or "{}").get("linsight_session_version_id")
        except (json.JSONDecodeError, TypeError):
            row_svid = None
        if row_svid == svid:
            matched.append(row)
    if matched:
        if len(matched) > 1:
            # The upsert has no unique key, so two writers racing on an empty
            # conversation each insert a row and the task panel renders twice.
            # The API-side writers now persist before enqueueing (the worker's
            # start-time call then only updates), so this should not recur —
            # log it loudly if it does instead of silently picking one row.
            logger.warning(
                f"persist_task_turn_message: {len(matched)} task rows for svid={svid} "
                f"chat_id={session_model.session_id} ids={[r.id for r in matched]}; updating the first"
            )
        row = matched[0]
        row.message = answer
        return await ChatMessageDao.aupdate_message_model(row)

    return await ChatMessageDao.ainsert_one(
        ChatMessage(
            user_id=session_model.user_id,
            chat_id=session_model.session_id,
            flow_id="",
            type="over",
            is_bot=True,
            sender="AI",
            category="task",
            message=answer,
            extra=json.dumps({"linsight_session_version_id": svid}),
            source=0,
        )
    )


async def get_task_feedback_by_version(session_id: str) -> dict[str, dict]:
    """Map each linsight session_version id -> its task ChatMessage feedback.

    The task result is a bot ``ChatMessage`` (``category="task"``) in the
    conversation ``session_id`` carrying ``extra.linsight_session_version_id``.
    The like/dislike verdict is stored on that ChatMessage row (unified with
    daily / knowledge / channel), so the standalone linsight page rates and
    echoes the highlight via the shared chatmessage feedback instead of a
    linsight-specific column.

    Returns ``{session_version_id: {"message_id": int, "liked": int}}``.
    """
    rows = await ChatMessageDao.aget_messages_by_chat_id(chat_id=session_id, category_list=["task"], limit=1000)
    result: dict[str, dict] = {}
    for row in rows:
        if not row.is_bot:
            continue
        try:
            svid = json.loads(row.extra or "{}").get("linsight_session_version_id")
        except (json.JSONDecodeError, TypeError):
            svid = None
        if svid:
            result[svid] = {"message_id": row.id, "liked": row.liked or 0}
    return result


async def persist_task_user_turn(
    chat_id: str,
    user_id: int,
    question: str,
    files: list[dict] | None = None,
    session_version_id: str | None = None,
    composer_references: list[ComposerReference] | None = None,
) -> ChatMessage:
    """F035 Track J (TJ-3): persist the task user turn into the unified conversation.

    Mirrors the daily-chat question envelope (workstation/chat_service) so the
    user turn renders identically whether or not task mode was on for the round.

    ``session_version_id`` is stamped into ``extra`` the same way the bot task
    turn carries it. That pointer is what lets the worker find this exact row
    again: with the attachment ingest deferred, everything the parse learns about
    the files (the video poster frame above all) only exists minutes after this
    row is written.
    """
    return await ChatMessageDao.ainsert_one(
        ChatMessage(
            user_id=user_id,
            chat_id=chat_id,
            flow_id="",
            type="over",
            is_bot=False,
            sender="User",
            category="question",
            message=serialize_user_question(question, files, composer_references),
            files=json.dumps(files) if files else None,
            extra=json.dumps({"linsight_session_version_id": session_version_id}) if session_version_id else "{}",
            source=0,
        )
    )


async def annotate_task_user_turn_files(session_model: LinsightSessionVersion) -> bool:
    """Back-fill the question row's attachment chips with the ingest result.

    Submit writes the question turn before a single byte has been touched, so the
    per-file parse result it used to carry (``valid`` / ``parsing_status`` /
    ``error_message``, and the video ``cover_filepath`` the chip actually renders)
    has to be written back once the worker has it. Without this a task-mode video
    loses its thumbnail on every reload — the live session only has it because
    the client stamps its own copy in memory.

    ``object_name`` is deliberately left alone: submit already promoted each
    attachment out of the temp bucket, and that key is the one conversation
    deletion sweeps. Returns True when a row was actually rewritten.
    """
    from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl

    processed = session_model.files or []
    if not processed or not session_model.session_id:
        return False

    rows = await ChatMessageDao.aget_messages_by_chat_id(
        chat_id=session_model.session_id, category_list=["question"], limit=1000
    )
    for row in reversed(rows):
        if row.is_bot:
            continue
        try:
            row_svid = json.loads(row.extra or "{}").get("linsight_session_version_id")
        except (json.JSONDecodeError, TypeError):
            continue
        if row_svid != session_model.id:
            continue

        try:
            payload = json.loads(row.message or "{}")
        except (json.JSONDecodeError, TypeError):
            return False
        files = payload.get("files") if isinstance(payload, dict) else None
        if not files:
            return False

        annotated = LinsightWorkbenchImpl.annotate_display_files(files, processed)
        if annotated == files:
            return False
        payload["files"] = annotated
        row.message = json.dumps(payload, ensure_ascii=False)
        row.files = json.dumps(annotated)
        await ChatMessageDao.aupdate_message_model(row)
        return True
    return False


def _extract_user_query(message: str | None) -> str:
    """Unwrap the daily question envelope ``{"query","files"}``; fall back to raw text."""
    if not message:
        return ""
    try:
        data = json.loads(message)
        if isinstance(data, dict) and "query" in data:
            return str(data.get("query") or "")
    except (json.JSONDecodeError, TypeError):
        pass
    return message


def _extract_history_answer(msg: ChatMessage) -> str:
    """Only unwrap workstation answers: a task may itself deliver JSON with a `msg` key."""
    raw = msg.message or ""
    if msg.category != "agent_answer" or not raw:
        return raw
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    # Replay metadata can duplicate the answer and exhaust the history budget.
    if isinstance(data, dict) and data.keys() & {
        "msg",
        "events",
        "steps",
        "thinking_segments",
        "tool_calls",
        "reasoning_content",
    }:
        body = data.get("msg")
        return body if isinstance(body, str) else ""
    return raw


async def build_prior_conversation_summary(chat_id: str, max_chars: int = 8000) -> str:
    """F035 Track J (TJ-5): rebuild prior conversation context from ChatMessage.

    Reads the unified conversation stream (by ``chat_id``) and pairs each user
    question with its following NON-EMPTY bot answer — both daily and task turns.
    The CURRENT task turn is excluded: at submit time its bot ChatMessage is
    created as an EMPTY placeholder (filled with the result only after the task
    finishes), and a turn whose bot answer is empty is skipped — so at task start
    the current question never pairs with an empty "助手:" and is never duplicated
    (it is also seeded directly into the agent input by ``_build_agent_input``).

    ``max_chars`` caps the injected context (design §3.8 — long histories must not
    blow the window). Retention is deterministic head+tail: the FIRST turn (the
    user's original requirements) is ALWAYS kept, the remaining budget holds the
    most-recent turns, and any elided middle turns are flagged. This is truncation,
    not a semantic summary — a true LLM summary is a separate follow-up.
    Returns "" if there is no prior completed Q/A.
    """
    messages = await ChatMessageDao.aget_messages_by_chat_id(chat_id=chat_id, limit=1000)
    pairs: list[str] = []  # chronological "用户/助手" blocks, one per completed turn
    pending_question: str | None = None
    for msg in messages or []:
        if not msg.is_bot:
            pending_question = _extract_user_query(msg.message)
        elif pending_question is not None:
            # The bot message consumes the pending question regardless; only RECORD
            # the pair when the bot actually answered. An empty bot message is the
            # current task turn's placeholder (created at submit, filled with the
            # result only after the task finishes) — pairing it would duplicate the
            # current question with an empty "助手:". An empty answer is not a
            # "completed prior Q/A".
            answer = _extract_history_answer(msg)
            if answer.strip():
                pairs.append(f"用户: {pending_question}\n助手: {answer}")
            pending_question = None

    if not pairs:
        return ""

    # Deterministic head+tail retention (NOT an LLM summary): always keep the
    # FIRST turn — it usually carries the user's original requirements, which a
    # naive "keep most recent" truncation silently drops on long histories,
    # letting the deliverable drift from the founding ask. Fill the rest of the
    # budget with the most-recent turns (newest first); flag any elided middle.
    first = pairs[0]
    rest = pairs[1:]
    kept_tail: list[str] = []
    used = len(first)
    for block in reversed(rest):
        # Always keep at least the most-recent turn; then respect the budget.
        if kept_tail and used + len(block) > max_chars:
            break
        kept_tail.append(block)
        used += len(block)
    kept_tail.reverse()

    dropped = len(rest) - len(kept_tail)
    blocks = [first]
    if dropped > 0:
        blocks.append(f"(...此处省略中间 {dropped} 轮较早对话...)")
    blocks.extend(kept_tail)
    return "# 前情回顾(本会话此前的对话)\n" + "\n".join(blocks)
