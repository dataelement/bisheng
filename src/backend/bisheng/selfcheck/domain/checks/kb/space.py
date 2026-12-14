"""Knowledge space smoke checks: create, upload and parse, retrieve, chat, cite, reprocess, delete.

KB-009 creates ``selfcheck_<run_no>_space``; every later item works inside it, and deleting
the space removes its files, MinIO objects, Milvus/ES chunks and FGA tuples.
"""

import asyncio
import time
import zipfile
from io import BytesIO
from uuid import uuid4

from bisheng.selfcheck.domain.checks.kb import _support as s
from bisheng.selfcheck.domain.registry import Outcome, check

PARSE_TIMEOUT = 300
# txt/md/html/xlsx/csv/pptx/pdf; docx comes from KB-010.
FORMATS = ("txt", "md", "html", "xlsx", "csv", "pptx", "pdf")
EDIT_TOKEN = "selfcheckedit7q4m"
CHAT_QUERY = "验收口令是什么?"
OCR_FILES = ("sample_scan.pdf", "sample.png")


def _zip_named_docx() -> bytes:
    """A ZIP archive with no Word part: pandoc and LibreOffice both reject it.

    Random bytes are not enough: after pandoc fails, LibreOffice imports them as plain text and parsing succeeds.
    """
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("selfcheck.txt", "not a word document")
    return buf.getvalue()


def _space_id(ctx) -> int:
    return s.state(ctx)["space_id"]


async def _upload_sample(ctx, fmt: str, asset: str) -> int:
    file_id = await s.upload(ctx.bot, _space_id(ctx), f"{ctx.prefix}_{asset}", s.asset(asset))
    s.state(ctx)["files"][fmt] = file_id
    return file_id


def _parse_failures(rows: dict, names: dict[int, str]) -> list[str]:
    failures = []
    for fid, name in names.items():
        row = rows.get(fid)
        if row is None:
            failures.append(f"{name}: 上传后找不到文件记录")
        elif row.status != s.STATUS_SUCCESS:
            failures.append(s.file_reason(name, row))
    return failures


@check("KB-009", "smoke", timeout=60)
async def create_space(ctx):
    from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum

    bot = ctx.bot
    await s.safe_sweep(s.sweep_spaces, bot)
    name = f"{ctx.prefix}_space"
    async with s.space_service(bot) as svc:
        space = await svc.create_knowledge_space(
            name=name, description="系统自检临时数据, 自检结束自动删除", auth_type=AuthTypeEnum.PRIVATE
        )

    async def remove():
        await s.delete_space(bot, space.id)

    ctx.register_cleanup("knowledge_space", name, remove)
    s.state(ctx)["space_id"] = space.id
    async with s.space_service(bot) as svc:
        info = await svc.get_space_info(space.id)
    if info.id != space.id:
        return Outcome("fail", "知识空间创建后读不到")
    return None


@check("KB-010", "smoke", needs=("KB-009",), timeout=PARSE_TIMEOUT + 60)
async def upload_parse_retrieve(ctx):
    file_id = await _upload_sample(ctx, "docx", "sample.docx")
    rows = await s.wait_files([file_id], PARSE_TIMEOUT)
    if failures := _parse_failures(rows, {file_id: "docx"}):
        return Outcome("fail", failures[0], failed_step="等待解析")
    passphrase = s.token("docx")
    docs = await s.retrieve(ctx.bot, _space_id(ctx), passphrase)
    if not any(passphrase in doc.page_content for doc in docs):
        return Outcome("fail", f"样例文件解析成功，但用文件里的口令 {passphrase} 检索不到它。", failed_step="检索")  # noqa: RUF001
    _, total = await s.chunks(ctx.bot, _space_id(ctx), [file_id], passphrase)
    if not total:
        return Outcome(
            "fail",
            f"向量库能检索到口令 {passphrase}，但全文检索库（Elasticsearch）按关键词查不到。",  # noqa: RUF001
            failed_step="关键词查询",
        )
    return None


