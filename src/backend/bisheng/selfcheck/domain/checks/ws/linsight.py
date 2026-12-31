"""Deep research (Linsight): worker, sandbox, built-in skills, tasks end to end, files, skills.

WS-001, WS-003, WS-004 read state only. WS-015 to WS-020 and WS-027 act as the bot.
Deleting a conversation does not delete its deep-research versions or their files in
object storage (no product code does), so those stay under the bot and the report says so.
"""

import asyncio
import io
import os
import tempfile
import time
import uuid
import zipfile

from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.registry import Outcome, check

TASK_TIMEOUT = 600
STOP_TIMEOUT = 300
PARSE_TIMEOUT = 60
QUEUE_KEY_NAME = "queue"
HEARTBEAT_PATTERN = "linsight:node:heartbeat:*"
CODE_TOOL_KEY = "bisheng_code_interpreter"
EXECUTOR_TYPES = ("local", "container", "e2b")
VERSION_DONE = ("completed", "failed", "terminated", "sop_generation_failed")
NO_TASK_MODEL = "没有设置「深度研究默认模型」。请到「模型 → 系统模型设置 → 用户可选模型」选择。"
# Code executor ``type`` -> the option name on the code executor settings.
EXECUTOR_LABELS = {"local": "本地隔离运行", "container": "沙箱运行", "e2b": "E2B沙箱运行"}
SANDBOX_STATUS = {"unreachable": "连不上", "token_rejected": "访问令牌不对", "busy": "已满载"}
# Task version status -> plain words.
TASK_STATUS = {
    "failed": "执行失败",
    "sop_generation_failed": "生成执行计划失败",
    "terminated": "已终止",
    "in_progress": "还在执行",
    "not_started": "没有开始",
    "waiting_for_user_input": "在等用户回答问题",
}
# Attachment parsing status -> plain words.
PARSE_STATUS = {"failed": "解析失败", "unsupported": "文件类型不支持", "expired": "文件已过期", "running": "还在解析"}
NO_TASK_MENU = "默认角色没有「深度研究」菜单权限, 普通用户不能使用深度研究, 本项没有检查。"
TASK_LEFT = "深度研究的任务记录和产出文件不随会话删除, 保留在自检账号名下"
REPORT_SKILLS = {"bisheng-docx": ".docx", "bisheng-pptx": ".pptx", "html-report": ".html"}


# ---- adapters (tests replace these) -------------------------------------------


async def _redis():
    from bisheng.core.cache.redis_manager import get_redis_client

    return await get_redis_client()


async def queue_size() -> int:
    from bisheng.linsight.worker import LinsightQueue

    return int(await LinsightQueue(QUEUE_KEY_NAME, namespace="linsight", redis=await _redis()).qsize() or 0)


async def worker_heartbeats() -> list[str]:
    return list(await (await _redis()).akeys(HEARTBEAT_PATTERN) or [])


async def code_tool_type() -> str | None:
    """Executor type of the code interpreter tool, None when the tool does not exist."""
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
    from bisheng.tool.domain.services.executor import ToolExecutor

    tool = await GptsToolsDao.aget_tool_by_tool_key(tool_key=CODE_TOOL_KEY)
    if tool is None:
        return None
    tool_type = await GptsToolsDao.aget_one_tool_type(tool_type_id=tool.type)
    if tool_type is None:
        return ""
    return ToolExecutor.parse_preset_extra(tool, tool_type).get("type") or "local"


async def probe_sandbox() -> list[dict]:
    """``[{url, status}]`` for the effective (page over deployment) sandbox endpoints."""
    from bisheng.common.services.config_service import load_sandbox_conf
    from bisheng.tool.domain.services.sandbox_conf_service import SandboxConfService

    conf = load_sandbox_conf()
    if not conf.endpoints:
        return []
    return (await SandboxConfService.test(list(conf.endpoints), conf.token)).get("results") or []


