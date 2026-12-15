"""Long-term memory: manual write and index (WS-008), Beat scan and consolidation (WS-031).

Both clean up with ``MemoryService.clear``: it hard-deletes every memory of the bot
(items, index, stored details, session cursors, turn records).
"""

import asyncio
from datetime import datetime, timedelta

from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.registry import Outcome, check

# Memory cursor state after a consolidation that did not finish -> plain words.
_CURSOR_STATES = {"pending": "还在排队等待整理", "running": "整理还在进行"}


def _cursor_text(cursor) -> str:
    if cursor is None:
        return "这个会话没有整理记录"
    return _CURSOR_STATES.get(cursor.state, f"整理状态是「{cursor.state}」")


SCAN_MARK_KEY = "memory:scan:last"
# The scan mark lives scan_interval minutes minus 5 s and Beat fires every 60 s.
SCAN_RETRY_SECONDS = 70
# The first write on a fresh install also creates the ES index and the Milvus collection inside the
# product's 3 s index budget, so it can stay pending for the hourly reconcile. Index again as reconcile does.
INDEX_RETRIES = 3
INDEX_RETRY_PAUSE = 3.0


# ---- adapters (tests replace these) -------------------------------------------


async def embedding_model_id():
    from bisheng.llm.domain import LLMService

    return (await LLMService.aget_knowledge_llm()).embedding_model_id


def memory_ctx(bot):
    from bisheng.memory.domain.services.context import build_user_context

    return build_user_context(bot)


def memory_service():
    from bisheng.memory.domain.services.factory import get_memory_service

    return get_memory_service()


def search_service():
    from bisheng.memory.domain.services.factory import get_search_service

    return get_search_service()


async def memory_config():
    from bisheng.memory.domain.config import aget_memory_config

    return await aget_memory_config()


async def scan_mark_exists() -> bool:
    from bisheng.core.cache.redis_manager import get_redis_client

    return bool(await (await get_redis_client()).async_connection.exists(SCAN_MARK_KEY))


async def cursor_of(chat_id: str):
    from bisheng.memory.domain.repositories.cursor_repository import CursorRepository

    return await CursorRepository.get(chat_id)


async def consolidate(tenant_id: int, user_id: int, now: datetime) -> None:
    from bisheng.memory.domain.services.factory import get_consolidator

    await get_consolidator().consolidate_user(tenant_id, user_id, now=now)


def register_clear(ctx) -> None:
    async def clear() -> None:
        await memory_service().clear(memory_ctx(ctx.bot))

    ctx.register_cleanup("memory", f"user:{ctx.bot.user_id}", clear)


# ---- checks -----------------------------------------------------------------------


@check("WS-008", tier="smoke", timeout=60)
async def ws_008_memory_write(ctx):
    if not await embedding_model_id():
        return Outcome(
            "fail",
            "「模型 → 系统模型设置 → 知识模型」里没有选择默认 embedding 模型，记忆无法建立向量索引。",  # noqa: RUF001
            "准备",
        )
    mctx = memory_ctx(ctx.bot)
    service = memory_service()
    register_clear(ctx)
    result = await service.add_manual(mctx, f"{ctx.prefix} 我喜欢简洁的回答")
    if result.item_id not in {item.id for item in await service.list(mctx)}:
        return Outcome("fail", "写入的记忆没有出现在记忆列表中。请运维查看后端服务日志。", "记忆列表")
    items = await service.get_items(mctx, [result.item_id])
    for _ in range(INDEX_RETRIES):
        if not items or items[0].index_state == "ok":
            break
        # A cancelled Milvus write keeps running in its thread; give it time to finish creating the collection.
        await asyncio.sleep(INDEX_RETRY_PAUSE)
        await service.index_items(mctx, items)
        items = await service.get_items(mctx, [result.item_id])
    if not items or items[0].index_state != "ok":
        return Outcome(
            "fail",
            f"记忆已保存，但重试 {INDEX_RETRIES} 次（每次限时 3 秒）仍没有写进全文检索库或向量库。",  # noqa: RUF001
            "建索引",
        )
    hits = await search_service().search(mctx, ctx.prefix)
    if result.item_id not in {hit.item_id for hit in hits}:
        return Outcome(
            "fail",
            "按关键词检索不到刚写入的记忆。请运维确认全文检索库（Elasticsearch）和向量库（Milvus）正常。",  # noqa: RUF001
            "检索",
        )
    return None


@check("WS-031", tier="smoke", needs=("WS-011", "WS-008"), timeout=240)
async def ws_031_memory_consolidation(ctx):
    config = await memory_config()
    if config.auto_consolidation_enabled and not await scan_mark_exists():
        await asyncio.sleep(SCAN_RETRY_SECONDS)
        if not await scan_mark_exists():
            return Outcome(
                "fail",
                "最近一个扫描周期内，长期记忆扫描没有执行。",  # noqa: RUF001
                "定时扫描",
            )
    chat_id = c.shared(ctx).get("conversation_id")
    if not chat_id:
        return Outcome("fail", c.no_conversation(), "准备")
    if await cursor_of(chat_id) is None:
        return Outcome(
            "fail",
            "日常对话没有登记到长期记忆，会话结束后不会整理记忆。请运维查看后端服务日志。",  # noqa: RUF001
            "登记",
        )
    register_clear(ctx)
    mctx = memory_ctx(ctx.bot)
    # Pretend the quiet time has passed instead of waiting quiet_minutes (8 hours by default).
    await consolidate(mctx.tenant_id, ctx.bot.user_id, datetime.now() + timedelta(minutes=config.quiet_minutes + 1))
    cursor = await cursor_of(chat_id)
    if cursor is None or cursor.state != "idle":
        return Outcome(
            "fail",
            f"整理记忆没有完成: {_cursor_text(cursor)}。",
            "整理记忆",
        )
    return None