@check("KB-011", "smoke", needs=("KB-010",), timeout=PARSE_TIMEOUT + 120)
async def multi_format_parse(ctx):
    # One by one: uploads are quick, parsing then runs in parallel on the knowledge queue.
    ids = [await _upload_sample(ctx, fmt, f"sample.{fmt}") for fmt in FORMATS]
    names = dict(zip(ids, FORMATS, strict=True))
    rows = await s.wait_files(list(ids), PARSE_TIMEOUT)
    failures = _parse_failures(rows, names)
    for fid, fmt in names.items():
        if rows.get(fid) is not None and rows[fid].status == s.STATUS_SUCCESS:
            _, total = await s.chunks(ctx.bot, _space_id(ctx), [fid], s.token(fmt))
            if not total:
                failures.append(f"{fmt}: 解析成功，但分段内容里找不到样例口令 {s.token(fmt)}")  # noqa: RUF001
    if failures:
        return Outcome("fail", "; ".join(failures))
    return None


@check("KB-012", "smoke", needs=("KB-010",), timeout=PARSE_TIMEOUT + 60)
async def ocr_parse(ctx):
    from bisheng.selfcheck.domain.checks.kb.probes import file_worker_conf, inspect_workers, knowledge_conf

    conf = knowledge_conf()
    if not conf.image_parser_enabled:
        return Outcome(
            "disabled",
            f"没有配置能识别图片的文件解析服务（当前解析方式 loader_provider 是「{conf.loader_provider or '未设置'}」，"  # noqa: RUF001
            "对应的服务地址为空）。扫描件和图片识别不了文字。",  # noqa: RUF001
        )
    worker = file_worker_conf()
    if worker.ocr_queue_enabled:
        queues, _ = await inspect_workers()
        if not any(q.get("name") == worker.ocr_queue for rows in queues.values() for q in rows):
            return Outcome("fail", f"已开启单独的 OCR 队列 {worker.ocr_queue}，但没有后台进程在处理这个队列。")  # noqa: RUF001
    ids = [await _upload_sample(ctx, name, name) for name in OCR_FILES]
    names = dict(zip(ids, OCR_FILES, strict=True))
    rows = await s.wait_files(ids, PARSE_TIMEOUT)
    failures = _parse_failures(rows, names)
    for fid, name in names.items():
        if rows.get(fid) is not None and rows[fid].status == s.STATUS_SUCCESS:
            _, total = await s.chunks(ctx.bot, _space_id(ctx), [fid])
            if not total:
                failures.append(f"{name}: 解析成功，但没有识别出任何文字")  # noqa: RUF001
    if failures:
        return Outcome("fail", "; ".join(failures))
    return None


@check("KB-013", "smoke", needs=("KB-009",), timeout=120)
async def upload_preview(ctx):
    from starlette.datastructures import UploadFile

    from bisheng.knowledge.domain.schemas.processing_settings import PartialDocumentRule, ProcessingOverrides
    from bisheng.knowledge.domain.services.upload_preview_service import UploadPreviewService

    data = s.asset("sample.txt")
    space_id = _space_id(ctx)
    # Staged uploads have no delete API: the Redis receipt expires in 1 day, the tmp object in 7.
    async with s.space_service(ctx.bot) as svc:
        service = UploadPreviewService(svc)
        file = UploadFile(file=BytesIO(data), filename=f"{ctx.prefix}_preview.txt", size=len(data))
        staged = await service.stage(space_id, None, file)
        overrides = ProcessingOverrides(document=PartialDocumentRule(chunk_size=200, chunk_overlap=0))
        receipt, rule, preview_id = await service.start(space_id, staged["upload_id"], overrides)
        await service.parse(receipt, rule, preview_id)
        preview = service.preview(await service.read(space_id, staged["upload_id"]), preview_id)
    data = preview.get("data") or {}
    if preview.get("status") != "completed":
        return Outcome("fail", f"分段预览失败: {data.get('message') or data.get('code')}")
    if not data.get("chunks"):
        return Outcome("fail", "分段预览完成，但没有得到任何分段。")  # noqa: RUF001
    return None


