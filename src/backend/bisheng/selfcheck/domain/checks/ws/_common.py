"""Helpers shared by the workbench (WS) checks.

A chat message is sent the way ``POST /api/v1/workstation/chat/completions`` sends it
(``X-BS-Run-Protocol: 2``), in this process and as the bot. ``unified_send`` reads only
headers off the request, so a bare Starlette request stands in for the HTTP one.

Some checks reuse what an earlier check of the same run created (the WS-011
conversation, the WS-015 deliverable, the WS-018 deck, the WS-024 assistant).
``shared(ctx)`` holds those objects for one run; the run executes in one process.
"""

import asyncio
import time
from datetime import datetime
from typing import Any

from starlette.requests import Request

from bisheng.selfcheck.domain.registry import Outcome

RUN_PROTOCOL_HEADER = b"x-bs-run-protocol"

# run_id -> {name: value}; dropped by a cleanup the first user registers.
_SHARED: dict[int, dict[str, Any]] = {}


class CheckFailed(Exception):
    """A step failed for a reason an admin can act on; ``outcome()`` turns it into the result."""

    def __init__(self, reason: str, step: str | None = None, status: str = "fail"):
        super().__init__(reason)
        self.reason, self.step, self.status = reason, step, status

    def outcome(self) -> Outcome:
        return Outcome(self.status, self.reason, self.step)


def shared(ctx) -> dict[str, Any]:
    if ctx.run_id not in _SHARED:
        _SHARED[ctx.run_id] = {}

        async def drop() -> None:
            _SHARED.pop(ctx.run_id, None)

        ctx.register_cleanup("run_state", str(ctx.run_id), drop)
    return _SHARED[ctx.run_id]


def fake_request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/workstation/chat/completions",
            "query_string": b"",
            "headers": [(RUN_PROTOCOL_HEADER, b"2")],
            "client": None,
        }
    )


def first_line(text: str | None, limit: int = 200) -> str:
    return (text or "").strip().replace("\n", " ")[:limit]


# ``disposition`` of the send response -> what happened to the message.
_DISPOSITIONS = {"blocked": "被内容安全审查拦下", "queued": "进入排队，没有立即开始"}  # noqa: RUF001

# Status of a knowledge file row (same values as the knowledge space page).
FILE_STATUS = {1: "解析中", 2: "解析成功", 3: "解析失败", 4: "重建中", 5: "排队中", 6: "解析超时", 7: "内容违规"}


def disposition_text(disposition) -> str:
    return _DISPOSITIONS.get(str(disposition), f"返回的处理方式是「{disposition}」")


def file_status_text(status) -> str:
    return FILE_STATUS.get(status, "找不到文件" if status is None else f"状态 {status}")


def prerequisite(item_id: str) -> str:
    """How a reason names an earlier check: its title as the report shows it, then its id."""
    from bisheng.selfcheck.domain import checklist

    title = checklist.items().get(item_id, {}).get("title")
    return f"「{title}」（{item_id}）" if title else item_id  # noqa: RUF001


def no_conversation() -> str:
    return f"{prerequisite('WS-011')}一项没有留下可用的会话，本项无法检查。"  # noqa: RUF001


async def has_menu(bot, menu_key: str) -> bool:
    """Whether the bot (default role only) has this web menu, i.e. ordinary users can use the feature."""
    from fastapi import HTTPException

    from bisheng.common.dependencies.user_deps import UserPayload

    try:
        await UserPayload.assert_effective_web_menu_contains(bot.user_id, menu_key)
    except HTTPException:
        return False
    return True


async def default_models() -> tuple[str | None, str | None]:
    """(daily chat default model id, deep research default model id) of the root tenant."""
    from bisheng.llm.domain import LLMService

    conf = await LLMService.get_workbench_llm()
    chat = conf.chat_default_model_id if conf else None
    task = conf.linsight_default_model_id if conf else None
    return (str(chat) if chat else None), (str(task) if task else None)


