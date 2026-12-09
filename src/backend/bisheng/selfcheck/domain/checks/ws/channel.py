"""Channels: create (WS-021), article sync (WS-028), article chat (WS-029), article into a space (WS-030)."""

import asyncio
import time
from contextlib import asynccontextmanager

from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.checks.ws.knowledge import FILE_FAILED, FILE_SUCCESS, ensure_space, file_status
from bisheng.selfcheck.domain.registry import Outcome, check

PARSE_TIMEOUT = 180
SEARCH_KEYWORD = "新闻"


# ---- adapters (tests replace these) -------------------------------------------


@asynccontextmanager
async def channel_service():
    """``ChannelService`` wired as ``Depends(get_channel_service)`` wires it."""
    from bisheng.channel.api.dependencies import get_channel_service
    from bisheng.core.database import get_async_db_session

    async with get_async_db_session() as session:
        yield await get_channel_service(session)


async def referenced_source_ids() -> list[str]:
    """Information sources some channel of this tenant already subscribes to."""
    from bisheng.channel.domain.repositories.implementations.channel_repository_impl import ChannelRepositoryImpl
    from bisheng.core.database import get_async_db_session

    async with get_async_db_session() as session:
        return sorted(await ChannelRepositoryImpl(session).find_all_referenced_source_ids())


async def search_source_id(keyword: str) -> str | None:
    from bisheng.core.external.bisheng_information_client.bisheng_information_manager import (
        get_bisheng_information_client,
    )

    client = await get_bisheng_information_client()
    sources, _total = await client.search_information_sources(query=keyword, page=1, page_size=1)
    return sources[0].id if sources else None


async def article_doc_ids(source_ids: list[str], limit: int = 1) -> list[str]:
    from bisheng.channel.domain.services.article_es_service import ArticleEsService

    page = await ArticleEsService().search_articles(source_ids=source_ids, page=1, page_size=limit)
    return [item.doc_id for item in page.data]


def beat_alive() -> bool:
    from bisheng.worker.selfcheck import read_beat_heartbeat

    return bool(read_beat_heartbeat()["alive"])


async def article_chat(bot, doc_id: str, model_id: str, text: str) -> None:
    """``POST /api/v1/channel/chat/completions``: the reply steps live in the endpoint, so call it."""
    from bisheng.channel.api.endpoints.channel_chat import chat_completions
    from bisheng.channel.domain.schemas.channel_chat_schema import ChannelArticleChatRequest

    response = await chat_completions(
        ChannelArticleChatRequest(article_doc_id=doc_id, text=text, model_id=int(model_id)), login_user=bot
    )
    async for _chunk in response.body_iterator:
        pass


async def article_chat_messages(bot, doc_id: str):
    from bisheng.channel.domain.services.channel_chat_service import ChannelChatService

    return await ChannelChatService.get_chat_messages(doc_id, bot)


async def clear_article_chat(bot, doc_id: str) -> None:
    from bisheng.channel.domain.services.channel_chat_service import ChannelChatService

    await ChannelChatService.clear_chat(doc_id, bot)


async def _channel_open(ctx) -> bool:
    return await c.has_menu(ctx.bot, "subscription")


async def _sources_with_articles() -> tuple[list[str], list[str]]:
    sources = await referenced_source_ids()
    return sources, (await article_doc_ids(sources) if sources else [])


# ---- checks -----------------------------------------------------------------------


