"""Daily chat as the bot: send and stream (WS-011) and what builds on that conversation.

WS-012 conversation list, WS-013 attachment, WS-014 export, WS-025 web search,
WS-032 projects, WS-034 share link.
"""

import asyncio
from contextlib import asynccontextmanager

from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.registry import Outcome, check

CHAT_TIMEOUT = 60
NO_CHAT_MODEL = "没有设置默认模型。请到「模型 → 系统模型设置 → 用户可选模型」的「默认模型」中选择。"


async def chat_once(ctx, text: str, timeout: float = CHAT_TIMEOUT, **fields) -> tuple[str, list[dict]]:
    """Send ``text`` as the bot in a new conversation, wait for the run; return (conversation id, events).

    The conversation is deleted at run end. Raises when the run fails or does not end in time.
    """
    model, _ = await c.default_models()
    if not model:
        raise c.CheckFailed(NO_CHAT_MODEL, "默认对话模型")
    body = await c.send_message(ctx.bot, text, model, **fields)
    conversation_id = body["conversation_id"]
    c.register_conversation_cleanup(ctx, conversation_id)
    if body.get("disposition") != "started":
        raise c.CheckFailed(f"消息发出后没有开始执行: {c.disposition_text(body.get('disposition'))}。", "发送消息")
    events = await c.follow_run(conversation_id, timeout)
    error = c.failure_of(events)
    if error:
        raise c.CheckFailed(f"模型回答时出错: {error}", "模型回答")
    return conversation_id, events


@check("WS-011", tier="smoke", timeout=CHAT_TIMEOUT + 60)
async def ws_011_daily_chat(ctx):
    try:
        conversation_id, events = await chat_once(ctx, f"{ctx.prefix} 我喜欢简洁的回答。请只回复 OK")
    except c.CheckFailed as e:
        return e.outcome()
    if not c.answer_text(events).strip():
        return Outcome("fail", "默认模型没有返回任何文字。", "模型回答")
    messages = await c.messages_of(conversation_id)
    questions = [m for m in messages if not m.is_bot]
    answers = [m for m in messages if m.is_bot]
    if len(questions) != 1 or len(answers) != 1:
        return Outcome(
            "fail",
            f"会话里应有一问一答两条消息，实际保存了提问 {len(questions)} 条、回答 {len(answers)} 条。"  # noqa: RUF001
            "请运维查看后端服务日志。",
            "保存消息",
        )
    c.shared(ctx)["conversation_id"] = conversation_id
    # Later checks rename this conversation; a late title would overwrite that name.
    if await c.wait_title(conversation_id) is None:
        return Outcome(
            "fail",
            "回答正常，但 30 秒内没有生成会话标题。"  # noqa: RUF001
            "请在「模型 → 系统模型设置 → 用户可选模型」确认「会话标题生成模型」能调通（没有设置时用当前对话的模型）。",  # noqa: RUF001
            "生成标题",
        )
    return None


async def list_sessions(bot) -> dict:
    """``GET /api/v1/chat/list``: chat id -> row, newest 50."""
    from bisheng.chat_session.domain.chat import ChatSessionService

    rows = await asyncio.to_thread(ChatSessionService.get_user_session_list, bot, 1, 50)
    return {row.chat_id: row for row in rows}


async def rename_session(bot, conversation_id: str, name: str) -> None:
    from bisheng.chat_session.domain.chat import ChatSessionService

    await ChatSessionService.rename_session(conversation_id, name, bot)


