"""In-app messages (WS-022), app lists and a bot assistant (WS-024), chat with it (WS-033).

The bot creates and owns ``selfcheck_<run>_assistant``; an owner sees its own app, so
no grant is needed. Putting an assistant online creates no approval request.
"""

from contextlib import asynccontextmanager

from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.registry import Outcome, check

ASSISTANT_ONLINE = 2
ASSISTANT_OFFLINE = 1


# ---- adapters (tests replace these) -------------------------------------------


@asynccontextmanager
async def message_service():
    from bisheng.core.database import get_async_db_session
    from bisheng.message.domain.repositories.implementations.inbox_message_read_repository_impl import (
        InboxMessageReadRepositoryImpl,
    )
    from bisheng.message.domain.repositories.implementations.inbox_message_repository_impl import (
        InboxMessageRepositoryImpl,
    )
    from bisheng.message.domain.services.message_service import MessageService

    async with get_async_db_session() as session:
        yield MessageService(InboxMessageRepositoryImpl(session), InboxMessageReadRepositoryImpl(session))


async def app_lists(bot) -> None:
    """The lists the workbench app pages load; any error propagates."""
    import asyncio

    from bisheng.chat_session.domain.chat import ChatSessionService

    # These endpoints filter and decorate in place; there is no single service function to call.
    from bisheng.workstation.api.endpoints.apps import get_frequently_used_chat, get_recommended_apps, get_used_apps

    await asyncio.to_thread(lambda: ChatSessionService.get_app_chat_list(login_user=bot))
    await get_recommended_apps(login_user=bot)
    await get_frequently_used_chat(login_user=bot)
    await get_used_apps(login_user=bot)


async def visible_app_ids(bot, keyword: str) -> set[str]:
    """Ids of the online untagged apps the bot sees in the app center (``/app/uncategorized``)."""
    from bisheng.api.services.workflow import WorkFlowService
    from bisheng.core.context.tenant import strict_tenant_filter

    with strict_tenant_filter():
        page = await WorkFlowService.get_uncategorized_flows_envelope(bot, page_size=50, keyword=keyword)
    return {str(item["id"] if isinstance(item, dict) else item.id) for item in page.data}


async def create_assistant(bot, name: str, model_id: str) -> str:
    from bisheng.api.services.assistant import AssistantService
    from bisheng.database.models.assistant import Assistant

    info = await AssistantService.create_assistant(
        c.fake_request(),
        bot,
        Assistant(name=name, prompt="你是系统自检助手, 回答要简短。", model_name=model_id, user_id=bot.user_id),
    )
    return info.id


async def set_assistant_status(bot, assistant_id: str, status: int) -> None:
    from bisheng.api.services.assistant import AssistantService

    await AssistantService.update_status(c.fake_request(), bot, assistant_id, status)


async def delete_assistant(bot, assistant_id: str) -> None:
    from bisheng.api.services.assistant import AssistantService

    await AssistantService.delete_assistant(c.fake_request(), bot, assistant_id)


async def ask_assistant(bot, assistant_id: str, question: str) -> str:
    """One non-streaming round through the service ``/api/v2/assistant/chat/completions`` uses."""
    from bisheng.assistant.domain.services.published_assistant_service import PublishedAssistantService

    completion, _ = await PublishedAssistantService.complete(
        assistant_id=assistant_id,
        model=assistant_id,
        messages=[{"role": "user", "content": question}],
        stream=False,
        temperature=0,
        operator=bot,
    )
    return str(completion.payload["choices"][0]["message"]["content"] or "")


# ---- checks -----------------------------------------------------------------------


@check("WS-022", tier="smoke")
async def ws_022_inbox(ctx):
    bot = ctx.bot
    # Plain text content carries no action code, so nothing is forwarded to an external IM.
    async with message_service() as service:
        before = (await service.get_unread_count(bot)).total
        message = await service.send_generic_notify(
            sender=bot.user_id,
            receiver_user_ids=[bot.user_id],
            content_item_list=[{"type": "text", "content": f"{ctx.prefix} 系统自检"}],
        )

    async def remove() -> None:
        from bisheng.common.errcode.message import MessageNotFoundError

        async with message_service() as service:
            try:
                await service.delete_message(message.id, bot)
            except MessageNotFoundError:
                pass

    ctx.register_cleanup("inbox_message", str(message.id), remove)
    async with message_service() as service:
        unread = (await service.get_unread_count(bot)).total
        listed = {item.id for item in (await service.get_message_list(bot, page=1, page_size=50)).data}
    if unread < before + 1:
        return Outcome(
            "fail",
            "发出站内信后，未读数没有增加。",  # noqa: RUF001
            "未读数",
        )
    if message.id not in listed:
        return Outcome("fail", "站内信列表里没有刚发出的消息。", "消息列表")
    async with message_service() as service:
        await service.mark_as_read([message.id], bot)
        if (await service.get_unread_count(bot)).total >= unread:
            return Outcome("fail", "标为已读后，未读数没有减少。", "标为已读")  # noqa: RUF001
        await service.delete_message(message.id, bot)
    return None


@check("WS-024", tier="smoke", timeout=90)
async def ws_024_app_center(ctx):
    await app_lists(ctx.bot)
    model, _ = await c.default_models()
    # APP-013 already creates "<prefix>_assistant" in this run; the product refuses a repeated name per owner.
    name = f"{ctx.prefix}_ws_assistant"
    assistant_id = await create_assistant(ctx.bot, name, model or "")

    async def remove() -> None:
        await set_assistant_status(ctx.bot, assistant_id, ASSISTANT_OFFLINE)
        await delete_assistant(ctx.bot, assistant_id)

    ctx.register_cleanup("assistant", name, remove)
    try:
        await set_assistant_status(ctx.bot, assistant_id, ASSISTANT_ONLINE)
    except Exception as e:
        return Outcome(
            "fail",
            f"自检助手上线失败: {c.first_line(str(e))}。请到「模型 → 系统模型设置 → 用户可选模型」确认所选模型能调通。",
            "上线助手",
        )
    if assistant_id not in await visible_app_ids(ctx.bot, name):
        return Outcome(
            "fail",
            "自检助手上线后，没有出现在应用广场里。",  # noqa: RUF001
            "应用广场",
        )
    c.shared(ctx)["assistant_id"] = assistant_id
    return None


@check("WS-033", tier="smoke", needs=("WS-024",), timeout=90)
async def ws_033_app_chat(ctx):
    assistant_id = c.shared(ctx).get("assistant_id")
    if not assistant_id:
        return Outcome("fail", f"{c.prerequisite('WS-024')}一项没有留下上线的自检助手，本项无法检查。", "准备")  # noqa: RUF001
    answer = await ask_assistant(ctx.bot, assistant_id, f"{ctx.prefix} 请只回复 OK")
    if not answer.strip():
        return Outcome("fail", "自检助手没有返回回答。", "助手对话")
    return None