async def builtin_skill_names() -> list[str]:
    from bisheng.linsight.domain.services.builtin_skill_seeder import discover_builtin_bundles

    return sorted(discover_builtin_bundles())


async def tenant_ids() -> list[int]:
    from bisheng.database.models.tenant import TenantDao

    return sorted(await TenantDao.aget_active_ids() or {1})


async def tenant_names(ids: list[int]) -> dict[int, str]:
    from bisheng.selfcheck.domain.checks.opn import _common

    return await _common.tenant_names(ids)


async def tenant_skill(tenant_id: int, name: str):
    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.linsight.domain.models.linsight_skill import LinsightSkillDao

    with tenant_execution_scope(tenant_id):
        return await LinsightSkillDao.get_by_name(name)


async def object_exists(key: str, bucket: str | None = None) -> bool:
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    return await (await get_minio_storage()).object_exists(bucket_name=bucket, object_name=key)


async def read_object(key: str) -> bytes:
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    return await (await get_minio_storage()).get_object(object_name=key) or b""


async def has_task_menu(bot) -> bool:
    from bisheng.workstation.domain.services.run_send import TASK_MODE_MENU

    return await c.has_menu(bot, TASK_MODE_MENU)


async def latest_version(conversation_id: str):
    from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersionDao

    versions = await LinsightSessionVersionDao.get_session_versions_by_session_id(conversation_id)
    return versions[0] if versions else None


async def stop_run(conversation_id: str) -> dict:
    from bisheng.workstation.domain.services.run_send import stop_conversation_run

    return await stop_conversation_run(conversation_id)


async def skill_ids(bot) -> dict[str, int]:
    """Name -> id of the skills the bot can pick (``GET /linsight/skill/candidates``)."""
    from bisheng.linsight.domain.services.personal_skill_service import PersonalSkillService

    return {row.name: row.id for row in await PersonalSkillService().list_candidates(bot.user_id)}


# ---- WS-001 / WS-003 / WS-004 ------------------------------------------------


@check("WS-001", tier="probe")
async def ws_001_worker_queue(ctx):
    beats = await worker_heartbeats()
    if beats:
        return None
    size = await queue_size()
    return Outcome(
        "fail",
        f"没有在线的深度研究后台进程，有 {size} 个深度研究任务在排队等待。",  # noqa: RUF001
        "后台进程在线",
    )


@check("WS-003", tier="probe")
async def ws_003_code_sandbox(ctx):
    kind = await code_tool_type()
    if kind is None:
        return Outcome(
            "fail",
            "工具列表里没有代码执行器。请运维重启后端服务，让它重新创建内置工具。",  # noqa: RUF001
        )
    if kind not in EXECUTOR_TYPES:
        return Outcome(
            "fail",
            f"代码执行器的执行方式「{kind}」无效。请到「构建 → 工具」的「代码执行器」里重新选择执行方式并保存。",
            "执行方式",
        )
    if kind != "container":
        # local runs on the worker host and e2b is a cloud service: no runner to reach.
        return Outcome("pass", f"代码执行器的执行方式是「{EXECUTOR_LABELS[kind]}」，不经过沙箱服务。")  # noqa: RUF001
    results = await probe_sandbox()
    if not results:
        return Outcome(
            "fail",
            "代码执行器的执行方式是「沙箱运行」，但没有填写沙箱服务地址。",  # noqa: RUF001
            "沙箱地址",
        )
    bad = [
        f"{r.get('url')} {SANDBOX_STATUS.get(r.get('status'), r.get('status'))}"
        for r in results
        if r.get("status") != "ok"
    ]
    if bad:
        return Outcome(
            "fail",
            "沙箱服务不可用: " + "；".join(bad) + "。",  # noqa: RUF001
            "沙箱连通",
        )
    return None


