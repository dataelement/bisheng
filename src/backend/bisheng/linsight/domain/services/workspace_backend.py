"""Real ``WorkspaceBackend`` for the F035 linsight task mode (Track C, Wave 2).

Truth source is **MinIO** (``workspace/{svid}/``); a local ``file_dir`` acts as
a **write-through cache** so deepagents file tools and the E2B copy-in/out path
share one workspace per session. This is the production swap-in for the C2
``FakeWorkspaceBackend`` stub (``test/linsight/fixtures/fake_workspace_backend.py``).

Design refs: ``features/v2.6.0/035-linsight-task-mode/design.md`` §9.3.2 and
``依赖与契约约定.md`` §3 (C2). It subclasses deepagents'
``FilesystemBackend`` and implements the ``BackendProtocol`` surface
(``read/write/ls/edit`` + ``glob/grep/upload_files/download_files`` and their
``a*`` async versions).

Key properties (design §9.3.2):
  - **write-through**: every ``write``/``edit`` persists to MinIO immediately, so
    MinIO is always the latest truth; clearing the local cache is lossless and a
    parked task resumes by re-materializing from MinIO.
  - **lazy read**: ``read`` serves from cache, lazily fetching from MinIO on a
    cache miss.
  - **ls authoritative from MinIO**: directory listings reflect the object store,
    not just the local cache.
  - **tenant isolation**: every object key is prefixed ``workspace/{svid}/`` and
    the cache lives under a per-session ``file_dir``.

Paths follow the deepagents protocol (absolute, leading ``/``); they are
normalized to workspace-relative keys and ``..`` traversal is rejected.

MinIO layout under ``workspace/{svid}/``:
  - ``uploads/<name>/index.md`` (+ ``images/``) — parsed attachments
  - ``output/`` — deliverables (product area)
  - ``scratch/`` — intermediate state (persistent, not a deliverable)
  - ``manifest.json`` — pointer manifest for large/binary files

**Binary content.** Since the dual-track write (e96ce0017) ``uploads/`` holds the
ORIGINAL xlsx / docx / pdf next to its ``.md`` view, so every read path here must
distinguish text from bytes — see ``_decode_workspace_text``. deepagents requires
the BACKEND to make that call (all four built-in backends do); returning
replace-decoded mojibake with ``encoding="utf-8"`` silently fed U+FFFD to the
model and let ``edit`` corrupt originals.

**Storage growth (known trade-off).** ``seed_workspace_from_previous`` copies
``uploads/`` and ``large_tool_results/`` forward on every follow-up turn, so
those objects are duplicated once per turn (server-side copy — no app-side
bytes, but real stored bytes). Skipping them is NOT an option: the code
interpreter's cross-turn access depends on them, and the prompt forbids
re-running the call that produced an offloaded dump. Reclaim belongs to ops
— a MinIO lifecycle rule on the ``workspace/`` prefix — not to this module;
the seed logs its byte volume so the growth is visible rather than silent.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger
from minio.error import S3Error

from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.linsight.domain.services import file_events


def _is_missing_key(exc: S3Error) -> bool:
    """True when an S3 error means the object simply isn't there (NoSuchKey).

    MinIO raises ``S3Error`` (a frozen dataclass) on a missing object instead of
    returning empty. Workspace reads treat a missing object as a recoverable
    "file not found", so callers map this to ``None`` rather than letting the
    (frozen) exception escape and crash the task.
    """
    return getattr(exc, "code", None) == "NoSuchKey"


try:
    from deepagents.backends.filesystem import FilesystemBackend
    from deepagents.backends.protocol import (
        EditResult,
        FileData,
        FileDownloadResponse,
        FileInfo,
        FileUploadResponse,
        GlobResult,
        GrepResult,
        LsResult,
        ReadResult,
        WriteResult,
    )

    _DEEPAGENTS_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only when deepagents absent
    # deepagents not installed: define a thin base so the module still imports.
    # The real method bodies below still work because they construct the result
    # dataclasses lazily; if deepagents is missing the class raises
    # NotImplementedError to flag the unfinished Wave-2 alignment.
    _DEEPAGENTS_AVAILABLE = False
    FilesystemBackend = object  # type: ignore[assignment,misc]
    ReadResult = WriteResult = EditResult = LsResult = None  # type: ignore[assignment]
    GlobResult = GrepResult = None  # type: ignore[assignment]
    FileData = FileInfo = dict  # type: ignore[assignment,misc]
    FileDownloadResponse = FileUploadResponse = None  # type: ignore[assignment]


WORKSPACE_PREFIX = "workspace"
"""Top-level MinIO object-key prefix for all session workspaces."""

# Standard workspace sub-areas (design §9.3.2).
UPLOADS_DIR = "uploads"
OUTPUT_DIR = "output"
SCRATCH_DIR = "scratch"
# FilesystemMiddleware offloads oversized tool payloads here. The file tools
# advertise `/large_tool_results/<call_id>` and the prompt forbids re-running
# the producing call — so a follow-up turn (and the code interpreter) must
# still see the same objects.
LARGE_TOOL_RESULTS_DIR = "large_tool_results"
# F132: returned when a long-term memory result would be offloaded (it stays in context).
_MEMORY_OFFLOAD_REFUSED = "memory tool results are not written to the workspace"
MANIFEST_NAME = "manifest.json"
# Where the platform copies this run's skill bundles at task start (canonical
# name: ``skill_provisioning.WORKSPACE_SKILLS_DIR``, duplicated here as a literal
# so a storage backend does not pull in the domain-service import chain — the
# same trade-off ``domain/utils.SKILLS_ZONE`` already makes).
SKILLS_DIR = "skills"

# Marker prefix on the refusal returned for any model write into ``skills/``.
# Exported so tests (and any future tool-layer guard) can assert on the refusal
# without pinning the whole sentence.
SKILLS_READONLY_ERROR_PREFIX = "[read-only]"

# F013: a skill keeps credentials (e.g. a business-database password) under
# ``skills/<name>/secrets/``. The workspace file tools never return that content:
# whatever read_file / grep return is stored as step output, which the UI and share
# links render. Code in bisheng_code_interpreter still reads it from the local disk
# (the executor never goes through this backend).
SKILL_SECRETS_DIR = "secrets"
SKILL_SECRET_ERROR_PREFIX = "[secret]"

# Extensions deepagents' ``_EXTENSION_TO_FILE_TYPE`` classifies as ``image`` — the
# ONE multimodal shape mainstream OpenAI-compatible endpoints accept. Reading one
# of these hands the model a real base64 image block; every other binary is
# refused outright (see ``_binary_read_result``). MUST stay in sync with the
# upstream table: an extension we call an image but deepagents does not gets a
# generic ``file`` block instead, which is exactly the 400 we are avoiding.
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"})

# Ceiling for inlining an image as base64 in a tool result. Mirrors deepagents'
# ``backends/sandbox.py:MAX_BINARY_BYTES``; base64 inflates by 4/3 and the result
# is NOT subject to the text-path token truncation, so an unbounded read would
# push megabytes of payload straight into the conversation.
_MAX_INLINE_BINARY_BYTES = 500 * 1024

# ``grep`` walks every workspace object. Since the dual-track write (e96ce0017)
# the workspace legitimately holds multi-MB originals, and materializing one just
# to scan it for a pattern means a full MinIO download for content that cannot
# match anyway. Skip by the size ``ls`` already reports.
_MAX_GREP_BYTES = 2 * 1024 * 1024

# cchardet confidence floor for treating non-UTF-8 bytes as text. Same threshold
# the upload pipeline uses (``core/cache/utils.convert_encoding_cchardet``).
_ENCODING_MIN_CONFIDENCE = 0.5

# Marker prefix on every "this is binary" error the backend returns. The tool-layer
# guard (``binary_content_guard``) keys off it to swap in a fuller, code-interpreter
# aware hint; on its own the message still reads correctly to the model.
BINARY_READ_ERROR_PREFIX = "[binary-file]"

# Character-page fallback for files with (almost) no line breaks — see
# ``_slice_workspace_text``. The size is a compromise: small enough that a default
# ``limit=100`` read stays a sane chunk, large enough that paging a 100KB file does
# not take dozens of calls.
_CHAR_PAGE_SIZE = 2000
_CHAR_PAGE_MIN_CHARS = 8000
_CHAR_PAGE_NOTICE = (
    "[This file has no line breaks, so it was paginated by CHARACTER: "
    "{total} pages of {size} characters each. Use offset/limit to page through it — "
    "offset counts pages, not source lines.]\n"
)


# F069 P2 (design decision 8, AC-23): an html deliverable is baked at the
# write boundary — ``[S3]`` runs become ``<sup>[n]</sup>`` and a references
# section is appended. The section carries this attribute so a second write of
# already-baked content is returned byte-identical.
HTML_REFERENCES_ATTR = "data-f069-references"
# baked runs / section, restored before re-baking an already-baked html deliverable
_HTML_BAKED_SUP_RE = re.compile(r'<sup data-f069-h="([^"]*)">.*?</sup>', re.S)
_HTML_REFERENCES_SECTION_RE = re.compile(rf"\n?<section {HTML_REFERENCES_ATTR}>.*?</section>\n?", re.S)
# Text nodes only: comments, whole ``<script>`` / ``<style>`` / ``<pre>`` /
# ``<code>`` elements and every tag (with its attributes) are copied verbatim.
_HTML_SKIP_RE = re.compile(
    r"<!--.*?-->|<(script|style|pre|code)\b[^>]*>.*?</\1\s*>|<[^>]*>",
    re.S | re.I,
)
_CJK_RE = re.compile(r"[一-鿿]")


def _is_skills_path(rel_path: str) -> bool:
    """True when a workspace-relative path lands inside the provisioned skills subtree.

    The separator is part of the test on purpose: a root-level ``skills-notes.md``
    is an ordinary file the agent may write, and a bare ``startswith`` would
    silently refuse it.
    """
    return rel_path == SKILLS_DIR or rel_path.startswith(SKILLS_DIR + "/")


def _is_skill_secret_path(rel_path: str) -> bool:
    """True for ``skills/<name>/secrets/...`` (credentials only code may read)."""
    parts = rel_path.split("/")
    return len(parts) >= 4 and parts[0] == SKILLS_DIR and parts[2] == SKILL_SECRETS_DIR


def _skill_secret_error(file_path: str) -> str:
    """Refusal for a file-tool read of a skill's secrets/ file, routed to the executor."""
    parts = file_path.strip("/").split("/")
    code_path = "/".join(parts[parts.index(SKILLS_DIR) :]) if SKILLS_DIR in parts else file_path.lstrip("/")
    return (
        f"{SKILL_SECRET_ERROR_PREFIX} `{file_path}` 是技能的凭据文件，文件工具不能读取。"
        f'请在 bisheng_code_interpreter 的代码里用 open("{code_path}") 读取并直接用于建立连接，'
        f"不要 print、记录或写出其中的内容。\n"
        f"{SKILL_SECRET_ERROR_PREFIX} `{file_path}` holds skill credentials and cannot be read with file "
        f'tools. Read it inside bisheng_code_interpreter code with open("{code_path}") and use it to connect; '
        f"never print or write out its content."
    )


