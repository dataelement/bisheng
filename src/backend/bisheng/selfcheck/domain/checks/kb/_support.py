"""Shared plumbing for the KB checks: services built outside HTTP, upload, polling, sweeping.

The checks call these helpers instead of the services directly, so the unit tests replace
one helper rather than a dozen collaborators.
"""

import asyncio
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from loguru import logger
from starlette.requests import Request

from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, Retained

ASSETS = Path(__file__).resolve().parents[3] / "assets"
POLL_INTERVAL = 5.0
# Sample i carries the passphrase selfcheck<fmt>7q4m (see bisheng/selfcheck/assets).
TOKEN_RE = re.compile(r"selfcheck[a-z]+7q4m")

STATUS_SUCCESS = 2
STATUS_FAILED = 3
TERMINAL = (2, 3, 6, 7)
STATUS_TEXT = {1: "解析中", 2: "解析成功", 3: "解析失败", 4: "重建中", 5: "排队中", 6: "解析超时", 7: "内容违规"}

# Per-run data shared by checks of one run (space id, file ids, chat citations).
# shortcut: process memory; a run executes in one Celery task and runs never overlap (Redis lock).
_RUNS: dict[int, dict] = {}


def token(fmt: str) -> str:
    return f"selfcheck{fmt}7q4m"


def asset(name: str) -> bytes:
    return (ASSETS / name).read_bytes()


def state(ctx) -> dict:
    if ctx.run_id not in _RUNS:
        _RUNS.clear()
        _RUNS[ctx.run_id] = {"files": {}}
    return _RUNS[ctx.run_id]


def fake_request() -> Request:
    """Audit hooks read the client address; the self-check has no HTTP request."""
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/selfcheck",
            "raw_path": b"/api/v1/selfcheck",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 0),
            "server": ("selfcheck", 0),
        }
    )


def field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def file_reason(name: str, row) -> str:
    status = field(row, "status")
    text = STATUS_TEXT.get(status, f"状态 {status}")
    remark = (field(row, "remark") or "").strip()
    return f"{name}: {text}" + (f", 原因: {remark[:300]}" if remark else "")


# ---- services ------------------------------------------------------------------


@asynccontextmanager
async def space_service(bot):
    """KnowledgeSpaceService wired like the HTTP dependency (knowledge/api/dependencies.py)."""
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.application.knowledge_batch import get_batch_application
    from bisheng.knowledge.application.knowledge_deletion import get_deletion_application
    from bisheng.knowledge.application.legacy_retry import get_legacy_retry_application
    from bisheng.knowledge.application.move_application import get_move_application
    from bisheng.knowledge.application.space_upload import SpaceUploadApplication
    from bisheng.knowledge.domain.repositories.implementations.knowledge_document_repository_impl import (
        KnowledgeDocumentRepositoryImpl,
    )
    from bisheng.knowledge.domain.repositories.implementations.knowledge_document_version_repository_impl import (
        KnowledgeDocumentVersionRepositoryImpl,
    )
    from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
        KnowledgeFileRepositoryImpl,
    )
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    async with get_async_db_session() as session:
        svc = KnowledgeSpaceService(
            request=fake_request(), login_user=bot, knowledge_file_repo=KnowledgeFileRepositoryImpl(session)
        )
        svc.version_repo = KnowledgeDocumentVersionRepositoryImpl(session)
        svc.doc_repo = KnowledgeDocumentRepositoryImpl(session)
        svc.upload_application_factory = lambda: SpaceUploadApplication(
            login_user=bot,
            session_factory=get_async_db_session,
            admit_upload=svc._require_action,
            make_permission_record=svc._new_file_permission_record,
            actor_provider=svc._permission_actor,
        )
        svc.move_application_factory = get_move_application
        svc.deletion_application_factory = get_deletion_application
        svc.batch_application_factory = get_batch_application
        svc.legacy_retry_factory = get_legacy_retry_application
        yield svc


@asynccontextmanager
async def chat_service(bot):
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.domain.repositories.implementations.knowledge_chat_session_repository_impl import (
        KnowledgeChatSessionRepositoryImpl,
    )
    from bisheng.knowledge.domain.repositories.implementations.knowledge_document_version_repository_impl import (
        KnowledgeDocumentVersionRepositoryImpl,
    )
    from bisheng.knowledge.domain.services.knowledge_space_chat_service import KnowledgeSpaceChatService

    async with get_async_db_session() as session:
        svc = KnowledgeSpaceChatService(request=fake_request(), login_user=bot)
        svc.chat_session_repo = KnowledgeChatSessionRepositoryImpl()
        svc.version_repo = KnowledgeDocumentVersionRepositoryImpl(session)
        yield svc


# ---- space files ---------------------------------------------------------------