@check("WS-004", tier="probe")
async def ws_004_builtin_skills(ctx):
    names = await builtin_skill_names()
    problems = []
    ids = await tenant_ids()
    tenants = await tenant_names(ids)
    for tenant_id in ids:
        tenant = f"租户「{tenants[tenant_id]}」"
        for name in names:
            row = await tenant_skill(tenant_id, name)
            if row is None:
                problems.append(f"{tenant}没有安装 {name}")
            elif not row.enabled:
                problems.append(f"{tenant}的 {name} 已停用")
            elif not row.object_path or not await object_exists(row.object_path):
                problems.append(f"{tenant}的 {name} 技能包文件不在文件存储里")
    if problems:
        return Outcome(
            "fail",
            "内置技能没有装好: " + "；".join(problems[:10]) + "。",  # noqa: RUF001
        )
    return None


# ---- deep research tasks ------------------------------------------------------


async def _task_ready(ctx) -> str:
    """Model id for a task; raises CheckFailed when the bot cannot submit one."""
    _, model = await c.default_models()
    if not model:
        raise c.CheckFailed(NO_TASK_MODEL, "深度研究默认模型")
    if not await has_task_menu(ctx.bot):
        raise c.CheckFailed(NO_TASK_MENU, "菜单权限", status="disabled")
    return model


def _register_task_cleanup(ctx, conversation_id: str) -> None:
    async def remove() -> str:
        await c.delete_conversation(ctx.bot, conversation_id)
        return TASK_LEFT

    ctx.register_cleanup("task_conversation", conversation_id, remove)


async def run_task(ctx, text: str, timeout: float = TASK_TIMEOUT, **fields):
    """Submit a deep-research task as the bot and wait for it; return (conversation id, final version)."""
    model = await _task_ready(ctx)
    body = await c.send_message(ctx.bot, text, model, task_mode=True, **fields)
    conversation_id = body["conversation_id"]
    _register_task_cleanup(ctx, conversation_id)
    if body.get("disposition") != "started":
        raise c.CheckFailed(f"任务提交后没有开始: {c.disposition_text(body.get('disposition'))}。", "提交任务")

    async def answer_questions(event: dict) -> None:
        # The bot has no one to ask; tell the task to go on with its own defaults.
        if event.get("type") == "ask_user":
            await c.send_message(ctx.bot, "按默认继续", model, conversationId=conversation_id, task_mode=True)

    try:
        events = await c.follow_run(conversation_id, timeout, on_event=answer_questions)
    except TimeoutError as e:
        raise c.CheckFailed(
            f"深度研究任务没有按时完成: {e}。",
            "等待完成",
        ) from None
    version = await latest_version(conversation_id)
    if version is None:
        raise c.CheckFailed("任务结束了，但找不到任务记录。请运维查看深度研究后台进程的日志。", "任务记录")  # noqa: RUF001
    status = getattr(version.status, "value", version.status)
    if status != "completed":
        error = (version.output_result or {}).get("error_message") or c.failure_of(events) or ""
        raise c.CheckFailed(
            f"深度研究任务{TASK_STATUS.get(status, f'状态是「{status}」')}: {c.first_line(error) or '没有返回原因'}",
            "任务结果",
        )
    return conversation_id, version


def final_files(version) -> list[dict]:
    return list((version.output_result or {}).get("final_files") or [])


@check("WS-015", tier="smoke", needs=("WS-001", "WS-003", "WS-004"), timeout=TASK_TIMEOUT + 60)
async def ws_015_task_end_to_end(ctx):
    try:
        conversation_id, version = await run_task(
            ctx, f"{ctx.prefix} 用 python 计算 1 到 100 的和, 并把结果写成一份 markdown 报告"
        )
    except c.CheckFailed as e:
        return e.outcome()
    files = final_files(version)
    if not files:
        return Outcome("fail", "任务完成了，但没有交付文件。", "交付文件")  # noqa: RUF001
    texts = [(version.output_result or {}).get("answer") or ""]
    for item in files:
        if item.get("file_name", "").endswith(".md"):
            texts.append((await read_object(item["file_url"])).decode("utf-8", "replace"))
    if not any("5050" in text for text in texts):
        return Outcome(
            "fail",
            "任务要求用代码算出 1 到 100 的和，但答案和报告里都没有正确结果 5050。",  # noqa: RUF001
            "答案",
        )
    c.shared(ctx)["task"] = {"conversation_id": conversation_id, "version_id": version.id, "files": files}
    return None