def _skills_readonly_error(file_path: str) -> str:
    """Refusal text for a model write into ``skills/``.

    Bilingual and routed, same contract as the binary-read hint: the model has to
    learn both that this path is closed and where the write actually belongs,
    otherwise it retries the same call or invents another way in.

    Why this is a hard refusal rather than a prompt line: the bundle is
    platform-provided content the model is meant to OBEY. A run was observed
    overwriting ``skills/bisheng-pptx/SKILL.md`` with a doc it made up (inventing a
    ``bisheng_pptx`` module that does not exist), reading its own fabrication back
    a step later, and following it to a text file named ``.pptx``. The rewritten
    copy is also what lands in the session snapshot, so the investigation
    afterwards reads the invention and blames the skill.
    """
    return (
        f"{SKILLS_READONLY_ERROR_PREFIX} `{file_path}` 属于平台提供的技能包，只读，不能写入或修改。"
        f"技能怎么做以它自带的 SKILL.md 为准（用 read_file 读，需要时传 limit=1000 一次读完）；"
        f"产出请写到 output/ 下，中间结果写 scratch/。\n"
        f"{SKILLS_READONLY_ERROR_PREFIX} `{file_path}` is inside a platform-provided skill bundle and is "
        f"read-only. Its SKILL.md is the source of truth for how the skill works — read it, do not rewrite "
        f"it. Write deliverables under output/ and intermediate files under scratch/."
    )


@dataclass
class FileEntry:
    """C2 ``FileEntry``: a single workspace path descriptor."""

    path: str
    size: int
    md5: str
    is_dir: bool = False
    mtime: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "size": self.size,
            "md5": self.md5,
            "is_dir": self.is_dir,
            "mtime": self.mtime,
        }


# First segments that only ever appear in a container/host path, never as a
# workspace zone. Used ONLY to word the error message — never to pick a file.
_HOST_ROOT_HINTS = frozenset({"root", "home", "tmp", "var", "usr", "opt", "mnt", "media", "Users", "app"})


def strip_executor_host_prefix(path: str, file_dir: str | None) -> tuple[str, bool]:
    """Drop the code interpreter's host-directory prefix; return ``(path, stripped)``.

    The interpreter's cwd IS this session's workspace cache dir, so the model routinely
    reports host paths like ``/root/.cache/bisheng/linsight/<svid8>/output/qa/s08.png``
    and then hands one back to ``read_file``. Without this the leading slash was simply
    dropped, producing the nonsense key ``workspace/<svid>/root/.cache/...`` and a bare
    "File not found" that never hinted at the real problem.

    ONE rule, deliberately: the full ``file_dir`` followed by ``/`` (or an exact
    match). Never a mere ancestor segment, so a workspace that genuinely contains
    ``root/report.md`` keeps it, and a near-miss sibling like ``/tmp/ws/<svid8>x/...``
    is left alone.

    A "strip any sibling task dir under the same parent" rule was considered — it
    would also catch the model quoting a path from an EARLIER turn's log — and
    rejected: it cannot distinguish a real sibling task dir from a directory that
    merely shares the parent, so it would silently reinterpret paths it has no
    business touching. Rewriting a path must be provably unambiguous; opening the
    wrong file is worse than an error message. Guessing belongs in the error text
    (``WorkspaceBackend._not_found_error``), never in file selection.
    """
    if not file_dir or not path.startswith("/"):
        return path, False
    root = os.path.normpath(file_dir)
    if path == root:
        return "", True
    if path.startswith(root + "/"):
        return path[len(root) + 1 :], True
    return path, False


def normalize_workspace_path(path: str, file_dir: str | None = None) -> str:
    """Normalize a workspace path to a relative key; reject ``..`` traversal.

    Accepts both absolute (``/output/a.md``) and relative (``output/a.md``) forms
    and returns a clean relative key (``output/a.md``). Raises ``ValueError`` on
    any ``..`` segment so a model/tool cannot escape the session workspace.

    ``file_dir`` is optional so this stays a plain function other modules can call
    (and test) without a backend; when given, a code-interpreter host path is folded
    back to its workspace key first. Traversal is validated AFTER stripping, so
    ``<file_dir>/../../etc/passwd`` still raises.
    """
    stripped, _ = strip_executor_host_prefix((path or "").strip(), file_dir)
    p = stripped.lstrip("/")
    parts: list[str] = []
    for seg in p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise ValueError(f"path traversal is not allowed: {path!r}")
        parts.append(seg)
    return "/".join(parts)


def _grep_terms(pattern: str) -> tuple[str, ...]:
    """Literal terms a grep ``pattern`` matches; a line matching any one is a hit.

    The framework's grep is literal, but models keep writing ``A|B|C`` to search
    several keywords at once (10-29 on 106: 5 of 7 greps in one session, every one
    "No matches" although each keyword was in the file). Splitting on ``|`` makes
    that one call work instead of costing a failed round plus a retry. Nothing else
    is treated as regex — ``.``, ``(``, ``[`` stay literal.

    The whole pattern is always kept as a term, so every line the literal match
    found is still found. If any segment is blank (``| col |`` table rows,
    ``a || b``), the ``|`` is clearly literal and the pattern is not split.
    """
    parts = [p.strip() for p in pattern.split("|")]
    if len(parts) < 2 or not all(parts):
        return (pattern,)
    return (pattern, *dict.fromkeys(parts))


