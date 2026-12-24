"""QA knowledge base smoke checks: create (KB-019), add and search (KB-020), Excel import (KB-021).

KB-019 creates ``selfcheck_<run_no>_qa``; deleting it removes its QA rows, Milvus collection,
ES index and MinIO files.
"""

import asyncio
import time
from io import BytesIO
from uuid import uuid4

from bisheng.selfcheck.domain.checks.kb import _support as s
from bisheng.selfcheck.domain.registry import Outcome, check

QA_TOKEN = "selfcheckqa7q4m"
IMPORT_TOKENS = ("selfcheckimporta7q4m", "selfcheckimportb7q4m")
IMPORT_TIMEOUT = 120
QA_ENABLED, QA_FAILED = 1, 3


def _qa_kb_id(ctx) -> int:
    return s.state(ctx)["qa_kb_id"]


@check("KB-019", "smoke", timeout=60)
async def create_qa_knowledge(ctx):
    from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
    from bisheng.knowledge.domain.models.knowledge import KnowledgeCreate
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
    from bisheng.selfcheck.domain.checks.kb.probes import knowledge_llm

    bot = ctx.bot
    await s.safe_sweep(s.sweep_qa, bot)
    cfg = await knowledge_llm(("embedding_model_id",))
    if not cfg.embedding_model_id:
        return Outcome("fail", "「模型 → 系统模型设置 → 知识模型」里没有选择默认 embedding 模型，无法创建 QA 知识库。")  # noqa: RUF001
    name = f"{ctx.prefix}_qa"
    # Same scope as POST /knowledge/create.
    with tenant_execution_scope(bot.tenant_id), strict_tenant_filter():
        kb = await KnowledgeService.acreate_knowledge(
            s.fake_request(),
            bot,
            KnowledgeCreate(name=name, type=1, model=str(cfg.embedding_model_id), description="系统自检临时数据"),
        )

    async def remove():
        await s.delete_legacy_knowledge(bot, kb.id)

    ctx.register_cleanup("qa_knowledge", name, remove)
    s.state(ctx)["qa_kb_id"] = kb.id
    return None


async def search_qa(bot, kb, question: str) -> list:
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag

    store = await KnowledgeRag.init_knowledge_milvus_vectorstore(bot.user_id, knowledge=kb, login_user=bot)
    return await asyncio.to_thread(store.similarity_search, question, k=3)


@check("KB-020", "smoke", needs=("KB-019",), timeout=90)
async def add_and_search_qa(ctx):
    from bisheng.api.services.knowledge_imp import add_qa
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
    from bisheng.knowledge.domain.models.knowledge_file import QAKnowledgeUpsert

    kb = await KnowledgeDao.aquery_by_id(_qa_kb_id(ctx))
    question = f"系统自检问题 {QA_TOKEN}"
    # add_qa embeds into Milvus/ES before returning; a failure is stored as status 3 with remark.
    saved = await asyncio.to_thread(
        add_qa,
        kb,
        QAKnowledgeUpsert(
            knowledge_id=kb.id, questions=[question], answers=["系统自检答案"], user_id=ctx.bot.user_id, source=1
        ),
    )
    if saved.status != QA_ENABLED:
        return Outcome("fail", f"问答对写入向量库失败: {(saved.remark or '')[:300]}", failed_step="写入向量库")
    docs = await search_qa(ctx.bot, kb, question)
    if not any(str(doc.metadata.get("file_id")) == str(saved.id) or QA_TOKEN in doc.page_content for doc in docs):
        return Outcome("fail", "问答对写入成功，但在向量库里检索不到这条问题。", failed_step="检索")  # noqa: RUF001
    return None


def _template_xlsx() -> bytes:
    """Same columns as GET /knowledge/qa/export/template, with two rows filled in."""
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Question", "Answer", "Similar question 1", "Similar question 2"])
    for passphrase in IMPORT_TOKENS:
        sheet.append([f"系统自检导入问题 {passphrase}", "系统自检导入答案", None, None])
    out = BytesIO()
    book.save(out)
    return out.getvalue()