@check("WS-012", tier="smoke", needs=("WS-011",))
async def ws_012_conversation_list(ctx):
    conversation_id = c.shared(ctx).get("conversation_id")
    if not conversation_id:
        return Outcome("fail", c.no_conversation(), "准备")
    if conversation_id not in await list_sessions(ctx.bot):
        return Outcome("fail", "会话列表里没有刚创建的会话。", "会话列表")
    if not await c.messages_of(conversation_id):
        return Outcome("fail", "读不到会话的历史消息。", "历史消息")
    new_name = f"{ctx.prefix}_renamed"
    await rename_session(ctx.bot, conversation_id, new_name)
    row = (await list_sessions(ctx.bot)).get(conversation_id)
    if row is None or row.name != new_name:
        return Outcome("fail", "会话改名后, 列表里的名称没有变化。", "重命名")

    # Delete a second, empty conversation: WS-014, WS-026 and WS-034 still use the first one.
    spare = await c.create_empty_conversation(ctx, f"{ctx.prefix}_delete")
    await c.delete_conversation(ctx.bot, spare)
    row = await c.get_conversation(spare)
    if row is not None and not row.is_delete:
        return Outcome("fail", "删除会话后, 会话仍然存在。", "删除")
    return None


def _shared_conversation(ctx) -> str:
    conversation_id = c.shared(ctx).get("conversation_id")
    if not conversation_id:
        raise c.CheckFailed(c.no_conversation(), "准备")
    return conversation_id


# ---- WS-013: attachment ---------------------------------------------------------


def _docx_with(text: str) -> bytes:
    import io

    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


async def upload_attachment(bot, filename: str, data: bytes) -> dict:
    """What the composer's ``POST /api/v1/workstation/files`` does; returns its payload."""
    import io
    from uuid import uuid4

    from starlette.datastructures import Headers, UploadFile

    # The endpoint holds the upload steps; there is no service function to call instead.
    from bisheng.workstation.api.endpoints.knowledge import upload_file

    file = UploadFile(
        io.BytesIO(data),
        filename=filename,
        size=len(data),
        headers=Headers({"content-type": "application/octet-stream"}),
    )
    response = await upload_file(request=None, file=file, file_id=uuid4().hex, login_user=bot)
    return response.data


async def remove_attachment(payload: dict) -> None:
    from urllib.parse import urlparse

    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    minio = await get_minio_storage()
    # filepath is "/<tmp bucket>/<object name>?<signature>".
    parts = urlparse(payload["filepath"]).path.lstrip("/").split("/", 1)
    if len(parts) == 2 and parts[0] == minio.tmp_bucket:
        await minio.remove_object(bucket_name=minio.tmp_bucket, object_name=parts[1])


@check("WS-013", tier="smoke", needs=("WS-011",), timeout=180)
async def ws_013_attachment_answer(ctx):
    from uuid import uuid4

    token = f"SC{uuid4().hex[:8].upper()}"
    name = f"{ctx.prefix}.docx"
    payload = await upload_attachment(ctx.bot, name, _docx_with(f"自检口令是 {token}。这是第一句话。"))

    async def remove() -> None:
        await remove_attachment(payload)

    ctx.register_cleanup("attachment", name, remove)
    files = [{"file_id": payload["file_id"], "file_name": payload["filename"], "filepath": payload["filepath"]}]
    try:
        _conversation_id, events = await chat_once(
            ctx, f"{ctx.prefix} 附件里的自检口令是什么? 只回答口令。", timeout=150, files=files
        )
    except c.CheckFailed as e:
        return e.outcome()
    if token not in c.answer_text(events):
        return Outcome(
            "fail",
            "模型没有答出附件里的口令，附件可能没有解析出来。",  # noqa: RUF001
            "附件问答",
        )
    return None


# ---- WS-014: export ----------------------------------------------------------------

EXPORT_FORMATS = (("docx", b"PK"), ("pdf", b"%PDF"), ("md", b""), ("txt", b""))


async def export_conversation(bot, conversation_id: str, message_ids: list[int], fmt: str) -> bytes:
    from bisheng.workstation.api.endpoints.conversation_export import _run_export
    from bisheng.workstation.domain.schemas.conversation_export import ExportFormat, ExportMessagesRequest

    request = ExportMessagesRequest(chat_id=conversation_id, message_ids=message_ids, format=ExportFormat(fmt))
    _name, data = await _run_export(request, bot, request.format)
    return data