def _decode_workspace_text(data: bytes, rel_path: str = "") -> str | None:
    """Decode workspace bytes as text, or return ``None`` when they are binary.

    This is the backend half of the deepagents contract: every built-in backend
    (``backends/state.py``, ``store.py``, ``filesystem.py``, ``sandbox.py``)
    recognises binary content ITSELF and either base64-encodes it or fails the
    read. This backend used to ``decode("utf-8", errors="replace")`` everything,
    which silently fed U+FFFD soup to the model for any unmapped binary
    (``.xlsx`` / ``.docx`` / ``.zip``) and corrupted originals on ``edit``.

    Two levels, in cost order:

    1. strict UTF-8 — the overwhelming majority of workspace content;
    2. a cchardet sniff for content that is legitimately TEXT in another encoding.
       This is not hypothetical: the code interpreter writing a GB18030 csv is the
       common case, and without this step the guard downstream would tell the model
       its own freshly written file is "raw binary". Reuses the detector the upload
       pipeline already depends on rather than adding a second sniffer.

    Bytes that survive neither are binary and every caller must refuse them.
    """
    # NUL first, and deliberately BEFORE the utf-8 attempt: NUL is itself a valid
    # UTF-8 code point, so a binary header such as b"%PDF-1.7\n\x00\x01" decodes
    # cleanly and would be served to the model as "text". No real text file contains
    # NUL, while essentially every container format (zip/xlsx/docx, pdf, images)
    # does — the same signal deepagents' sandbox backend classifies on. It also
    # saves a full-buffer sniff on multi-MB originals.
    if b"\x00" in data:
        return None

    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass

    from bisheng.core.cache.utils import detect_encoding_cchardet

    try:
        encoding, confidence = detect_encoding_cchardet(data)
    except Exception:
        # cchardet is a C extension; a sniff failure must degrade to "binary",
        # never take down the read that called us.
        logger.exception("workspace read: encoding sniff failed for {}", rel_path)
        return None

    if not encoding or (confidence or 0) < _ENCODING_MIN_CONFIDENCE:
        return None
    try:
        text = data.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        return None
    logger.info("workspace read: {} decoded as {} (confidence {})", rel_path, encoding, confidence)
    return text


def _slice_workspace_text(text: str, offset: int, limit: int | None) -> str:
    """Apply ``offset``/``limit`` to text, falling back to CHARACTER pages when the
    file has (almost) no line breaks.

    Line slicing silently breaks down on a file that is one enormous line, and the
    single most likely such file is one deepagents itself produced: an offloaded
    tool result. ToolNode serializes a dict result with ``json.dumps``, so every
    newline becomes a literal ``\\n`` and the whole payload is one line. Reading it
    back then had exactly two outcomes, both wrong:

    - ``offset=0`` returned the entire file (deepagents then clipped it to its own
      80000-char ceiling), and
    - ``offset>=1`` returned ``""``, which upstream reports to the model as
      *"File exists but has empty contents"* — worse than an error, because it
      states as fact that there is nothing there.

    So the tail of such a file was unreachable by ANY call, while the offload notice
    was busy telling the model to page through it with offset/limit. Paginating by
    character makes that advice true. Only files that are both nearly line-free and
    genuinely large are affected; ordinary text keeps byte-identical behaviour.
    """
    lines = text.splitlines()
    end = offset + limit if limit is not None else None
    if not (len(lines) <= 2 and len(text) > _CHAR_PAGE_MIN_CHARS):
        return "\n".join(lines[offset:end])

    pages = [text[i : i + _CHAR_PAGE_SIZE] for i in range(0, len(text), _CHAR_PAGE_SIZE)]
    selected = pages[offset:end]
    if not selected:
        return ""  # past the end reads empty, exactly as line slicing would
    if offset == 0 and len(selected) == len(pages):
        # The whole file fits in this one read: hand back the ORIGINAL text. Joining
        # the pages would splice in newlines that are not in the file, and a caller
        # parsing the result (json.loads on a one-line payload) would get corrupt
        # input — while the header would be noise it never asked for.
        return text
    return _CHAR_PAGE_NOTICE.format(total=len(pages), size=_CHAR_PAGE_SIZE) + "\n".join(selected)


def _text_read_result(
    text: str, offset: int, limit: int | None, max_chars: int = 60000, fragment_chars: int | None = None
) -> ReadResult:
    """Build the ``ReadResult`` for a decoded text file, with its read window.

    deepagents' ``read_file`` prints a ``@@ lines A-B of T | next offset N @@``
    header, but only from the window fields the backend fills in. Returning bare
    content left the model with no total and no resume point, so a partial read
    looked like the whole file: on 106 (2026-11-20) a sub-agent read a report to
    line 498 of 600+, missed the financial appendix, and looped for 17 minutes
    on figures that were in the unread tail.

    Line-mode reads mirror upstream ``slice_read_response``: blank files and
    ``limit<=0`` carry no window (so the middleware's empty-file and
    no-lines-requested notices stay accurate), and an offset past the end is an
    error that states the length — previously it came back as ``""``, which the
    middleware reports as "File exists but has empty contents". Character-paged
    reads keep their own notice and no window: their offset counts pages, and a
    line range over them would be false.
    """
    if not text.strip():
        return ReadResult(file_data=FileData(content=text, encoding="utf-8"))

    offset = max(int(offset), 0)
    if limit is not None and int(limit) <= 0:
        return ReadResult(file_data=FileData(content="", encoding="utf-8"), no_lines_requested=True)

    lines = text.splitlines()
    width = fragment_chars or max(1, max_chars - 16)
    if any(len(line) > width for line in lines) or (len(lines) <= 2 and len(text) > width):
        # A read view only: stored bytes stay intact and every long-line
        # fragment is addressable before middleware applies its result budget.
        lines = [
            "[Long source lines are split into virtual lines. offset/limit and the next offset refer to this read view; the stored file is unchanged.]",
            *(line[start : start + width] for line in lines for start in range(0, max(1, len(line)), width)),
        ]
    elif len(lines) <= 2 and len(text) > _CHAR_PAGE_MIN_CHARS:
        return ReadResult(file_data=FileData(content=_slice_workspace_text(text, offset, limit), encoding="utf-8"))

    total = len(lines)
    if offset >= total:
        return ReadResult(error=f"Line offset {offset} exceeds file length ({total} lines)")
    end = total if limit is None else min(offset + int(limit), total)
    size, bounded_end = 0, offset
    for line in lines[offset:end]:
        size += len(line) + 16  # Include the framework's per-line number prefix.
        if size > max_chars and bounded_end > offset:
            break
        bounded_end += 1
    end = bounded_end
    return ReadResult(
        file_data=FileData(content="\n".join(lines[offset:end]), encoding="utf-8"),
        total_lines=total,
        start_line=offset + 1,
        end_line=end,
        next_offset=end if end < total else None,
    )


def _binary_read_result(rel_path: str, data: bytes) -> ReadResult:
    """Build the ``ReadResult`` for content that is not text.

    Images within the inline ceiling become a REAL base64 block — the one
    multimodal shape endpoints accept, so a vision model can actually see a chart
    the code interpreter just rendered. Everything else (spreadsheets, documents,
    pdf, audio/video, oversized images) is refused with an actionable message,
    matching what upstream ``FilesystemBackend`` does for an unmapped binary:
    a clear error beats a payload the provider will reject.
    """
    suffix = os.path.splitext(rel_path)[1].lower()
    if suffix in _IMAGE_SUFFIXES and len(data) <= _MAX_INLINE_BINARY_BYTES:
        return ReadResult(
            file_data=FileData(content=base64.standard_b64encode(data).decode("ascii"), encoding="base64")
        )

    stem = rel_path.rsplit(".", 1)[0] if "." in rel_path else rel_path
    return ReadResult(
        error=(
            f"{BINARY_READ_ERROR_PREFIX} '{rel_path}' is a binary file and cannot be read as text. "
            f"Its parsed text view, when one exists, is '{stem}.md'."
        )
    )


def workspace_prefix_for(svid: str) -> str:
    """The legacy per-session-version workspace prefix ``workspace/{svid}``."""
    return f"{WORKSPACE_PREFIX}/{svid}"


def _normalize_prefix(prefix: str | None) -> str:
    """Strip surrounding slashes so ``workspace/x/`` and ``/workspace/x`` agree."""
    return (prefix or "").strip().strip("/")