@check("KB-014", "smoke", needs=("KB-010",), timeout=240)
async def retry_failed_file(ctx):
    space_id = _space_id(ctx)
    # Parsing must fail, which is what retry needs.
    file_id = await s.upload(ctx.bot, space_id, f"{ctx.prefix}_broken.docx", _zip_named_docx())
    row = (await s.wait_files([file_id], 120)).get(file_id)
    if row is None or row.status != s.STATUS_FAILED:
        state = s.STATUS_TEXT.get(row.status) if row else "不存在"
        return Outcome(
            "fail",
            f"自检上传了一个损坏的 docx 文件，它应当解析失败，实际状态是「{state}」。无法继续测试重试。",  # noqa: RUF001
            failed_step="制造失败文件",
        )
    before = row.update_time
    async with s.space_service(ctx.bot) as svc:
        await svc.retry_space_files(space_id, {"file_objs": [{"id": file_id}]})
    deadline = time.monotonic() + 60
    while True:
        row = (await s.wait_files([file_id], 0)).get(file_id)
        # Requeued (5/1), or already failed again after the retry ran.
        if row.status in (1, 5) or (row.status == s.STATUS_FAILED and row.update_time and row.update_time > before):
            return None
        if time.monotonic() >= deadline:
            return Outcome("fail", "点重试后 60 秒内，文件没有重新进入解析。", failed_step="重试")  # noqa: RUF001
        await asyncio.sleep(s.POLL_INTERVAL)


@check("KB-015", "smoke", needs=("KB-010", "KB-011"), timeout=60)
async def preview_and_download(ctx):
    files = s.state(ctx)["files"]
    failures = []
    async with s.space_service(ctx.bot) as svc:
        for fmt in ("docx", "pdf"):
            if fmt not in files:
                continue
            preview = await svc.get_file_preview(files[fmt], space_id=_space_id(ctx))
            download = await svc.get_file_download(files[fmt], space_id=_space_id(ctx))
            # The link is built only when the object exists in MinIO (get_file_share_url_with_empty).
            if not s.field(preview, "original_url"):
                failures.append(f"{fmt} 预览链接为空")
            if not s.field(download, "original_url"):
                failures.append(f"{fmt} 下载链接为空")
    if failures:
        return Outcome("fail", "、".join(failures) + "。文件存储（MinIO）里没有对应的文件，或读不到。")  # noqa: RUF001
    return None


@check("KB-016", "smoke", needs=("KB-010",), timeout=60)
async def edit_chunk(ctx):
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

    space_id, file_id = _space_id(ctx), s.state(ctx)["files"]["docx"]
    rows, total = await s.chunks(ctx.bot, space_id, [file_id])
    if not total:
        return Outcome("fail", "样例文件没有任何分段。", failed_step="查看切片")
    first = rows[0]
    # Keep the original text so the chat check still finds its passphrase.
    text = f"{first.text} 修改口令 {EDIT_TOKEN}"
    await asyncio.to_thread(
        KnowledgeService.update_knowledge_chunk,
        s.fake_request(),
        ctx.bot,
        space_id,
        file_id,
        first.metadata.chunk_index,
        text,
        first.metadata.bbox or "",
    )
    _, total = await s.chunks(ctx.bot, space_id, [file_id], EDIT_TOKEN)
    if not total:
        return Outcome("fail", "修改分段后，全文检索库（Elasticsearch）查不到新内容。", failed_step="全文检索库同步")  # noqa: RUF001
    docs = await s.retrieve(ctx.bot, space_id, EDIT_TOKEN)
    if not any(EDIT_TOKEN in doc.page_content for doc in docs):
        return Outcome("fail", "修改分段后，向量库（Milvus）检索不到新内容。", failed_step="向量库同步")  # noqa: RUF001
    return None


async def chat_model_id() -> int | None:
    from bisheng.llm.domain.services.llm import LLMService

    cfg = await LLMService.get_workbench_llm_candidates()
    model_id = cfg.chat_default_model_id or (cfg.models[0].id if cfg.models else None)
    return int(model_id) if model_id else None