@check("WS-014", tier="smoke", needs=("WS-011",), timeout=120)
async def ws_014_export(ctx):
    try:
        conversation_id = _shared_conversation(ctx)
    except c.CheckFailed as e:
        return e.outcome()
    ids = [m.id for m in await c.messages_of(conversation_id)]
    bad = []
    for fmt, head in EXPORT_FORMATS:
        try:
            data = await export_conversation(ctx.bot, conversation_id, ids, fmt)
        except Exception as e:
            bad.append(f"{fmt}: {c.first_line(str(e), 120) or type(e).__name__}")
            continue
        if not data.strip() or not data.startswith(head):
            bad.append(f"{fmt}: 导出的文件内容无效")
    if bad:
        return Outcome(
            "fail",
            "对话导出失败: " + "；".join(bad) + "。",  # noqa: RUF001
            "导出",
        )
    return None


# ---- WS-025: web search -------------------------------------------------------------


async def web_search_tool():
    """The web search tool when it exists and has a provider configured, else None."""
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
    from bisheng.tool.domain.services.executor import ToolExecutor

    tool = await GptsToolsDao.aget_tool_by_tool_key(tool_key="web_search")
    if tool is None:
        return None
    tool_type = await GptsToolsDao.aget_one_tool_type(tool_type_id=tool.type)
    if tool_type is None or not ToolExecutor.parse_preset_extra(tool, tool_type):
        return None
    return tool


async def open_tool_for_bot(bot, tool):
    """Switch ``tool`` on for the bot when it is not opened; return the undo, or None when nothing changed.

    F006: after an upgrade web search can be user-selectable, and the bot account never switched it on,
    so the executor would refuse it. The bot's own switch is restored by the undo.
    """
    from sqlalchemy import delete

    from bisheng.common.models.config import Config
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.core.database import get_async_db_session
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
    from bisheng.tool.domain.services.user_availability import (
        UserToolAvailabilityService,
        ausage_modes_migrated,
        group_key,
        is_opened,
        switch_of,
        usage_mode_of,
    )

    group = await GptsToolsDao.aget_one_tool_type(tool_type_id=tool.type)
    service = UserToolAvailabilityService(bot.user_id)
    states = await service.explicit_states()
    if is_opened(
        usage_mode_of(group),
        switch_of(states, tool.id, tool.type),
        await ausage_modes_migrated(get_current_tenant_id()),
    ):
        return None
    explicit = states.get(group_key(tool.type))
    await service.save_group(tool.type, True)
    key = f"{service.repository.prefix(bot.user_id)}{group_key(tool.type)}"

    async def undo() -> None:
        if explicit is False:
            await service.save_group(tool.type, False)
            return
        async with get_async_db_session() as session:
            await session.execute(delete(Config).where(Config.key == key))
            await session.commit()

    return undo


@check("WS-025", tier="smoke", level="可选", group="external_services", needs=("WS-011",), timeout=180)
async def ws_025_web_search(ctx):
    tool = await web_search_tool()
    if tool is None:
        return Outcome("disabled", "没有配置联网搜索。需要时到「构建 → 工具」的「联网搜索」里配置服务商和 API key。")
    undo = await open_tool_for_bot(ctx.bot, tool)
    if undo is not None:
        ctx.register_cleanup("tool_availability", f"web_search:{tool.id}", undo)
    try:
        _conversation_id, events = await chat_once(
            ctx,
            f"{ctx.prefix} 联网搜索今天的一条新闻, 并标出来源。",
            timeout=150,
            tools=[{"id": tool.id, "tool_key": "web_search", "type": "tool"}],
        )
    except c.CheckFailed as e:
        return e.outcome()
    calls = [e for e in events if e.get("type") == "tool_call"]
    if not calls:
        return Outcome("fail", "开启联网后，对话没有调用联网搜索工具。请运维查看后端服务日志。", "工具调用")  # noqa: RUF001
    if "" not in c.answer_text(events):
        return Outcome(
            "fail",
            "调用了联网搜索，但答案里没有引用网页来源。",  # noqa: RUF001
            "引用来源",
        )
    return None