@check("WS-021", tier="smoke", needs=("WS-006",))
async def ws_021_create_channel(ctx):
    from bisheng.channel.domain.models.channel import ChannelVisibilityEnum
    from bisheng.channel.domain.schemas.channel_manager_schema import (
        CreateChannelRequest,
        MyChannelQueryRequest,
        QueryTypeEnum,
    )

    if not await _channel_open(ctx):
        return Outcome("disabled", "默认角色没有「订阅」菜单, 普通用户不使用频道功能, 本项没有检查。")
    # A source some channel already uses adds no new subscription on the information service.
    source = next(iter(await referenced_source_ids()), None) or await search_source_id(SEARCH_KEYWORD)
    name = f"{ctx.prefix}_channel"
    async with channel_service() as service:
        await service.get_creation_permission_context(ctx.bot)
        channel = await service.create_channel(
            CreateChannelRequest(
                name=name, source_list=[source] if source else [], visibility=ChannelVisibilityEnum.PRIVATE
            ),
            ctx.bot,
        )

    async def remove() -> None:
        async with channel_service() as service:
            await service.dismiss_channel(channel.id, ctx.bot)

    ctx.register_cleanup("channel", name, remove)
    async with channel_service() as service:
        mine = await service.get_my_channels(MyChannelQueryRequest(query_type=QueryTypeEnum.CREATED), ctx.bot)
    if channel.id not in {item.id for item in mine}:
        return Outcome("fail", "新建的频道没有出现在「我创建的频道」里。", "频道列表")
    async with channel_service() as service:
        await service.dismiss_channel(channel.id, ctx.bot)
    return None


@check("WS-028", tier="probe", level="可选", group="channel", needs=("WS-006",))
async def ws_028_article_sync(ctx):
    sources, docs = await _sources_with_articles()
    if not sources:
        return Outcome("disabled", "还没有任何频道订阅信息源, 本项不适用。")
    if not beat_alive():
        return Outcome(
            "fail",
            "celery beat 没有在运行, 频道不会定时拉取新文章。请运维确认 celery beat 和 default 队列 worker 在运行。",
            "定时任务",
        )
    if not docs:
        return Outcome(
            "fail",
            f"频道订阅了 {len(sources)} 个信息源, 但检索服务里没有它们的文章。请运维确认 default 队列 worker 在运行, "
            "也可以在频道管理里点『立即同步』。",
            "文章入库",
        )
    return None


@check("WS-029", tier="smoke", level="可选", group="channel", needs=("WS-028",), timeout=120)
async def ws_029_article_chat(ctx):
    model, _ = await c.default_models()
    if not model:
        return Outcome("fail", "没有配置日常对话默认模型。请到「模型 → 工作台模型设置」选择。", "准备")
    _sources, docs = await _sources_with_articles()
    if not docs:
        return Outcome("fail", "没有可用的频道文章。", "准备")
    doc_id = docs[0]

    async def remove() -> None:
        await clear_article_chat(ctx.bot, doc_id)

    ctx.register_cleanup("article_chat", doc_id, remove)
    await article_chat(ctx.bot, doc_id, model, f"{ctx.prefix} 用一句话概括这篇文章。")
    messages = await article_chat_messages(ctx.bot, doc_id) or []
    answers = [m for m in messages if m.is_bot and (m.message or "").strip()]
    if not answers:
        return Outcome("fail", "频道文章问答没有得到回答。请先确认对话模型能调通, 再确认 ES 正常。", "文章问答")
    return None


@check("WS-030", tier="smoke", level="可选", group="channel", needs=("WS-028",), timeout=PARSE_TIMEOUT + 60)
async def ws_030_article_to_space(ctx):
    from bisheng.channel.domain.schemas.channel_manager_schema import AddArticlesToKnowledgeSpaceRequest

    _sources, docs = await _sources_with_articles()
    if not docs:
        return Outcome("fail", "没有可用的频道文章。", "准备")
    space_id = await ensure_space(ctx)
    async with channel_service() as service:
        files = await service.add_articles_to_knowledge_space(
            AddArticlesToKnowledgeSpaceRequest(knowledge_id=space_id, article_ids=docs[:1]), ctx.bot, None
        )
    if not files:
        return Outcome("fail", "文章没有加入知识空间。请查看 backend 日志。", "加入知识空间")
    deadline = time.monotonic() + PARSE_TIMEOUT
    while (status := await file_status(files[0].id)) != FILE_SUCCESS:
        if status in FILE_FAILED or time.monotonic() >= deadline:
            return Outcome(
                "fail",
                f"频道文章加入知识空间后没有解析成功(文件状态 {status})。请运维确认 knowledge 队列 worker 在运行。",
                "文件解析",
            )
        await asyncio.sleep(3)
    return None
