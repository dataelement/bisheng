"""Helpers shared by the round-1 UI cases: testid prefixes, waiting for a reply, and the cleanups.

Cleanups run on the event loop at run end (async, no arguments) and use the same service calls
as the API checks of the same domain, so a UI case leaves nothing the API checks would not.
"""

import time
from datetime import datetime, timedelta

from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, running_prefixes, stale
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

REPLY_TIMEOUT = 120.0
SETTLE_SECONDS = 3.0
POLL_MS = 500


def by_prefix(page_or_locator, prefix: str):
    """Elements whose data-testid starts with ``prefix`` (ids built from a backend key, e.g. ``tool-group-``)."""
    return page_or_locator.locator(f'[data-testid^="{prefix}"]')


def wait_reply(page, messages, before: str, timeout: float = REPLY_TIMEOUT, expect: str | None = None) -> str:
    """Wait until the text of ``messages`` grew past ``before`` and stopped changing; return the new text.

    Streaming answers change every few hundred ms; a pause of a few seconds means the answer ended.
    """
    deadline = time.monotonic() + timeout
    last, stable_since = None, None
    while time.monotonic() < deadline:
        text = messages.inner_text() if messages.count() else ""
        grown = text[len(before) :] if text.startswith(before) else text
        if len(grown.strip()) > 0 and text == last:
            if stable_since and time.monotonic() - stable_since >= SETTLE_SECONDS:
                if expect and expect not in grown:
                    raise CaseFailed(f"回答里没有预期的内容「{expect}」, 回答开头: {grown.strip()[:120]}")
                return grown
        else:
            stable_since = time.monotonic()
        last = text
        page.wait_for_timeout(POLL_MS)
    raise CaseFailed(f"{timeout:g} 秒内没有得到完整的回答")


def run_started() -> datetime:
    # A minute of slack for clock drift between this worker and the database.
    return datetime.now() - timedelta(minutes=1)


def track_bot_conversations(ui, since: datetime) -> None:
    """Delete the bot's conversations created by this case at run end (the case deletes what it can itself)."""

    async def remove() -> None:
        from bisheng.database.models.session import MessageSessionDao
        from bisheng.selfcheck.domain.checks.ws._common import delete_conversation
        from bisheng.selfcheck.domain.services.bot_account import _find_bot

        bot = await _find_bot()
        if bot is None:
            return
        rows = await MessageSessionDao.afilter_session(user_ids=[bot.user_id], start_date=since, include_delete=False)
        payload = await _bot_payload(bot)
        for row in rows:
            await delete_conversation(payload, row.chat_id)

    ui.register_cleanup("conversation", f"{ui.prefix} 页面检查的会话", remove)


async def _bot_payload(user):
    from bisheng.common.dependencies.user_deps import UserPayload

    return await UserPayload.init_login_user(user.user_id, user.user_name)


def track_bot_space(ui, name: str) -> None:
    """Delete the bot's knowledge space ``name`` at run end, if the case did not get to delete it."""

    async def remove() -> None:
        from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
        from bisheng.selfcheck.domain.checks.kb import _support as kb

        bot = await kb.bot_user()
        if bot is None:
            return
        for space in await KnowledgeDao.async_get_spaces_by_user(bot.user_id):
            if space.name == name:
                await kb.delete_space(bot, space.id)

    ui.register_cleanup("knowledge_space", name, remove)


async def _admin_app_ids(kind: str, name: str | None = None) -> list[str]:
    """Ids of live assistants or workflows named ``name`` (or starting with the prefix) not owned by the bot."""
    from sqlmodel import col, select

    from bisheng.core.database import get_async_db_session
    from bisheng.database.models.assistant import Assistant
    from bisheng.database.models.flow import Flow, FlowType
    from bisheng.selfcheck.domain.checks.iam.smokes import _bot_id

    bot_id = await _bot_id()
    model = Assistant if kind == "assistant" else Flow
    query = select(model.id, model.name).where(model.is_delete == 0, model.user_id != (bot_id or -1))
    if kind != "assistant":
        query = query.where(Flow.flow_type == FlowType.WORKFLOW.value)
    query = query.where(model.name == name) if name else query.where(col(model.name).startswith(PREFIX))
    async with get_async_db_session() as session:
        return list((await session.exec(query)).all())


async def _delete_app(kind: str, admin, app_id: str) -> None:
    from bisheng.selfcheck.domain.checks.app.apps import _delete_assistant, _delete_workflow

    await (_delete_assistant if kind == "assistant" else _delete_workflow)(admin, app_id)


def track_admin_app(ui, kind: str, name: str) -> None:
    """Delete the assistant or workflow ``name`` the run's admin created in the page, at run end."""

    async def remove() -> None:
        from bisheng.selfcheck.ui_checks.ctx import run_admin

        admin = await run_admin(ui.run_id)
        for app_id, _ in await _admin_app_ids(kind, name):
            await _delete_app(kind, admin, app_id)

    ui.register_cleanup(kind, name, remove)


async def _sweep_admin_apps() -> list:
    """Assistants and workflows an admin created in the page during a run that died (AC-28)."""
    from bisheng.selfcheck.domain.checks.iam.smokes import _sweep_admin

    admin = await _sweep_admin()
    if admin is None:
        return []
    keep = await running_prefixes()
    for kind in ("assistant", "workflow"):
        for app_id, name in await _admin_app_ids(kind):
            if stale(name, keep):
                await _delete_app(kind, admin, app_id)
    return []


Cleanup.add_sweeper("ui_admin_app", _sweep_admin_apps)