async def copy_workspace_prefix(
    minio,
    src_prefix: str,
    dst_prefix: str,
    zones: tuple[str, ...] = (OUTPUT_DIR, UPLOADS_DIR, LARGE_TOOL_RESULTS_DIR),
    only_if_empty: bool = True,
    replace_older: bool = False,
) -> int:
    """Server-side copy of one workspace's ``zones`` (plus ``manifest.json``) from
    ``src_prefix`` to ``dst_prefix`` (F004: prefix-to-prefix seeding).

    Prefixes are object-key prefixes such as ``workspace/{svid}`` or
    ``workspace/{conversation_id}``. ``scratch/`` is never copied (intermediate
    state, not a deliverable). The copy is server-side (no bytes through the app).

    ``only_if_empty`` (default) keeps the historical idempotency rule: when the
    destination already holds any object the copy is skipped entirely. With
    ``only_if_empty=False`` the copy merges instead. What happens to an object
    that already exists at the destination depends on ``replace_older``:

    * ``False`` (default): it is never overwritten. For a source that holds
      OLDER files than the destination (the workspace of an earlier version).
    * ``True``: it is replaced when the source object was modified after it
      (``last_modified`` of the object store, so one clock decides). For a
      source that may hold NEWER files of the same name: the attachments a run
      ingested, merged into a workspace earlier runs already wrote to. An
      object the destination got later (an earlier merge of the same source, a
      write of the agent, a newer upload of another run) is kept. An object
      whose modification time the store does not report is replaced.
      ``manifest.json`` is not listed, so it follows the ``False`` rule.

    Best-effort: a per-object failure is logged and skipped so a partial source
    workspace never blocks the run. Returns the number of objects copied.
    """
    src = _normalize_prefix(src_prefix)
    dst = _normalize_prefix(dst_prefix)
    if not src or not dst or src == dst:
        return 0

    def _copy() -> int:
        bucket = minio.bucket
        src_root = f"{src}/"
        dst_root = f"{dst}/"

        # Destination key -> its modification time (None when the store gives none).
        existing: dict[str, object] = {}
        for obj in minio.minio_client_sync.list_objects(bucket, prefix=dst_root, recursive=True):
            if only_if_empty:
                # Already seeded, or the run has started writing.
                return 0
            existing[obj.object_name] = getattr(obj, "last_modified", None)

        # (key, size, modification time, listed)
        src_keys: list[tuple[str, int, object, bool]] = []
        for zone in zones:
            prefix = f"{src_root}{zone}/"
            for obj in minio.minio_client_sync.list_objects(bucket, prefix=prefix, recursive=True):
                src_keys.append(
                    (obj.object_name, int(getattr(obj, "size", 0) or 0), getattr(obj, "last_modified", None), True)
                )
        # manifest.json is a top-level pointer file (not under a zone).
        src_keys.append((f"{src_root}{MANIFEST_NAME}", 0, None, False))

        copied = 0
        replaced = 0
        copied_bytes = 0
        for src_key, size, src_modified, listed in src_keys:
            dst_key = dst_root + src_key[len(src_root) :]
            if dst_key in existing:
                if not (replace_older and listed):
                    continue
                dst_modified = existing[dst_key]
                if src_modified is not None and dst_modified is not None and src_modified <= dst_modified:
                    # The destination already has this copy, or something newer.
                    continue
                replaced += 1
            try:
                minio.copy_object_sync(
                    source_bucket=bucket, source_object=src_key, dest_bucket=bucket, dest_object=dst_key
                )
                copied += 1
                copied_bytes += size
            except S3Error as e:
                # A missing manifest/object is expected (NoSuchKey) — skip quietly;
                # surface anything else but keep going (best-effort seeding).
                if not _is_missing_key(e):
                    logger.warning("workspace seed: copy failed for {}: {}", src_key, e)
            except Exception as e:
                logger.warning("workspace seed: copy failed for {}: {}", src_key, e)
        if copied:
            # Duplicating uploads/ per turn is a deliberate trade-off (the code
            # interpreter needs the originals across turns); log the volume so the
            # accumulation is visible to ops instead of silently growing.
            logger.info(
                "workspace seed: copied {} object(s) ({} replaced an older one), {} KiB from {} to {}",
                copied,
                replaced,
                copied_bytes // 1024,
                src,
                dst,
            )
        return copied

    return await asyncio.to_thread(_copy)


async def seed_workspace_from_previous(
    minio,
    src_svid: str,
    dst_svid: str,
    zones: tuple[str, ...] = (OUTPUT_DIR, UPLOADS_DIR, LARGE_TOOL_RESULTS_DIR),
) -> int:
    """Cross-turn continuity: server-side copy a prior session-version's
    deliverables (``output/``), sources (``uploads/``), and offloaded tool
    dumps (``large_tool_results/``) into a new version's workspace, so a
    follow-up turn (e.g. "convert the report to HTML") can read and build on
    the previous turn's output.

    Each version's workspace is cumulative (a turn seeds from its immediate
    predecessor, which already inherited *its* predecessor), so copying just the
    one prior turn carries the whole conversation forward. Kept as the
    svid-addressed entry point; the work is done by ``copy_workspace_prefix``.
    No-ops when the destination already has content (idempotent on re-runs).
    Returns the number of objects copied.
    """
    if not src_svid or not dst_svid or src_svid == dst_svid:
        return 0
    return await copy_workspace_prefix(
        minio, src_prefix=workspace_prefix_for(src_svid), dst_prefix=workspace_prefix_for(dst_svid), zones=zones
    )