async def stage_qa_file(bot, file_name: str, data: bytes) -> tuple[str, str]:
    """What POST /knowledge/upload does for QA import: tmp object + preview ref (knowledge_id=0)."""
    from bisheng.core.storage.minio.minio_manager import get_minio_storage
    from bisheng.knowledge.domain.services.preview_source_service import PreviewSourceService

    minio = await get_minio_storage()
    object_name = f"uploads/{bot.tenant_id}/{bot.user_id}/{uuid4().hex}.xlsx"
    await minio.put_object_tmp(object_name=object_name, file=data)
    file_path = str(await minio.get_share_link(object_name, minio.tmp_bucket, clear_host=False))
    await PreviewSourceService.bind_owned_object(bucket=minio.tmp_bucket, object_name=object_name, login_user=bot)
    ref = await PreviewSourceService.issue(
        user_id=bot.user_id, knowledge_id=0, object_name=object_name, file_path=file_path, file_name=file_name
    )
    return file_path, ref


@check("KB-021", "smoke", needs=("KB-019",), timeout=IMPORT_TIMEOUT + 60)
async def import_qa_excel(ctx):
    from bisheng.api.services import knowledge_imp
    from bisheng.knowledge.domain.models.knowledge_file import QAKnoweldgeDao, QAKnowledgeUpsert
    from bisheng.knowledge.domain.services.qa_import_service import QAImportService
    from bisheng.worker.knowledge.qa import insert_qa_celery

    bot, kb_id = ctx.bot, _qa_kb_id(ctx)
    file_path, ref = await stage_qa_file(bot, f"{ctx.prefix}_qa.xlsx", _template_xlsx())
    # The tmp object expires with the tmp bucket lifecycle (7 days); the QA rows go with the QA base.
    source = await QAImportService.source(login_user=bot, file_url=file_path, preview_upload_ref=ref)
    frame = await QAImportService.dataframe(source)
    if "Question" not in frame.columns or "Answer" not in frame.columns:
        return Outcome("fail", "从导入模板里读不出 Question 和 Answer 两列。", failed_step="读取 Excel")
    rows = [
        QAKnowledgeUpsert(
            user_id=bot.user_id,
            knowledge_id=kb_id,
            questions=[str(row["Question"])],
            answers=[str(row["Answer"])],
            source=4,
            status=2,
        )
        for row in frame.to_dict("records")
    ]
    # Same steps as POST /knowledge/qa/import: insert as processing, then embed on the Celery queue.
    inserted = await asyncio.to_thread(QAKnoweldgeDao.batch_insert_qa, rows)
    for one in inserted:
        insert_qa_celery.delay(one.id)
    ids = {one.id for one in inserted}
    if len(ids) != len(IMPORT_TOKENS):
        return Outcome("fail", f"Excel 有 {len(IMPORT_TOKENS)} 行，只导入了 {len(ids)} 条。", failed_step="导入")  # noqa: RUF001
    deadline = time.monotonic() + IMPORT_TIMEOUT
    while True:
        listed, _ = await knowledge_imp.list_qa_by_knowledge_id(kb_id, page_size=50, page_num=1)
        status = {qa.id: qa for qa in listed if qa.id in ids}
        failed = [qa for qa in status.values() if qa.status == QA_FAILED]
        if failed:
            return Outcome("fail", f"导入的问答对写入向量库失败: {(failed[0].remark or '')[:300]}")
        if len(status) == len(ids) and all(qa.status == QA_ENABLED for qa in status.values()):
            return None
        if time.monotonic() >= deadline:
            return Outcome("fail", f"导入的问答对 {IMPORT_TIMEOUT} 秒内没有处理完。")
        await asyncio.sleep(s.POLL_INTERVAL)