# ---- WS-032: projects -------------------------------------------------------------


async def project_action(bot, action: dict) -> None:
    from bisheng.chat_session.domain.schemas.projects import PROJECT_ACTION_ADAPTER
    from bisheng.chat_session.domain.services.project_service import ChatProjectService

    await ChatProjectService.execute(ChatProjectService.actor(bot), PROJECT_ACTION_ADAPTER.validate_python(action))


async def project_chat_ids(bot, project_id: str) -> set[str]:
    """Conversations of a project; also loads the sidebar snapshot as the page does."""
    from bisheng.chat_session.domain.services.project_service import ChatProjectService

    actor = ChatProjectService.actor(bot)
    await ChatProjectService.snapshot(actor)
    page = await ChatProjectService.conversations(actor, project_id=project_id)
    return {row["chat_id"] for row in page["data"]}


@check("WS-032", tier="smoke", needs=("WS-011",), timeout=CHAT_TIMEOUT + 60)
async def ws_032_project(ctx):
    from uuid import uuid4

    project_id = str(uuid4())
    await project_action(ctx.bot, {"operation": "create", "project_id": project_id, "name": ctx.prefix[:30]})

    async def remove() -> None:
        await project_action(ctx.bot, {"operation": "delete", "project_id": project_id})

    ctx.register_cleanup("project", ctx.prefix, remove)
    try:
        conversation_id, _events = await chat_once(ctx, f"{ctx.prefix} 请只回复 OK", project_id=project_id)
    except c.CheckFailed as e:
        return e.outcome()
    if conversation_id not in await project_chat_ids(ctx.bot, project_id):
        return Outcome("fail", "在项目里新建的会话, 没有出现在项目的会话列表中。", "项目会话")
    return None


# ---- WS-034: share link -------------------------------------------------------------


@asynccontextmanager
async def share_links():
    from bisheng.core.database import get_async_db_session
    from bisheng.share_link.domain.repositories.implementations.share_link_repository_impl import (
        ShareLinkRepositoryImpl,
    )
    from bisheng.share_link.domain.services.share_link_service import ShareLinkService

    async with get_async_db_session() as session:
        repo = ShareLinkRepositoryImpl(session)
        yield ShareLinkService(repo), repo


async def create_share_link(bot, conversation_id: str):
    from bisheng.share_link.api.schemas.share_link_schema import GenerateShareLinkRequest
    from bisheng.share_link.domain.models.share_link import ResourceTypeEnum

    async with share_links() as (service, _repo):
        return await service.generate_share_link(
            GenerateShareLinkRequest(resource_type=ResourceTypeEnum.WORKBENCH_CHAT, resource_id=conversation_id), bot
        )


async def open_share_link(token: str):
    """What a visitor without a login reads: the link by its token alone."""
    async with share_links() as (service, _repo):
        return await service.get_share_link_by_token(token)


async def deactivate_share_link(link_id: str) -> None:
    from bisheng.share_link.domain.models.share_link import ShareLinkStatusEnum

    async with share_links() as (_service, repo):
        row = await repo.find_by_id(link_id)
        if row is not None:
            row.status = ShareLinkStatusEnum.INACTIVE
            await repo.update(row)


@check("WS-034", tier="smoke", needs=("WS-011",))
async def ws_034_share_link(ctx):
    try:
        conversation_id = _shared_conversation(ctx)
    except c.CheckFailed as e:
        return e.outcome()
    link = await create_share_link(ctx.bot, conversation_id)

    async def deactivate() -> str:
        await deactivate_share_link(link.id)
        return "分享链接没有删除功能, 已设为失效"

    ctx.register_cleanup("share_link", link.share_token, deactivate)
    if (await open_share_link(link.share_token)).resource_id != conversation_id:
        return Outcome(
            "fail",
            "按分享链接读到的不是被分享的会话。",
            "打开分享链接",
        )
    return None