@check("KB-017", "smoke", needs=("KB-010",), timeout=120)
async def space_chat(ctx):
    model_id = await chat_model_id()
    if model_id is None:
        return Outcome("fail", "「模型 → 系统模型设置 → 用户可选模型」里没有可用的对话模型，知识空间问答用不了。")  # noqa: RUF001
    bot, space_id = ctx.bot, _space_id(ctx)
    async with s.chat_service(bot) as svc:
        session = await svc.create_chat_folder_session(space_id, 0)
    chat_id = session.chat_id

    async def remove():
        async with s.chat_service(bot) as svc:
            await svc.delete_chat_folder_history(space_id, 0, chat_id)
            await svc.delete_chat_folder_session(space_id, 0, chat_id)

    ctx.register_cleanup("knowledge_chat", chat_id, remove)
    answer, citations = "", []
    async with s.chat_service(bot) as svc:
        async for event in svc.chat_folder(space_id, 0, chat_id, CHAT_QUERY, model_id):
            if event.type == "end":
                answer = (event.message or {}).get("content") or answer
                citations = event.citations or []
            elif event.type == "stream":
                answer += (event.message or {}).get("content") or ""
    s.state(ctx)["citations"] = [c.citationId for c in citations]
    if not s.TOKEN_RE.search(answer):
        return Outcome("fail", f"回答里没有出现样例文件中的口令。模型的回答: {answer[:200]}")
    return None


# CitationUnresolvedReason -> text.
_CITATION_REASONS = {"expired": "引用信息已过期或原文已不存在", "forbidden": "自检账号没有权限查看原文"}


@check("KB-018", "smoke", needs=("KB-017",), timeout=30)
async def citation_resolve(ctx):
    from bisheng.citation.domain.repositories.implementations.message_citation_repository_impl import (
        MessageCitationRepositoryImpl,
    )
    from bisheng.citation.domain.services.citation_resolve_service import CitationResolveService
    from bisheng.core.database import get_async_db_session

    ids = s.state(ctx).get("citations") or []
    if not ids:
        return Outcome("pass", "模型这次回答没有带引用角标，这次没有核对引用能否定位到原文。")  # noqa: RUF001
    async with get_async_db_session() as session:
        resp = await CitationResolveService(MessageCitationRepositoryImpl(session)).resolve_citations_with_reasons(
            ids, ctx.bot, None
        )
    if not resp.items:
        found = {str(getattr(u.reason, "value", u.reason)) for u in resp.unresolved or []}
        reasons = "；".join(_CITATION_REASONS.get(r, r) for r in sorted(found))  # noqa: RUF001
        return Outcome("fail", f"回答带了 {len(ids)} 个引用，一个也定位不到原文: {reasons or '没有返回原因'}。")  # noqa: RUF001
    if not any(item.sourcePayload for item in resp.items):
        return Outcome("fail", "引用定位到了来源，但没有返回原文片段。")  # noqa: RUF001
    return None


@check("KB-022", "smoke", needs=("KB-010",), timeout=PARSE_TIMEOUT + 60)
async def ofd_parse(ctx):
    file_id = await _upload_sample(ctx, "ofd", "sample.ofd")
    rows = await s.wait_files([file_id], PARSE_TIMEOUT)
    if failures := _parse_failures(rows, {file_id: "ofd"}):
        return Outcome("fail", failures[0])
    _, total = await s.chunks(ctx.bot, _space_id(ctx), [file_id])
    if not total:
        return Outcome("fail", "OFD 文件解析成功，但没有得到任何分段。")  # noqa: RUF001
    return None