async def send_message(bot, text: str, model: str, **fields) -> dict:
    """Send one message as the bot; return ``{run_id, disposition, message_id, conversation_id}``."""
    from bisheng.memory.domain.services.gate import MemoryGate
    from bisheng.workstation.domain.schemas.chat import APIChatCompletion
    from bisheng.workstation.domain.services.chat_service import stream_chat_completion
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    data = APIChatCompletion(clientTimestamp=datetime.now().isoformat(), model=str(model), text=text, **fields)
    data = await WorkStationService.awith_auto_enabled_tools(data, bot)

    async def memory_register(chat_id: str) -> None:
        await MemoryGate.open(chat_id, bot)

    response = await stream_chat_completion(fake_request(), data, bot, memory_register=memory_register)
    body = getattr(response, "data", None)
    if not isinstance(body, dict) or not body.get("conversation_id"):
        raise RuntimeError(f"发送消息后没有返回会话: {first_line(str(body))}")
    return body


async def follow_run(conversation_id: str, timeout: float, on_event=None, until=None) -> list[dict]:
    """Collect the run events of a conversation until it is idle or ``timeout`` passes.

    ``on_event(event)`` may be async; it runs for every non-heartbeat event (WS-015
    answers ``ask_user`` there). ``until(event)`` returning True stops the wait early.
    Raises TimeoutError when the run is still going.
    """
    from bisheng.workstation.domain.services.run_send import follow_run_events, run_services

    svc = await run_services()
    events: list[dict] = []
    deadline = time.monotonic() + timeout

    async def collect() -> None:
        async for event in follow_run_events(svc, conversation_id):
            if event.get("type") == "heartbeat":
                continue
            events.append(event)
            if on_event is not None:
                result = on_event(event)
                if asyncio.iscoroutine(result):
                    await result
            if until is not None and until(event):
                return

    try:
        await asyncio.wait_for(collect(), max(deadline - time.monotonic(), 1))
    except TimeoutError:
        raise TimeoutError(f"{timeout:g} 秒内没有结束，期间收到 {len(events)} 条进度推送") from None  # noqa: RUF001
    return events


def event_types(events: list[dict]) -> list[str]:
    return [event.get("type") for event in events]


def answer_text(events: list[dict]) -> str:
    """The answer text a run streamed (``text`` events carry deltas)."""
    return "".join(str((event.get("data") or {}).get("text") or "") for event in events if event.get("type") == "text")


def failure_of(events: list[dict]) -> str | None:
    """The error text of a failed run, or None when the run did not fail."""
    for event in events:
        if event.get("type") == "run_failed":
            data = event.get("data") or {}
            return first_line(str(data.get("error") or data.get("message") or data))
    return None


async def messages_of(conversation_id: str) -> list:
    from bisheng.database.models.message import ChatMessageDao

    return await ChatMessageDao.aget_messages_by_chat_id(chat_id=conversation_id, limit=1000)


async def get_conversation(conversation_id: str):
    from bisheng.database.models.session import MessageSessionDao

    return await MessageSessionDao.async_get_one(conversation_id)


async def wait_title(conversation_id: str, timeout: float = 30) -> str | None:
    """The generated title, or None when it is still "New Chat" after ``timeout`` (the page waits as long)."""
    deadline = time.monotonic() + timeout
    while True:
        row = await get_conversation(conversation_id)
        if row is not None and row.name and row.name != "New Chat":
            return row.name
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(0.5)


async def create_empty_conversation(ctx, name: str) -> str:
    """A workbench conversation of the bot without messages (deleted at run end if still there)."""
    from uuid import uuid4

    from bisheng.database.models.flow import FlowType
    from bisheng.database.models.session import MessageSession, MessageSessionDao

    chat_id = uuid4().hex
    await MessageSessionDao.async_insert_one(
        MessageSession(chat_id=chat_id, name=name, flow_type=FlowType.WORKSTATION.value, user_id=ctx.bot.user_id)
    )
    register_conversation_cleanup(ctx, chat_id)
    return chat_id


async def delete_conversation(bot, conversation_id: str) -> None:
    """What ``DELETE /api/v1/chat/{chat_id}`` does."""
    from bisheng.chat_session.domain.chat import ChatSessionService

    await ChatSessionService.delete_session(conversation_id, bot, "")


def register_conversation_cleanup(ctx, conversation_id: str) -> None:
    async def remove() -> None:
        await delete_conversation(ctx.bot, conversation_id)

    ctx.register_cleanup("conversation", conversation_id, remove)