@check("WS-016", tier="smoke", needs=("WS-001",), timeout=STOP_TIMEOUT + 60)
async def ws_016_stop_task(ctx):
    try:
        model = await _task_ready(ctx)
    except c.CheckFailed as e:
        return e.outcome()
    body = await c.send_message(ctx.bot, f"{ctx.prefix} 写一份 3000 字的报告", model, task_mode=True)
    conversation_id = body["conversation_id"]
    _register_task_cleanup(ctx, conversation_id)
    try:
        # Any event but "queued" comes from the worker, so it took the task from the queue.
        await c.follow_run(conversation_id, STOP_TIMEOUT, until=lambda event: event.get("type") != "queued")
    except TimeoutError:
        return Outcome(
            "fail",
            f"{STOP_TIMEOUT} 秒内深度研究后台进程没有开始执行任务。请先看{c.prerequisite('WS-001')}一项的结果。",
            "等待开始",
        )
    result = await stop_run(conversation_id)
    if result.get("status") not in ("stopping", "stopped"):
        return Outcome("fail", f"发出停止请求后，返回的状态是「{result.get('status')}」，任务没有停止。", "停止")  # noqa: RUF001
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        version = await latest_version(conversation_id)
        if version is not None and getattr(version.status, "value", version.status) == "terminated":
            return None
        await asyncio.sleep(1)
    return Outcome(
        "fail",
        "发出停止请求后 30 秒内，任务没有变成已终止。",  # noqa: RUF001
        "等待终止",
    )


# ---- WS-017: upload and parse --------------------------------------------------


def _pdf_with(text: str) -> bytes:
    import fitz

    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


async def upload_and_parse(bot, filename: str, data: bytes) -> dict:
    """``upload-file`` then the parse its background task runs; return the cached parse result."""
    from starlette.datastructures import UploadFile

    from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl

    uploaded = await LinsightWorkbenchImpl.upload_file(UploadFile(io.BytesIO(data), filename=filename, size=len(data)))
    await LinsightWorkbenchImpl.parse_file(uploaded, bot.user_id)
    deadline = time.monotonic() + PARSE_TIMEOUT
    key = f"{LinsightWorkbenchImpl.FILE_INFO_REDIS_KEY_PREFIX}{uploaded['file_id']}"
    while True:
        cached = await (await _redis()).aget(key) or {}
        if cached.get("parsing_status") != "running" or time.monotonic() >= deadline:
            return {**uploaded, **cached}
        await asyncio.sleep(3)


async def remove_upload(result: dict) -> None:
    from bisheng.core.storage.minio.minio_manager import get_minio_storage
    from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl

    minio = await get_minio_storage()
    file_id = result["file_id"]
    ext = os.path.splitext(result.get("original_filename") or "")[1].lower()
    for key in {result.get("markdown_file_path"), f"{file_id}.md", f"{file_id}{ext}", f"{file_id}_original{ext}"}:
        if key:
            await minio.remove_object(bucket_name=minio.tmp_bucket, object_name=key)
    await (await _redis()).adelete(f"{LinsightWorkbenchImpl.FILE_INFO_REDIS_KEY_PREFIX}{file_id}")
    if result.get("file_path") and os.path.exists(result["file_path"]):
        os.remove(result["file_path"])