class WorkspaceBackend(FilesystemBackend):
    """MinIO-truth + write-through-cache backend for one linsight session.

    Args:
        svid: session-version id; compatibility entry point that addresses the
            legacy prefix ``workspace/{svid}``.
        minio: a ``MinioStorage`` instance (see ``get_minio_storage()``).
        workspace_prefix: the object-key prefix this backend reads and writes
            under (F004: ``workspace/{conversation_id}`` for a conversation
            workspace). Wins over ``svid`` when both are given.
        file_dir: local cache directory (per-task; safe to clear).
    """

    read_max_chars = 60000
    tool_result_line_chars = 128

    def set_read_budget(self, result_tokens: int):
        # Reserve room for read_file's range header and continuation notice.
        self.read_max_chars = max(256, result_tokens - 256)

    def __init__(
        self,
        svid: str | None = None,
        minio=None,
        file_dir: str | None = None,
        citation_scope=None,
        *,
        workspace_prefix: str | None = None,
        create_cache_dir: bool = True,
        on_output_file=None,
    ) -> None:
        if not _DEEPAGENTS_AVAILABLE:
            # TODO(Wave2): align with deepagents FilesystemBackend once the
            # dependency is installed in this environment.
            raise NotImplementedError(
                "deepagents is not installed; WorkspaceBackend requires "
                "deepagents.backends.filesystem.FilesystemBackend (Wave2 alignment)."
            )
        # FilesystemBackend roots relative paths at cwd; we always pass absolute
        # cache paths so its base init is a no-op for our purposes.
        prefix = _normalize_prefix(workspace_prefix)
        if not prefix and svid:
            prefix = workspace_prefix_for(str(svid))
        if not prefix:
            raise ValueError("WorkspaceBackend needs svid or workspace_prefix")
        if file_dir is None:
            raise ValueError("WorkspaceBackend needs file_dir")
        self.workspace_prefix = prefix
        # ``svid`` stays a plain identifier for logs and existing callers; for a
        # prefix-addressed backend it is the last prefix segment.
        self.svid = str(svid) if svid else prefix.rsplit("/", 1)[-1]
        self.minio = minio
        self.file_dir = file_dir
        # F069 P1: the run's ``LinsightCitationScope``. While it is active
        # (``enabled`` and a non-empty handle table) every markdown write
        # converts the model's short handles (``[S3]``) into the private-use
        # citation markers the rest of the platform understands. ``None`` keeps
        # the F047 contract: markdown is only unescaped.
        self.citation_scope = citation_scope
        # F076: which skill row owns each copied directory. Empty means an older
        # session or a caller that does not track skills; reads are not checked.
        # The enabled flag is loaded on each read, not copied here, so a disable
        # or delete during the run is visible. ``skill_row_enabled`` is a test seam.
        self.skill_snapshot: list[dict] | None = None
        self.skill_row_enabled = None
        # F005: ``skills/`` is served from the skill store by ``skill_snapshot``,
        # not from the workspace. ``skill_store`` is a test seam; None = SkillStore().
        self.skill_store = None
        # F004 T055: called with the ``data`` of a ``file`` event after a file
        # under ``output/`` was stored (``file_events.FileEventRelay``). It may be
        # called from a worker thread and must return at once. None = no events.
        self.on_output_file = on_output_file
        # F004 决策 10: a ``direct`` run passes False so a run that touches no file
        # creates no local directory. ``_cache_write`` creates parents on demand.
        if create_cache_dir:
            os.makedirs(self.file_dir, exist_ok=True)

    # -- key / cache helpers ------------------------------------------------
    def _ws_rel(self, path: str) -> str:
        """``normalize_workspace_path`` bound to this session's executor cache dir.

        Every tool entry point goes through here so a host path pasted back from the
        code interpreter resolves instead of turning into a bogus key.
        """
        rel = normalize_workspace_path(path, file_dir=self.file_dir)
        if rel != (path or "").strip().lstrip("/"):
            logger.info("workspace path: folded executor host path {} -> {}", path, rel)
        return rel

    # -- file events (F004 T055) ----------------------------------------------
    def notify_output_file(self, rel_path: str, size: int | None, source: str) -> None:
        """Report one stored file. Only ``output/`` is reported; never raises.

        Called after the object store accepted the write, so a reader of the
        event can fetch the file at once.
        """
        callback = self.on_output_file
        if callback is None or not file_events.is_deliverable_path(rel_path):
            return
        try:
            callback(file_events.file_event_data(self.workspace_prefix, rel_path, size, source))
        except Exception:
            # The file is stored. Losing its live notice must not fail the write;
            # the reconcile at the end of the run reports it.
            logger.exception("workspace file event failed prefix={} path={}", self.workspace_prefix, rel_path)

    def output_listing(self) -> dict[str, tuple]:
        """``output/`` as the object store has it: path -> ``(size, etag or last_modified)``.

        Raises when the object store cannot be listed; the caller decides.
        """
        key_prefix = f"{self.workspace_prefix}/"
        listing: dict[str, tuple] = {}
        objects = self.minio.minio_client_sync.list_objects(
            self._bucket(), prefix=key_prefix + file_events.OUTPUT_ZONE, recursive=True
        )
        for obj in objects:
            name = obj.object_name
            if getattr(obj, "is_dir", False) or not name.startswith(key_prefix):
                continue
            mark = getattr(obj, "etag", None) or getattr(obj, "last_modified", None)
            listing[name[len(key_prefix) :]] = (int(getattr(obj, "size", 0) or 0), str(mark) if mark else None)
        return listing

    def _object_key(self, rel_path: str) -> str:
        """Map a workspace-relative path to its MinIO object key."""
        return f"{self.workspace_prefix}/{rel_path}"

    def _cache_path(self, rel_path: str) -> Path:
        return Path(self.file_dir) / rel_path

    def _skill_matches(self, rel_path: str) -> list[str]:
        """Workspace paths ``/skills/<name>/<rel_path>`` that exist, for the not-found hint.

        A SKILL.md lists its supporting files relative to its own folder
        (``references/rules.md``); the model kept reading them from the workspace
        root. Listing goes through MinIO, the authoritative store, so a task
        resumed on another node gets the same answer. Only runs after a miss.
        """
        if not rel_path or rel_path.startswith(f"{SKILLS_DIR}/"):
            return []
        listed = self.ls(f"/{SKILLS_DIR}")
        matches = []
        for entry in listed.entries or []:
            parts = entry["path"].lstrip("/").split("/", 2)
            if len(parts) == 3 and parts[0] == SKILLS_DIR and parts[2] == rel_path:
                matches.append(entry["path"])
        return sorted(matches)

    def _not_found_error(self, file_path: str, skill_matches: list[str] | None = None) -> str:
        """ "File not found" plus, when warranted, WHY the path could not resolve.

        A bare "File 'X' not found" was actively unhelpful for the most common
        failure: handing back a code-interpreter host path. Naming the two
        namespaces is what lets the model fix it in one step instead of retrying
        the same path. ``skill_matches`` names the skill folders that do hold the
        file; it is only a hint — the read never switches to another path.
        """
        if skill_matches:
            candidates = ", ".join(f"'{path}'" for path in skill_matches)
            return (
                f"File '{file_path}' not found. Relative paths inside a skill's SKILL.md are "
                f"rooted at that skill's own folder, not the workspace root — the file exists at "
                f"{candidates}. Retry with that path."
            )
        _, stripped = strip_executor_host_prefix((file_path or "").strip(), self.file_dir)
        if stripped:
            rel = normalize_workspace_path(file_path, file_dir=self.file_dir)
            return (
                f"File '{file_path}' not found. (Interpreted as workspace path '{rel}' — the code "
                f"interpreter's working directory IS the workspace root.) Nothing exists there; "
                f"call ls to see what the workspace holds."
            )
        head = (file_path or "").strip().lstrip("/").split("/", 1)[0]
        if file_path.startswith("/") and head in _HOST_ROOT_HINTS:
            return (
                f"File '{file_path}' not found. NOTE: this looks like a path on the code "
                f"interpreter's HOST filesystem. The file tools take WORKSPACE paths only — the "
                f"interpreter's working directory IS the workspace root, so its 'output/a.png' is "
                f"'/output/a.png' here. Retry with the workspace path, or call ls to list it."
            )
        return f"File '{file_path}' not found"

    def _bucket(self) -> str:
        return self.minio.bucket

    def _cache_read(self, rel_path: str) -> bytes | None:
        cp = self._cache_path(rel_path)
        if cp.exists() and cp.is_file():
            return cp.read_bytes()
        return None

    def _cache_write(self, rel_path: str, data: bytes) -> None:
        cp = self._cache_path(rel_path)
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_bytes(data)

    def _minio_get_sync(self, rel_path: str) -> bytes | None:
        try:
            return self.minio.get_object_sync(bucket_name=self._bucket(), object_name=self._object_key(rel_path))
        except S3Error as e:
            # Missing object -> "not found" (None), not a task-fatal error.
            if _is_missing_key(e):
                return None
            raise

    def _minio_put_sync(self, rel_path: str, data: bytes) -> None:
        self.minio.put_object_sync(
            bucket_name=self._bucket(),
            object_name=self._object_key(rel_path),
            file=data,
        )

    def _load_into_cache(self, rel_path: str) -> bytes | None:
        """Cache-miss path: fetch from MinIO and populate the local cache."""
        data = self._minio_get_sync(rel_path)
        if data is None:
            return None
        self._cache_write(rel_path, data)
        return data

    def _materialize(self, rel_path: str) -> bytes | None:
        """Return file bytes, preferring cache, lazily loading from MinIO.

        A ``skills/`` path that is not in the cache comes from the skill store
        (F005); MinIO is only the fallback for sessions whose bundles were
        written there before that change.
        """
        data = self._cache_read(rel_path)
        if data is not None:
            return data
        if _is_skills_path(rel_path):
            data = self._load_skill_file(rel_path)
            if data is not None:
                return data
        return self._load_into_cache(rel_path)

    # -- skills/ from the skill store (F005) --------------------------------
    def _skill_entry(self, name: str) -> dict | None:
        for entry in self.skill_snapshot or []:
            if isinstance(entry, dict) and entry.get("name") == name and entry.get("content_hash"):
                return entry
        return None

    def _skill_bundle_dir(self, entry: dict) -> Path | None:
        """Local directory of the bundle version a snapshot entry names, or None."""
        from bisheng.core.context.tenant import DEFAULT_TENANT_ID, get_current_tenant_id
        from bisheng.linsight.domain.services.skill_store import SkillStore

        store = self.skill_store or SkillStore()
        tenant_id = int(entry.get("tenant_id") or get_current_tenant_id() or DEFAULT_TENANT_ID)
        try:
            return store.materialize(
                tenant_id,
                entry["name"],
                entry["content_hash"],
                owner_user_id=int(entry.get("owner_user_id") or 0),
            )
        except FileNotFoundError:
            logger.warning("workspace skills: bundle {} @ {} is missing", entry["name"], entry["content_hash"])
            return None

    def _load_skill_file(self, rel_path: str) -> bytes | None:
        """Read ``skills/<name>/<file>`` from the snapshot's bundle and fill the local copy."""
        parts = rel_path.split("/", 2)
        if len(parts) < 3 or not parts[2]:
            return None
        entry = self._skill_entry(parts[1])
        base = self._skill_bundle_dir(entry) if entry else None
        if base is None:
            return None
        target = (base / parts[2]).resolve()
        if not target.is_relative_to(base.resolve()) or not target.is_file():
            return None
        data = target.read_bytes()
        self._cache_write(rel_path, data)
        return data

    def _skill_listing(self, rel_prefix: str) -> list:
        """``ls`` entries for the snapshot's bundles under ``rel_prefix`` (workspace-relative)."""
        prefix = rel_prefix.strip("/")
        if prefix and not _is_skills_path(prefix):
            return []
        entries = []
        for entry in self.skill_snapshot or []:
            if not (isinstance(entry, dict) and entry.get("name") and entry.get("content_hash")):
                continue
            base = self._skill_bundle_dir(entry)
            if base is None:
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                rel = f"{SKILLS_DIR}/{entry['name']}/{path.relative_to(base).as_posix()}"
                if prefix and not (rel == prefix or rel.startswith(prefix + "/")):
                    continue
                entries.append(FileInfo(path="/" + rel, is_dir=False, size=path.stat().st_size))
        return entries

    @staticmethod
    def _to_bytes(content) -> bytes:
        if isinstance(content, bytes):
            return content
        # Binary views (e.g. BytesIO.getbuffer() returns a memoryview) must be
        # copied to bytes, NOT stringified. The export_docx tool feeds MarkDocx's
        # ``getbuffer()`` memoryview here; without this branch it fell through to
        # ``str(content)`` and wrote the literal text ``<memory at 0x...>`` to
        # MinIO, producing an unopenable .docx. This is the choke point for every
        # binary deliverable written through write/awrite.
        if isinstance(content, (bytearray, memoryview)):
            return bytes(content)
        return str(content).encode("utf-8")

    @staticmethod
    def _is_markdown_path(rel: str) -> bool:
        return rel.lower().endswith((".md", ".markdown"))

    def _citation_handles_active(self) -> bool:
        """True when the F069 short-handle contract applies to this run."""
        scope = self.citation_scope
        if scope is None or not getattr(scope, "enabled", False):
            return False
        return bool(getattr(scope, "handles", None))

    def _convert_citation_handles(self, text: str, note: bool = True) -> str:
        """``[S3]`` -> private-use marker via the scope's handle table.

        Never raises: the write boundary sits inside a tool call and a tool
        exception kills the whole task (F047 design §2), so any failure returns
        ``text`` unchanged. ``note=False`` skips the audit bookkeeping — used
        when converting an ``edit`` argument only to locate it on disk, so the
        same unknown handle is not counted twice.
        """
        if not text or not self._citation_handles_active():
            return text
        try:
            from bisheng.citation.domain.services.citation_handle_service import (
                attach_web_url_markers,
                convert_handles_to_markers,
            )

            result = convert_handles_to_markers(text, self.citation_scope.handles)
            if note:
                note_conversion = getattr(self.citation_scope, "note_conversion", None)
                if note_conversion is not None:
                    note_conversion(result.converted, result.unknown)
            return attach_web_url_markers(result.text, getattr(self.citation_scope, "entries", None))
        except Exception:
            logger.opt(exception=True).warning(
                "[linsight-citation] svid={} handle conversion failed, writing text unconverted", self.svid
            )
            return text

    @staticmethod
    def _is_html_path(rel: str) -> bool:
        return rel.lower().endswith((".html", ".htm"))

    def _bake_html_citation_bytes(self, data: bytes) -> bytes:
        """F069 P2 write boundary for html deliverables (design decision 8, AC-23).

        Never raises and never touches the bytes when the scope is inactive,
        the content is not UTF-8, or the baking fails — an html write is a tool
        call and an exception here would kill the whole task.
        """
        if not self._citation_handles_active():
            return data
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return data
        try:
            baked = self._bake_html_citation_handles(text)
        except Exception:
            logger.opt(exception=True).warning(
                "[linsight-citation] svid={} html citation baking failed, writing text unbaked", self.svid
            )
            return data
        if baked == text:
            return data
        return baked.encode("utf-8")

    def _bake_html_citation_handles(self, text: str) -> str:
        """``[S3]`` runs -> ``<sup>[n]</sup>`` plus a references section before ``</body>``.

        Numbers are per file, assigned by first appearance and unique per
        distinct handle; a run is rewritten only when every handle in it is
        known (a run with an unknown handle stays literal and the unknown
        handle is reported). Text inside comments, ``<script>`` / ``<style>`` /
        ``<pre>`` / ``<code>`` elements and inside tags is never rewritten.
        Already-baked content (carries ``HTML_REFERENCES_ATTR``) is first
        restored — baked ``<sup data-f069-h="S3,S7">`` runs become ``[S3][S7]``
        again and the old section is dropped — then baked afresh, so an
        ``edit`` that adds a handle later still gets numbered and re-baking is
        idempotent. Nothing is appended when no handle was numbered.
        """
        if not text or "[" not in text:
            return text
        from bisheng.citation.domain.services.citation_handle_service import _RUN_RE, run_handles

        if HTML_REFERENCES_ATTR in text:
            text = _HTML_BAKED_SUP_RE.sub(lambda m: "".join(f"[{h}]" for h in m.group(1).split(",") if h), text)
            text = _HTML_REFERENCES_SECTION_RE.sub("", text)

        scope = self.citation_scope
        handles: dict = scope.handles
        numbers: dict[str, int] = {}  # handle -> per-file number, by first appearance
        unknown: list[str] = []
        numbered_runs = 0

        def _replace(match: re.Match[str]) -> str:
            nonlocal numbered_runs
            seen = run_handles(match.group(0))
            known = [h for h in seen if h in handles]
            missing = [h for h in seen if h not in handles]
            for h in missing:
                if h not in unknown:
                    unknown.append(h)
            if not known:
                return match.group(0)
            for h in known:
                if h not in numbers:
                    numbers[h] = len(numbers) + 1
            numbered_runs += 1
            # the handles ride along in a data attribute so a later re-bake can restore them
            sup = f'<sup data-f069-h="{",".join(known)}">' + "".join(f"[{numbers[h]}]" for h in known) + "</sup>"
            # an unknown handle stays literal after the baked run (same as markdown)
            return sup + "".join(f"[{h}]" for h in missing)

        out: list[str] = []
        last = 0
        for skip in _HTML_SKIP_RE.finditer(text):
            if skip.start() > last:
                out.append(_RUN_RE.sub(_replace, text[last : skip.start()]))
            out.append(skip.group(0))
            last = skip.end()
        if last < len(text):
            out.append(_RUN_RE.sub(_replace, text[last:]))

        note_conversion = getattr(scope, "note_conversion", None)
        if note_conversion is not None:
            note_conversion(numbered_runs, unknown)
        if not numbers:
            return text

        by_handle = {e.get("handle"): e for e in (getattr(scope, "entries", None) or []) if isinstance(e, dict)}
        items: list[str] = []
        for handle, _number in sorted(numbers.items(), key=lambda kv: kv[1]):
            entry = by_handle.get(handle) or {}
            items.append(f"<li>{html.escape(self._html_reference_line(handle, entry))}</li>")
        heading = "参考资料" if _CJK_RE.search(text) else "References"
        section = (
            f"\n<section {HTML_REFERENCES_ATTR}><h2>{heading}</h2><ol>\n" + "\n".join(items) + "\n</ol></section>\n"
        )
        baked = "".join(out)
        idx = baked.lower().rfind("</body>")
        if idx < 0:
            return baked + section
        return baked[:idx] + section + baked[idx:]

    def _html_reference_line(self, handle: str, entry: dict) -> str:
        """One appendix line: rag/temp -> ``《title》 · loc``; web -> ``title`` (key as fallback)."""
        key = str(entry.get("key") or self.citation_scope.handles.get(handle) or handle)
        type_value = entry.get("type")
        type_name = str(getattr(type_value, "value", type_value) or "").lower()
        title = str(entry.get("title") or "").strip() or key
        loc = str(entry.get("loc") or "").strip()
        if type_name == "web":
            return title
        return f"《{title}》 · {loc}" if loc else f"《{title}》"

    def _canonicalize_citation_bytes(self, rel: str, data: bytes) -> bytes:
        """Bring the citation spelling of a markdown write onto the canonical form.

        1. Rewrite escaped ``\\ue200`` sequences to real PUA chars — write_file
           JSON often stores the six-character escape while the preview and
           ``extract_citation_ids_from_text`` only recognize U+E200/E201/E202.
        2. (F069, scope active) convert the model's short handles ``[S3]`` into
           markers; unknown handles stay literal and are reported to the scope.

        html deliverables (``.html`` / ``.htm``) take the F069 P2 path instead
        (``_bake_html_citation_bytes``): handles become superscripts plus an
        appended references section. Other files (``.txt`` / ``.py`` …) are
        returned as-is.
        """
        if self._is_html_path(rel):
            return self._bake_html_citation_bytes(data)
        if not self._is_markdown_path(rel):
            return data
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return data
        from bisheng.citation.domain.services.citation_prompt_helper import unescape_citation_markers

        fixed = unescape_citation_markers(text)
        fixed = self._convert_citation_handles(fixed)
        if fixed == text:
            return data
        return fixed.encode("utf-8")

    # Pre-F069 name; kept so an out-of-tree caller of the old spelling still works.
    _normalize_markdown_citation_bytes = _canonicalize_citation_bytes

    # -- write --------------------------------------------------------------
    def _refuses_memory_offload(self, rel: str, content) -> bool:
        """F132 (R3): a long-term memory tool result is never offloaded to large_tool_results/.

        The three offload paths (two inside deepagents) all write here and keep
        the message in context when the write fails. The check is on content
        only (fixed prefix of the memory tool output), so it is stateless.
        """
        if not rel.startswith(LARGE_TOOL_RESULTS_DIR + "/"):
            return False
        from bisheng.memory.domain.services.redaction import is_memory_tool_output

        text = content.decode("utf-8", "ignore") if isinstance(content, (bytes, bytearray)) else content
        if isinstance(text, list):
            text = "".join(str(part) for part in text)
        if not is_memory_tool_output(text):
            return False
        logger.info("[linsight-memory] svid={} refused offloading a memory tool result to {}", self.svid, rel)
        return True

    def write(self, file_path: str, content) -> WriteResult:
        rel = self._ws_rel(file_path)
        if _is_skills_path(rel):
            logger.warning("[linsight-skills-readonly] svid={} refused write to {}", self.svid, rel)
            return WriteResult(error=_skills_readonly_error(file_path))
        if self._refuses_memory_offload(rel, content):
            return WriteResult(error=_MEMORY_OFFLOAD_REFUSED)
        data = self._canonicalize_citation_bytes(rel, self._to_bytes(content))
        # cache first (fast local), then write-through to MinIO (truth).
        self._cache_write(rel, data)
        self._minio_put_sync(rel, data)
        self.notify_output_file(rel, len(data), file_events.SOURCE_WRITE)
        return WriteResult(path="/" + rel)

    # -- read ---------------------------------------------------------------
    def _skill_enabled_sync(self, skill_id: int) -> bool | None:
        if self.skill_row_enabled is not None:
            return self.skill_row_enabled(skill_id)
        from bisheng.linsight.domain.services.skill_runtime_guard import load_skill_enabled_sync

        return load_skill_enabled_sync(skill_id)

    async def _skill_enabled(self, skill_id: int) -> bool | None:
        if self.skill_row_enabled is not None:
            enabled = self.skill_row_enabled(skill_id)
            if hasattr(enabled, "__await__"):
                return await enabled
            return enabled
        from bisheng.linsight.domain.services.skill_runtime_guard import load_skill_enabled

        return await load_skill_enabled(skill_id)

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        rel = self._ws_rel(file_path)
        if _is_skill_secret_path(rel):
            return ReadResult(error=_skill_secret_error(file_path))
        from bisheng.linsight.domain.services.skill_runtime_guard import refuse_workspace_read

        refusal = refuse_workspace_read(rel, self.skill_snapshot, self._skill_enabled_sync)
        if refusal:
            return ReadResult(error=refusal)
        data = self._materialize(rel)
        if data is None:
            return ReadResult(error=self._not_found_error(file_path, self._skill_matches(rel)))
        text = _decode_workspace_text(data, rel)
        if text is None:
            # Binary: offset/limit are meaningless here (slicing bytes by "lines"
            # would corrupt the payload), so the whole object is decided on at once.
            return _binary_read_result(rel, data)
        return _text_read_result(
            text,
            offset,
            limit,
            self.read_max_chars,
            self.tool_result_line_chars
            if rel.split("/")[0] in {"large_tool_results", "large_tool_result", "tool_result"}
            else None,
        )

    # -- ls (authoritative from MinIO) --------------------------------------
    def ls(self, path: str = "") -> LsResult:
        rel_prefix = self._ws_rel(path) if path else ""
        object_prefix = f"{self.workspace_prefix}/"
        if rel_prefix:
            # Terminate the prefix at a directory boundary. Without the slash,
            # ``ls("/uploads/年报")`` also matches a sibling ``年报备份/`` — harmless
            # when uploads were flat, wrong as soon as a folder upload puts real
            # sibling directories in there.
            object_prefix += rel_prefix.rstrip("/") + "/"
        entries: list[FileInfo] = []
        key_prefix = f"{self.workspace_prefix}/"
        try:
            objects = self.minio.minio_client_sync.list_objects(self._bucket(), prefix=object_prefix, recursive=True)
            for obj in objects:
                # Return workspace-relative paths (strip the ``workspace/{svid}/``
                # object-key prefix). Otherwise the agent reads back the listed
                # path and _object_key prepends the prefix a second time, yielding
                # ``workspace/{svid}/workspace/{svid}/...`` (NoSuchKey).
                name = obj.object_name
                rel_key = name[len(key_prefix) :] if name.startswith(key_prefix) else name
                entries.append(
                    FileInfo(
                        path="/" + rel_key,
                        is_dir=bool(getattr(obj, "is_dir", False)),
                        size=int(getattr(obj, "size", 0) or 0),
                    )
                )
        except Exception as e:
            logger.exception("workspace ls failed for prefix={} path={}", self.workspace_prefix, path)
            if type(e).__module__.startswith(("urllib3", "aiohttp", "httpx", "requests")):
                FailureContextAdapter.capture(e, category="object_storage", service="minio", operation="read_file")
            payload = {"error": "Workspace listing failed."}
            if info := FailureContextAdapter.from_error(e):
                payload["failure_info"] = info
            return LsResult(error=json.dumps(payload))
        known = {entry["path"] for entry in entries}
        entries.extend(entry for entry in self._skill_listing(rel_prefix) if entry["path"] not in known)
        return LsResult(entries=entries)

    def _file_entry(self, rel_path: str) -> LsResult:
        """The one object stored exactly at ``rel_path``, in ``ls`` entry shape (empty if none)."""
        if _is_skills_path(rel_path.rstrip("/")):
            exact = [entry for entry in self._skill_listing(rel_path) if entry["path"] == "/" + rel_path.rstrip("/")]
            if exact:
                return LsResult(entries=exact)
        key = self._object_key(rel_path.rstrip("/"))
        key_prefix = f"{self.workspace_prefix}/"
        try:
            for obj in self.minio.minio_client_sync.list_objects(self._bucket(), prefix=key, recursive=False):
                if obj.object_name != key:
                    continue
                size = int(getattr(obj, "size", 0) or 0)
                return LsResult(entries=[FileInfo(path="/" + key[len(key_prefix) :], is_dir=False, size=size)])
        except Exception as e:
            logger.exception("workspace stat failed for svid={} path={}", self.svid, rel_path)
            payload = {"error": "Workspace listing failed."}
            if info := FailureContextAdapter.from_error(e):
                payload["failure_info"] = info
            return LsResult(error=json.dumps(payload))
        return LsResult(entries=[])

    # -- edit (cache mutation + write-through) ------------------------------
    def edit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        rel = self._ws_rel(file_path)
        # ``aedit`` delegates here, so this single guard covers both surfaces.
        if _is_skills_path(rel):
            logger.warning("[linsight-skills-readonly] svid={} refused edit of {}", self.svid, rel)
            return EditResult(error=_skills_readonly_error(file_path))
        data = self._materialize(rel)
        if data is None:
            return EditResult(error=self._not_found_error(file_path))
        text = _decode_workspace_text(data, rel)
        if text is None:
            # Refuse BEFORE any write. A replace-decode here would turn every
            # undecodable byte into U+FFFD and the write-through would push that
            # back to MinIO — one successful edit permanently destroys the user's
            # original, which the workspace now carries next to its .md view.
            return EditResult(
                error=(
                    f"{BINARY_READ_ERROR_PREFIX} '{file_path}' is a binary file and cannot be edited as text "
                    f"(doing so would corrupt it). Regenerate it with the code interpreter instead."
                )
            )
        if self._is_markdown_path(rel) and self._citation_handles_active():
            # The disk already holds markers while the model still remembers the
            # ``[S3]`` it wrote (design §5 #5): convert the arguments first so
            # ``old_string`` locates the marker text. If the converted form is
            # not on disk (the model quoted an already-literal passage) fall
            # back to the verbatim argument.
            converted_old = self._convert_citation_handles(old_string, note=False)
            if converted_old != old_string and converted_old in text:
                old_string = converted_old
            new_string = self._convert_citation_handles(new_string, note=False)
        if old_string not in text:
            return EditResult(error=f"old_string not found in '{file_path}'")
        if replace_all:
            occurrences = text.count(old_string)
            new_text = text.replace(old_string, new_string)
        else:
            if text.count(old_string) > 1:
                return EditResult(
                    error=(f"old_string is not unique in '{file_path}'; pass replace_all=True or provide more context")
                )
            occurrences = 1
            new_text = text.replace(old_string, new_string, 1)
        new_data = self._canonicalize_citation_bytes(rel, new_text.encode("utf-8"))
        self._cache_write(rel, new_data)
        self._minio_put_sync(rel, new_data)
        self.notify_output_file(rel, len(new_data), file_events.SOURCE_EDIT)
        return EditResult(path="/" + rel, occurrences=occurrences)

    # -- glob ---------------------------------------------------------------
    @staticmethod
    def _glob_patterns(pattern: str) -> tuple[str, ...]:
        """The spellings of ``pattern`` that should all mean the same thing.

        Two mismatches to absorb, both of which used to silently return zero
        matches for patterns we ourselves tell the model to write:

        - **Leading slash.** ``ls`` reports ``/uploads/a/b.csv`` and every tool
          argument in the prompt is written absolute, but matching happens against
          the workspace-RELATIVE key (``uploads/a/b.csv``). ``fnmatch`` is literal
          about that first character, so ``/uploads/**/*.xlsx`` — the exact
          spelling in the folder-upload guidance — matched nothing.
        - **``**`` spanning zero directories.** ``fnmatch`` has no ``**``; it
          treats it as a plain ``*`` that happens to cross ``/``. So
          ``uploads/**/*.csv`` demands at least one intermediate directory and
          skips ``uploads/top.csv`` — surprising for a pattern whose whole point
          is "anywhere under uploads". Collapsing ``**/`` gives that case its
          own candidate.
        """
        pat = (pattern or "").strip().lstrip("/")
        candidates = [pat]
        if "**/" in pat:
            candidates.append(pat.replace("**/", ""))
        return tuple(dict.fromkeys(c for c in candidates if c))

    @classmethod
    def _glob_matches(cls, rel_in_ws: str, pattern: str) -> bool:
        import fnmatch

        return any(
            fnmatch.fnmatch(rel_in_ws, pat) or fnmatch.fnmatch(os.path.basename(rel_in_ws), pat)
            for pat in cls._glob_patterns(pattern)
        )

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        base = self._ws_rel(path) if path else ""
        ls_res = self.ls(base)
        if ls_res.error is not None:
            return GlobResult(error=ls_res.error)
        prefix = f"/{self.workspace_prefix}/"
        matches: list[FileInfo] = []
        for entry in ls_res.entries or []:
            rel = entry["path"]
            rel_in_ws = rel[len(prefix) :] if rel.startswith(prefix) else rel.lstrip("/")
            if self._glob_matches(rel_in_ws, pattern):
                matches.append(entry)
        return GlobResult(matches=matches)

    # -- grep ---------------------------------------------------------------
    def grep(self, pattern: str, path: str | None = None, glob: str | None = None) -> GrepResult:
        from deepagents.backends.protocol import GrepMatch

        base = self._ws_rel(path) if path else ""
        ls_res = self.ls(base)
        if ls_res.error is not None:
            return GrepResult(error=ls_res.error)
        entries = ls_res.entries or []
        if base and not entries:
            # ``ls`` ends the prefix at a directory boundary (``base/``), so a path
            # naming one file lists nothing. Search that file instead of answering
            # "No matches" for every pattern (106, 2026-11-16: 29 empty greps).
            file_res = self._file_entry(base)
            if file_res.error is not None:
                return GrepResult(error=file_res.error)
            entries = file_res.entries or []
        prefix = f"/{self.workspace_prefix}/"
        matches: list = []

        terms = _grep_terms(pattern)
        skipped_large = 0
        skipped_binary = 0
        for entry in entries:
            full = entry["path"]
            rel_in_ws = full[len(prefix) :] if full.startswith(prefix) else full.lstrip("/")
            # Same spelling tolerance as ``glob`` — an absolute filter must not
            # silently narrow the scan to nothing.
            if glob and not self._glob_matches(rel_in_ws, glob):
                continue
            # Matched lines are returned verbatim, so a secrets/ file is never scanned.
            if _is_skill_secret_path(rel_in_ws):
                continue
            # ``ls`` already reports the object size; use it to avoid downloading a
            # multi-MB original (uploads/ carries them since the dual-track write)
            # only to discover it holds no matchable text.
            if int(entry.get("size") or 0) > _MAX_GREP_BYTES:
                skipped_large += 1
                continue
            data = self._materialize(rel_in_ws)
            if data is None:
                continue
            text = _decode_workspace_text(data, rel_in_ws)
            if text is None:
                skipped_binary += 1
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if any(term in line for term in terms):
                    matches.append(GrepMatch(path=full, line=lineno, text=line))
        if skipped_large or skipped_binary:
            # Never let a bounded scan look like a complete one.
            logger.info(
                "workspace grep: skipped {} oversized and {} binary file(s) for pattern {!r}",
                skipped_large,
                skipped_binary,
                pattern,
            )
        return GrepResult(matches=matches)

    # -- upload / download (worker <-> workspace bulk ops) ------------------
    def upload_files(self, files: list[tuple[str, bytes]]) -> list:
        responses: list = []
        for raw_path, content in files:
            try:
                rel = self._ws_rel(raw_path)
                data = self._to_bytes(content)
                self._cache_write(rel, data)
                self._minio_put_sync(rel, data)
                responses.append(FileUploadResponse(path="/" + rel))
            except ValueError:
                responses.append(FileUploadResponse(path=raw_path, error="invalid_path"))
            except Exception:
                logger.exception("workspace upload failed for %s", raw_path)
                responses.append(FileUploadResponse(path=raw_path, error="permission_denied"))
        return responses

    def download_files(self, paths: list[str]) -> list:
        responses: list = []
        for raw_path in paths:
            try:
                rel = self._ws_rel(raw_path)
            except ValueError:
                responses.append(FileDownloadResponse(path=raw_path, error="invalid_path"))
                continue
            data = self._materialize(rel)
            if data is None:
                responses.append(FileDownloadResponse(path=raw_path, error="file_not_found"))
            else:
                responses.append(FileDownloadResponse(path="/" + rel, content=data))
        return responses

    # -- async surface (write-through truth uses real async MinIO) ----------
    async def awrite(self, file_path: str, content) -> WriteResult:
        rel = self._ws_rel(file_path)
        if _is_skills_path(rel):
            logger.warning("[linsight-skills-readonly] svid={} refused write to {}", self.svid, rel)
            return WriteResult(error=_skills_readonly_error(file_path))
        if self._refuses_memory_offload(rel, content):
            return WriteResult(error=_MEMORY_OFFLOAD_REFUSED)
        data = self._canonicalize_citation_bytes(rel, self._to_bytes(content))
        await asyncio.to_thread(self._cache_write, rel, data)
        await self.minio.put_object(
            bucket_name=self._bucket(),
            object_name=self._object_key(rel),
            file=data,
        )
        self.notify_output_file(rel, len(data), file_events.SOURCE_WRITE)
        return WriteResult(path="/" + rel)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        rel = self._ws_rel(file_path)
        if _is_skill_secret_path(rel):
            return ReadResult(error=_skill_secret_error(file_path))
        from bisheng.linsight.domain.services.skill_runtime_guard import arefuse_workspace_read

        refusal = await arefuse_workspace_read(rel, self.skill_snapshot, self._skill_enabled)
        if refusal:
            return ReadResult(error=refusal)
        data = await asyncio.to_thread(self._cache_read, rel)
        if data is None:
            try:
                data = await self.minio.get_object(bucket_name=self._bucket(), object_name=self._object_key(rel))
            except S3Error as e:
                # The agent asked for a file the workspace doesn't have (e.g. a URL
                # mistaken for a path, or a prior-turn deliverable under a different
                # session prefix). MinIO raises a *frozen-dataclass* S3Error on a
                # missing key; left unhandled it escapes the read tool, fails the
                # whole task, and on the resume path gets masked by langgraph's
                # traceback-trim as "cannot assign to field '__traceback__'". Treat
                # NoSuchKey as "not found" so deepagents returns a recoverable tool
                # error and the agent can re-plan instead of crashing.
                if not _is_missing_key(e):
                    raise
                data = None
            if data is not None:
                await asyncio.to_thread(self._cache_write, rel, data)
        if data is None:
            matches = await asyncio.to_thread(self._skill_matches, rel)
            return ReadResult(error=self._not_found_error(file_path, matches))
        text = _decode_workspace_text(data, rel)
        if text is None:
            # Same contract as the sync path: binary is decided whole, never sliced.
            return _binary_read_result(rel, data)
        # Same slicing contract as the sync path — they must not diverge.
        return _text_read_result(
            text,
            offset,
            limit,
            self.read_max_chars,
            self.tool_result_line_chars
            if rel.split("/")[0] in {"large_tool_results", "large_tool_result", "tool_result"}
            else None,
        )

    async def als(self, path: str = "") -> LsResult:
        return await asyncio.to_thread(self.ls, path)

    async def aedit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        return await asyncio.to_thread(self.edit, file_path, old_string, new_string, replace_all)

    async def aglob(self, pattern: str, path: str | None = None) -> GlobResult:
        return await asyncio.to_thread(self.glob, pattern, path)

    async def agrep(self, pattern: str, path: str | None = None, glob: str | None = None) -> GrepResult:
        return await asyncio.to_thread(self.grep, pattern, path, glob)

    async def aupload_files(self, files: list[tuple[str, bytes]]) -> list:
        return await asyncio.to_thread(self.upload_files, files)

    async def adownload_files(self, paths: list[str]) -> list:
        return await asyncio.to_thread(self.download_files, paths)

    # -- convenience helpers (not part of the C2 contract) ------------------
    def ensure_local(self, file_path: str) -> str | None:
        """Pull an object into the local cache; return its cache path (None if absent).

        The code interpreter reads the LOCAL ``file_dir`` (``os.walk`` for the E2B
        copy-in set, ``local_sync_path`` for the local executor) — it never talks to
        MinIO. So anything that arrived in the workspace by other means, notably a
        cross-turn seed, has to be materialized before the tool list is built or it
        is invisible to Python code even though ``ls`` shows it.
        """
        rel = self._ws_rel(file_path)
        data = self._materialize(rel)
        if data is None:
            return None
        return str(self._cache_path(rel))

    @staticmethod
    def md5_bytes(data: bytes) -> str:
        return hashlib.md5(data).hexdigest()