@check("KB-024", "smoke", needs=("KB-010",), timeout=PARSE_TIMEOUT + 60)
async def reprocess_job(ctx):
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.application.knowledge_processing_commands import KnowledgeProcessingCommands
    from bisheng.knowledge.domain.repositories.implementations.knowledge_document_version_repository_impl import (
        KnowledgeDocumentVersionRepositoryImpl,
    )
    from bisheng.knowledge.domain.schemas.processing_job import ProcessingCreateRequest, ProcessingPrecheckRequest

    space_id, file_id = _space_id(ctx), s.state(ctx)["files"]["docx"]
    async with get_async_db_session() as session:
        version = await KnowledgeDocumentVersionRepositoryImpl(session).find_by_knowledge_file_id(file_id)
    if version is None:
        return Outcome("fail", "样例文件没有版本记录，无法发起重新处理。", failed_step="读取文件版本")  # noqa: RUF001
    commands = KnowledgeProcessingCommands()
    plan = await commands.aprecheck(
        space_id,
        ProcessingPrecheckRequest(
            kind="file_resplit",
            targets=[{"file_id": file_id, "version_id": version.id, "document_id": version.document_id}],
            parameters={"overrides": {"document": {"chunk_size": 300}}},
        ),
        identity=ctx.bot,
    )
    if not s.field(plan, "can_execute"):
        return Outcome("fail", f"重新处理前的检查没有通过: {_precheck_text(plan)}。", failed_step="预检")
    accepted = await commands.aconfirm(
        space_id,
        ProcessingCreateRequest(
            idempotency_key=uuid4().hex,
            confirmation_id=s.field(plan, "confirmation_id"),
            plan_digest=s.field(plan, "plan_digest"),
        ),
        identity=ctx.bot,
    )
    job_id = s.field(accepted, "job_id")
    # Job rows have no delete API; deleting the space marks unfinished ones obsolete.
    ctx.register_cleanup("processing_job", job_id, _keep_job)
    deadline = time.monotonic() + PARSE_TIMEOUT
    while True:
        async with get_async_db_session() as session:
            job = await commands.service.aget(session, space_id, job_id, identity=ctx.bot)
        job_state = s.field(job, "state")
        if job_state in ("succeeded", "partial_failed", "failed", "obsolete"):
            break
        if time.monotonic() >= deadline:
            return Outcome(
                "fail",
                f"重新处理 {PARSE_TIMEOUT} 秒内没有完成，任务状态是「{_job_state(job_state)}」。",  # noqa: RUF001
                failed_step="等待作业",
            )
        await asyncio.sleep(s.POLL_INTERVAL)
    if job_state != "succeeded" or s.field(job, "failed_count"):
        failed = s.field(job, "failed_count")
        detail = _job_failure_text(s.field(job, "failure_reason"), s.field(job, "error_code"))
        return Outcome(
            "fail",
            f"重新处理结束，状态是「{_job_state(job_state)}」，失败 {failed} 项，{detail}。",  # noqa: RUF001
        )
    return None


_JOB_STATES = {
    "accepted": "已接受",
    "running": "处理中",
    "succeeded": "成功",
    "partial_failed": "部分失败",
    "failed": "失败",
    "obsolete": "已作废",
}


# processing_diagnostics.REASONS a file job can report -> text.
_JOB_FAILURES = {
    "file_changed": "处理期间文件被改动了",
    "schema_changed": "处理期间元数据字段被改动了",
    "model_changed": "处理期间知识空间的向量模型被更换了",
    "model_unavailable": "知识空间的向量模型不可用",
    "permission_projection_not_ready": "权限数据还没有同步完成",
    "index_not_ready": "向量库或全文检索库里的索引还没有准备好",
    "file_unavailable": "文件不可用",
    "resource_deleted": "文件或知识空间已被删除",
    "all_files_failed": "所有文件都处理失败",
}


def _job_failure_text(reason, error_code) -> str:
    if reason:
        return f"原因: {_JOB_FAILURES.get(reason, reason)}"
    return f"没有返回具体原因（错误码 {error_code}）" if error_code else "没有返回原因"  # noqa: RUF001


def _precheck_text(plan) -> str:
    reasons = {s.field(item, "reason") for item in s.field(plan, "invalid_items") or []}
    texts = {"embedding_model_invalid": "知识空间的向量模型不存在或已失效"}
    return "；".join(texts.get(r, str(r)) for r in sorted(reasons, key=str)) or "没有可以处理的文件"  # noqa: RUF001


def _job_state(state) -> str:
    return _JOB_STATES.get(str(state), str(state))


async def _keep_job() -> str:
    return "重新处理的任务记录不能删除，作为历史记录保留。相关文件已随知识空间删除。"  # noqa: RUF001