@check("WS-017", tier="smoke", timeout=PARSE_TIMEOUT + 60)
async def ws_017_task_file_parse(ctx):
    name = f"{ctx.prefix}.pdf"
    result = await upload_and_parse(ctx.bot, name, _pdf_with(f"{ctx.prefix} SELFCHECK"))

    async def remove() -> None:
        await remove_upload(result)

    ctx.register_cleanup("task_upload", name, remove)
    status = result.get("parsing_status")
    if status != "completed":
        return Outcome(
            "fail",
            f"深度研究附件没有解析成功: {PARSE_STATUS.get(status, f'状态是「{status}」')}。"
            f"{c.first_line(result.get('error_message'))}",
            "文件解析",
        )
    return None


# ---- WS-018 / WS-019 / WS-020: deliverables ------------------------------------


def _is_zip(data: bytes) -> bool:
    return zipfile.is_zipfile(io.BytesIO(data))


@check("WS-018", tier="smoke", needs=("WS-015", "WS-004", "WS-003"), timeout=3 * TASK_TIMEOUT + 120)
async def ws_018_skill_reports(ctx):
    ids = await skill_ids(ctx.bot)
    missing = [name for name in REPORT_SKILLS if name not in ids]
    if missing:
        return Outcome(
            "fail",
            f"自检账号看不到内置技能 {'、'.join(missing)}。请先处理{c.prerequisite('WS-004')}一项。",
            "技能列表",
        )
    problems = []
    for skill, ext in REPORT_SKILLS.items():
        try:
            _conversation_id, version = await run_task(
                ctx,
                f"{ctx.prefix} 用 {skill} 技能做一份只有一页的{ext[1:]}文件, 标题写「系统自检」",
                skill_ids=[ids[skill]],
            )
        except c.CheckFailed as e:
            if e.status != "fail":
                return e.outcome()
            problems.append(f"{skill}: {e.reason}")
            continue
        item = next((f for f in final_files(version) if f.get("file_name", "").lower().endswith(ext)), None)
        if item is None:
            problems.append(f"{skill}: 任务完成了，但没有 {ext} 交付文件")  # noqa: RUF001
            continue
        data = await read_object(item["file_url"])
        if (ext == ".html" and not data.strip()) or (ext != ".html" and not _is_zip(data)):
            problems.append(f"{skill}: 交付的 {ext} 文件内容无效")
        elif ext == ".pptx":
            c.shared(ctx)["deck"] = data
    if problems:
        return Outcome(
            "fail",
            "；".join(problems) + "。",  # noqa: RUF001
        )
    return None


async def md_to_pdf(md: str) -> bytes:
    from bisheng.common.utils.markdown_cmpnt.md_to_pdf import md_to_pdf_bytes

    return await asyncio.to_thread(md_to_pdf_bytes, md)


async def md_to_docx(md: str) -> bytes:
    from bisheng.common.utils.markdown_cmpnt.md_to_docx.markdocx import MarkDocx

    data, _title = await asyncio.to_thread(MarkDocx(), md)
    return data


@check("WS-019", tier="smoke", needs=("WS-015",), timeout=120)
async def ws_019_md_export(ctx):
    task = c.shared(ctx).get("task")
    if not task:
        return Outcome("fail", f"{c.prerequisite('WS-015')}一项没有留下任务结果，本项无法检查。", "准备")  # noqa: RUF001
    item = next((f for f in task["files"] if f.get("file_name", "").endswith(".md")), None)
    if item is None:
        return Outcome(
            "fail",
            f"{c.prerequisite('WS-015')}的任务没有产出 Markdown 文件，无法测试导出。",  # noqa: RUF001
            "准备",
        )
    md = (await read_object(item["file_url"])).decode("utf-8", "replace")
    try:
        pdf = await md_to_pdf(md)
    except Exception as e:
        pdf, pdf_error = b"", str(e) or type(e).__name__
    else:
        pdf_error = ""
    if not pdf.startswith(b"%PDF"):
        return Outcome(
            "fail",
            f"Markdown 导出 PDF 失败: {c.first_line(pdf_error) or '生成的不是有效的 PDF 文件'}",
            "导出 PDF",
        )
    if not (await md_to_docx(md)).startswith(b"PK"):
        return Outcome(
            "fail",
            "Markdown 导出 Word 失败，生成的不是有效的 docx 文件。请运维查看后端服务日志。",  # noqa: RUF001
            "导出 Word",
        )
    return None