async def upload(bot, space_id: int, file_name: str, data: bytes) -> int:
    """Store ``data`` in the tmp bucket and add it to the space; parsing goes to the knowledge queue."""
    from bisheng.core.storage.minio.minio_manager import get_minio_storage
    from bisheng.knowledge.domain.services.preview_source_service import PreviewSource

    minio = await get_minio_storage()
    object_name = f"uploads/{bot.tenant_id}/{bot.user_id}/{uuid4().hex}{Path(file_name).suffix}"
    await minio.put_object_tmp(object_name=object_name, file=data)
    source = PreviewSource(
        bucket=minio.tmp_bucket,
        object_name=object_name,
        file_name=file_name,
        cache_path=object_name,
        share_url=object_name,
    )
    async with space_service(bot) as svc:
        rows = await svc.add_file(
            knowledge_id=space_id, file_path=[object_name], trusted_sources=[source], skip_dedup=True
        )
    if not rows or not field(rows[0], "id"):
        raise RuntimeError(f"{file_name} 上传后没有生成文件记录")
    return field(rows[0], "id")


async def wait_files(file_ids: list[int], timeout: float, until=TERMINAL) -> dict[int, object]:
    """Poll the file rows every few seconds until each status is in ``until`` or time runs out."""
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

    deadline = time.monotonic() + timeout
    while True:
        rows = {row.id: row for row in await KnowledgeFileDao.aget_file_by_ids(file_ids)}
        if all(fid in rows and rows[fid].status in until for fid in file_ids) or time.monotonic() >= deadline:
            return rows
        await asyncio.sleep(POLL_INTERVAL)


async def chunks(bot, knowledge_id: int, file_ids: list[int] | None = None, keyword: str | None = None):
    """ES keyword query behind GET /knowledge/chunk: returns (chunks, total)."""
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

    return await asyncio.to_thread(
        KnowledgeService.get_knowledge_chunks, fake_request(), bot, knowledge_id, file_ids, keyword, 1, 10
    )


async def retrieve(bot, space_id: int, query: str) -> list:
    """Milvus + ES dual recall of the space (what space chat and desktop retrieval use)."""
    async with chat_service(bot) as svc:
        rows = await svc.aretrieve_chunks(query=query, knowledge_base_ids=[space_id], top_k=10)
    return [doc for _, doc in rows]


async def delete_space(bot, space_id: int) -> None:
    async with space_service(bot) as svc:
        await svc.delete_space(space_id)


# ---- leftovers of earlier runs (AC-28) ----------------------------------------


async def bot_user():
    """The bot as a login user, or None when it does not exist or is disabled between runs."""
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode.selfcheck import SelfcheckBotNameTakenError
    from bisheng.selfcheck.domain.services.bot_account import _find_bot

    try:
        user = await _find_bot()
    except SelfcheckBotNameTakenError:
        return None
    # A disabled account cannot load its roles; the next run's create step sweeps instead.
    if user is None or user.delete:
        return None
    return await UserPayload.init_login_user(user.user_id, user.user_name)


async def sweep_spaces(bot) -> list[Retained]:
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    retained = []
    for space in await KnowledgeDao.async_get_spaces_by_user(bot.user_id):
        if space.name.startswith(PREFIX):
            try:
                await delete_space(bot, space.id)
            except Exception as exc:
                logger.opt(exception=True).warning("[selfcheck] sweeping knowledge space {} failed", space.id)
                retained.append(Retained(kind="knowledge_space", ref=space.name, reason=f"删除失败: {exc}"))
    return retained


async def sweep_qa(bot) -> list[Retained]:
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum

    retained = []
    rows = await KnowledgeDao.aget_user_knowledge(
        bot.user_id, knowledge_type=KnowledgeTypeEnum.QA, name=PREFIX, limit=100
    )
    for kb in rows:
        if kb.user_id == bot.user_id and kb.name.startswith(PREFIX):
            try:
                await delete_legacy_knowledge(bot, kb.id)
            except Exception as exc:
                logger.opt(exception=True).warning("[selfcheck] sweeping QA knowledge {} failed", kb.id)
                retained.append(Retained(kind="qa_knowledge", ref=kb.name, reason=f"删除失败: {exc}"))
    return retained


async def delete_legacy_knowledge(bot, knowledge_id: int) -> None:
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

    await asyncio.to_thread(KnowledgeService.delete_knowledge, fake_request(), bot, knowledge_id, False)


def sweeper(fn):
    async def sweep() -> list[Retained]:
        bot = await bot_user()
        return await fn(bot) if bot else []

    return sweep


SWEEP_BUDGET = 15


async def safe_sweep(fn, bot) -> None:
    """Sweep leftovers before creating; a failed or slow sweep must not fail the check itself.

    Deleting one knowledge space can take over 10 s, so leftovers from an earlier failed run could use up
    the check's own timeout. The sweep stops after SWEEP_BUDGET seconds; the end-of-run sweeper removes the rest.
    """
    try:
        await asyncio.wait_for(fn(bot), SWEEP_BUDGET)
    except TimeoutError:
        logger.warning(
            "[selfcheck] sweeping leftovers with {} took over {} s; the end-of-run sweep goes on",
            fn.__name__,
            SWEEP_BUDGET,
        )
    except Exception:
        # Best effort: leftovers are retried at the next run and never touch real data.
        logger.opt(exception=True).warning("[selfcheck] sweeping leftovers with {} failed", fn.__name__)


Cleanup.add_sweeper("knowledge_space", sweeper(sweep_spaces))
Cleanup.add_sweeper("qa_knowledge", sweeper(sweep_qa))
