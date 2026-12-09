"""Conversation into a knowledge space (WS-026) and answer citations (WS-023).

Both use one private knowledge space of the bot, ``selfcheck_<run>_space``, made here
instead of borrowing the knowledge-base domain's space: the checks stay independent.
WS-023 asks about the file WS-026 imports, so it runs after WS-026.
"""

import asyncio
import time
from contextlib import asynccontextmanager

from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.checks.ws.chat import chat_once
from bisheng.selfcheck.domain.registry import Outcome, check

PARSE_TIMEOUT = 180
FILE_SUCCESS = 2
FILE_FAILED = (3, 6, 7)  # failed, timed out, blocked by content safety


# ---- adapters (tests replace these) -------------------------------------------


@asynccontextmanager
async def space_service(bot):
    """``KnowledgeSpaceService`` wired as ``Depends(get_knowledge_space_service)`` wires it."""
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.api import dependencies as deps

    async with get_async_db_session() as session:
        yield await deps.get_knowledge_space_service(
            request=c.fake_request(),
            session=session,
            login_user=bot,
            version_repo=await deps.get_knowledge_document_version_repository(session),
            doc_repo=await deps.get_knowledge_document_repository(session),
            knowledge_file_repo=await deps.get_knowledge_file_repository(session),
        )


async def file_status(file_id: int) -> int | None:
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

    row = await KnowledgeFileDao.query_by_id(file_id)
    return row.status if row else None


async def import_conversation(bot, conversation_id: str, message_ids: list[int], space_id: int) -> int:
    from bisheng.workstation.domain.schemas.conversation_export import ImportMessagesToKnowledgeRequest
    from bisheng.workstation.domain.services.conversation_export_service import ConversationExportService

    request = ImportMessagesToKnowledgeRequest(
        chat_id=conversation_id, message_ids=message_ids, knowledge_space_id=space_id
    )
    async with space_service(bot) as service:
        result = await ConversationExportService.import_messages_to_knowledge(request, bot, service)
    return result.file_id


async def resolve_citations(bot, citation_ids: list[str]):
    """(resolved items, unresolved reasons) as ``POST /api/v1/citations/resolve`` answers."""
    from bisheng.citation.domain.repositories.implementations.message_citation_repository_impl import (
        MessageCitationRepositoryImpl,
    )
    from bisheng.citation.domain.services.citation_resolve_service import CitationResolveService
    from bisheng.core.database import get_async_db_session

    async with get_async_db_session() as session:
        return await CitationResolveService(MessageCitationRepositoryImpl(session)).resolve_citations_with_reasons(
            citation_ids, login_user=bot
        )


def citation_ids(text: str) -> list[str]:
    from bisheng.citation.domain.services.citation_prompt_helper import extract_citation_ids_from_text

    return sorted(extract_citation_ids_from_text(text))


async def ensure_space(ctx) -> int:
    """The run's private knowledge space of the bot; deleted at run end."""
    from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum

    state = c.shared(ctx)
    if "space_id" not in state:
        name = f"{ctx.prefix}_space"
        async with space_service(ctx.bot) as service:
            space = await service.create_knowledge_space(name, auth_type=AuthTypeEnum.PRIVATE)
        state["space_id"] = space.id

        async def remove() -> None:
            async with space_service(ctx.bot) as service:
                await service.delete_space(space.id)

        ctx.register_cleanup("knowledge_space", name, remove)
    return state["space_id"]


# ---- checks -----------------------------------------------------------------------


@check("WS-026", tier="smoke", needs=("WS-011",), timeout=PARSE_TIMEOUT + 60)
async def ws_026_import_to_space(ctx):
    conversation_id = c.shared(ctx).get("conversation_id")
    if not conversation_id:
        return Outcome("fail", "没有拿到 WS-011 创建的会话。", "准备")
    space_id = await ensure_space(ctx)
    ids = [m.id for m in await c.messages_of(conversation_id)]
    file_id = await import_conversation(ctx.bot, conversation_id, ids, space_id)
    deadline = time.monotonic() + PARSE_TIMEOUT
    while (status := await file_status(file_id)) != FILE_SUCCESS:
        if status in FILE_FAILED or time.monotonic() >= deadline:
            return Outcome(
                "fail",
                f"对话导入知识空间后没有解析成功(文件状态 {status})。请运维确认 knowledge 队列的 celery worker 在运行, "
                "并确认默认 embedding 模型能调通。",
                "文件解析",
            )
        await asyncio.sleep(3)
    c.shared(ctx)["space_ready"] = True
    return None


@check("WS-023", tier="smoke", needs=("WS-011", "WS-026"), timeout=240)
async def ws_023_citations(ctx):
    space_id = c.shared(ctx).get("space_id")
    if not c.shared(ctx).get("space_ready"):
        return Outcome("fail", "没有可检索的自检知识空间(WS-026 没有完成)。", "准备")
    try:
        _conversation_id, events = await chat_once(
            ctx,
            f"{ctx.prefix} 根据知识空间里的对话记录回答: 用户说他喜欢什么样的回答? 请标注来源。",
            timeout=180,
            use_knowledge_base={"knowledge_space_ids": [space_id]},
        )
    except c.CheckFailed as e:
        return e.outcome()
    ids = citation_ids(c.answer_text(events))
    if not ids:
        return Outcome(
            "fail",
            "勾选知识空间的对话答案里没有引用角标。请确认知识空间检索正常, 并确认系统配置 "
            "linsight.citation_handles_enabled 为 true。",
            "引用角标",
        )
    resolved = await resolve_citations(ctx.bot, ids)
    if not resolved.items:
        return Outcome(
            "fail", "答案里的引用角标解析不出来源。请查看 backend 日志里 /citations 接口的报错。", "解析角标"
        )
    # An unknown id must come back as a reason, not as an error.
    await resolve_citations(ctx.bot, [f"{ctx.prefix}_missing"])
    return None