def _one_slide_pptx() -> bytes:
    from pptx import Presentation

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[0])
    slide.shapes.title.text = "SELFCHECK"
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


async def pptx_to_pdf(data: bytes) -> bytes:
    from bisheng.knowledge.rag.pipeline.loader.utils.libreoffice_converter import convert_ppt_to_pdf

    with tempfile.TemporaryDirectory(prefix="selfcheck_") as work:
        source = os.path.join(work, f"{uuid.uuid4().hex}.pptx")
        with open(source, "wb") as f:
            f.write(data)
        output = await asyncio.to_thread(convert_ppt_to_pdf, source, work)
        if not output or not os.path.exists(output):
            return b""
        with open(output, "rb") as f:
            return f.read()


@check("WS-020", tier="smoke", timeout=420)
async def ws_020_pptx_preview(ctx):
    # The deck WS-018 produced when it ran, else a one-slide deck made here.
    deck = c.shared(ctx).get("deck") or _one_slide_pptx()
    if not (await pptx_to_pdf(deck)).startswith(b"%PDF"):
        return Outcome(
            "fail",
            "PPT 转 PDF 失败，PPT 交付物无法在线预览。",  # noqa: RUF001
            "PPT 转 PDF",
        )
    return None


# ---- WS-027: personal skill -----------------------------------------------------


def _skill_name(ctx) -> str:
    # Skill names allow only lowercase letters, digits and hyphens.
    return ctx.prefix.replace("_", "-").lower()


async def personal_skills(bot) -> list:
    from bisheng.linsight.domain.services.personal_skill_service import PersonalSkillService

    return list((await PersonalSkillService().list_center(bot.user_id, tab="personal")).personal)


async def delete_personal_skill(bot, skill_id: int) -> None:
    from bisheng.linsight.domain.services.personal_skill_service import PersonalSkillService

    await PersonalSkillService().delete(user_id=bot.user_id, skill_id=skill_id)


async def upload_personal_skill(bot, filename: str, data: bytes):
    """``GET /personal/usage``, ``POST /personal/check`` then ``POST /personal``; returns the skill row."""
    from bisheng.linsight.domain.services.personal_skill_service import PersonalSkillService

    service = PersonalSkillService()
    await service.usage(bot.user_id)
    await service.inspect_upload(user_id=bot.user_id, filename=filename, data=data, content_type="application/zip")
    return await service.create(
        user_id=bot.user_id, filename=filename, data=data, import_id=uuid.uuid4().hex, content_type="application/zip"
    )


@check("WS-027", tier="smoke")
async def ws_027_personal_skill(ctx):
    from bisheng.role.domain.menu import UPLOAD

    if not await c.has_menu(ctx.bot, UPLOAD):
        return Outcome("disabled", "默认角色未开启「上传个人技能」。本项未执行。")
    name = _skill_name(ctx)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(
            f"{name}/SKILL.md", f"---\nname: {name}\ndescription: system self-check {ctx.prefix}\n---\nSELFCHECK\n"
        )
    skill = await upload_personal_skill(ctx.bot, f"{name}.zip", archive.getvalue())

    async def remove() -> None:
        await delete_personal_skill(ctx.bot, skill.id)

    ctx.register_cleanup("personal_skill", name, remove)
    if skill.id not in {row.id for row in await personal_skills(ctx.bot)}:
        return Outcome("fail", "个人技能保存后, 在技能中心的「个人」页看不到它。", "技能中心")
    await delete_personal_skill(ctx.bot, skill.id)
    if skill.id in {row.id for row in await personal_skills(ctx.bot)}:
        return Outcome("fail", "删除个人技能后, 它仍在技能中心里。", "删除")
    return None
