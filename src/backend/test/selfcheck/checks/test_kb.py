"""F001 T017 / AC-27: knowledge base and file processing checks (KB-001 to KB-026).

Every service the checks reach is replaced with an in-memory fake through the helpers in
``checks/kb/_support.py`` and ``checks/kb/probes.py``, so the tests pin which path each
check takes, what it creates, and that every created object registers a cleanup.
"""

import itertools
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from bisheng.selfcheck.domain import registry
from bisheng.selfcheck.domain.checks.kb import _support as s
from bisheng.selfcheck.domain.checks.kb import dataset_mark, probes, qa, space
from bisheng.selfcheck.domain.services.cleanup import Cleanup
from bisheng.selfcheck.domain.services.run_executor import RunContext
from bisheng.worker import selfcheck as worker_selfcheck

RUN_NO = "20261210000000ab01"
PREFIX = f"selfcheck_{RUN_NO}"


class FakeCleanup:
    def __init__(self):
        self.entries = []

    def register(self, run_id, kind, ref, fn):
        self.entries.append((kind, ref, fn))

    def kinds(self):
        return [kind for kind, _, _ in self.entries]


@pytest.fixture
def ctx():
    s._RUNS.clear()
    bot = SimpleNamespace(user_id=7, tenant_id=1, user_name="selfcheck_bot")
    return RunContext(run_id=3, run_no=RUN_NO, bot=bot, cleanup=FakeCleanup())


async def run(check_id, ctx):
    return await registry.get_check(check_id).fn(ctx)


def status(outcome):
    return "pass" if outcome is None else outcome.status


def test_every_kb_item_is_registered_with_checklist_metadata():
    # KB-027/028 are page checks in bisheng/selfcheck/ui_checks, tested in test_ui_round1.py.
    ids = {spec.id for spec in registry.all_checks() if spec.id.startswith("KB-") and spec.tier != "ui"}
    assert ids == {f"KB-{n:03d}" for n in range(1, 27)}


def test_sample_files_ship_with_the_package():
    for name in ("docx", "txt", "md", "html", "xlsx", "csv", "pptx", "pdf", "ofd", "png"):
        assert len(s.asset(f"sample.{name}")) < 64 * 1024
    assert s.token("txt").encode() in s.asset("sample.txt")
    assert s.asset("sample_scan.pdf").startswith(b"%PDF")


# ---- knowledge space world ------------------------------------------------------


class SpaceWorld:
    def __init__(self):
        self.ids = itertools.count(100)
        self.files = {}
        self.status_by_ext = {}
        self.es = {s.token(fmt) for fmt in ("docx", *space.FORMATS)} | {space.EDIT_TOKEN}
        self.chunk_total = 1
        self.vector = [f"口令 {s.token('docx')} {space.EDIT_TOKEN}"]
        self.deleted = []
        self.retried = []
        self.retry_status = 5
        self.preview_url = "http://minio/x"
        self.chat_answer = f"口令是 {s.token('docx')}"
        self.citations = [SimpleNamespace(citationId="c1")]
        self.updated_chunks = []

    def add(self, name):
        fid = next(self.ids)
        ext = name.rsplit(".", 1)[-1]
        self.files[fid] = SimpleNamespace(
            id=fid,
            name=name,
            status=self.status_by_ext.get(ext, 2),
            remark="boom" if self.status_by_ext.get(ext, 2) != 2 else "",
            update_time=datetime(2026, 12, 10),
        )
        return fid


class FakeSpaceService:
    def __init__(self, world):
        self.w = world

    async def create_knowledge_space(self, name, description=None, auth_type=None):
        self.w.space_name = name
        return SimpleNamespace(id=55)

    async def get_space_info(self, space_id):
        return SimpleNamespace(id=space_id)

    async def delete_space(self, space_id):
        self.w.deleted.append(space_id)

    async def retry_space_files(self, space_id, req):
        self.w.retried.append(req)
        for obj in req["file_objs"]:
            row = self.w.files[obj["id"]]
            row.status = self.w.retry_status

    async def get_file_preview(self, file_id, space_id=None):
        return {"original_url": self.w.preview_url, "preview_url": ""}

    async def get_file_download(self, file_id, space_id=None):
        return {"original_url": self.w.preview_url}


class FakeChatService:
    def __init__(self, world):
        self.w = world

    async def create_chat_folder_session(self, space_id, folder_id):
        return SimpleNamespace(chat_id="chat-1")

    async def chat_folder(self, space_id, folder_id, chat_id, query, model_id):
        self.w.chat_model = model_id
        yield SimpleNamespace(type="stream", message={"content": "..."}, citations=None)
        yield SimpleNamespace(type="end", message={"content": self.w.chat_answer}, citations=self.w.citations)

    async def delete_chat_folder_history(self, space_id, folder_id, chat_id):
        self.w.deleted.append(chat_id)

    async def delete_chat_folder_session(self, space_id, folder_id, chat_id):
        self.w.deleted.append(f"session:{chat_id}")


@pytest.fixture
def world(monkeypatch):
    w = SpaceWorld()

    @asynccontextmanager
    async def space_service(bot):
        yield FakeSpaceService(w)

    @asynccontextmanager
    async def chat_service(bot):
        yield FakeChatService(w)

    async def upload(bot, space_id, name, data):
        assert space_id == 55 and name.startswith(PREFIX)
        return w.add(name)

    async def wait_files(file_ids, timeout, until=s.TERMINAL):
        return {fid: w.files[fid] for fid in file_ids if fid in w.files}

    async def chunks(bot, knowledge_id, file_ids=None, keyword=None):
        total = (1 if keyword in w.es else 0) if keyword else w.chunk_total
        row = SimpleNamespace(text="原文", metadata=SimpleNamespace(chunk_index=0, bbox=""))
        return [row] * total, total

    async def retrieve(bot, space_id, query):
        return [SimpleNamespace(page_content=text) for text in w.vector]

    async def no_sweep(fn, bot):
        w.swept = True

    monkeypatch.setattr(s, "space_service", space_service)
    monkeypatch.setattr(s, "chat_service", chat_service)
    monkeypatch.setattr(s, "upload", upload)
    monkeypatch.setattr(s, "wait_files", wait_files)
    monkeypatch.setattr(s, "chunks", chunks)
    monkeypatch.setattr(s, "retrieve", retrieve)
    monkeypatch.setattr(s, "safe_sweep", no_sweep)
    monkeypatch.setattr(s, "POLL_INTERVAL", 0)
    return w


async def _with_space(ctx, world):
    assert await run("KB-009", ctx) is None
    assert await run("KB-010", ctx) is None


async def test_kb009_creates_prefixed_private_space_and_registers_its_deletion(ctx, world):
    assert await run("KB-009", ctx) is None
    assert world.swept and world.space_name == f"{PREFIX}_space"
    kind, ref, remove = ctx.cleanup.entries[0]
    assert (kind, ref) == ("knowledge_space", f"{PREFIX}_space")
    await remove()
    assert world.deleted == [55]


async def test_kb010_passes_when_parsed_and_found_by_both_recalls(ctx, world):
    await _with_space(ctx, world)
    assert s.state(ctx)["files"]["docx"] in world.files


async def test_kb010_fails_with_the_parse_remark(ctx, world):
    world.status_by_ext["docx"] = 3
    await run("KB-009", ctx)
    outcome = await run("KB-010", ctx)
    assert outcome.status == "fail" and "解析失败" in outcome.reason and "boom" in outcome.reason


async def test_kb010_fails_when_vector_recall_misses_the_passphrase(ctx, world):
    world.vector = ["无关内容"]
    await run("KB-009", ctx)
    outcome = await run("KB-010", ctx)
    assert outcome.status == "fail" and outcome.failed_step == "检索"


async def test_kb010_fails_when_es_misses_the_passphrase(ctx, world):
    world.es.discard(s.token("docx"))
    await run("KB-009", ctx)
    outcome = await run("KB-010", ctx)
    assert outcome.failed_step == "关键词查询" and "全文检索库" in outcome.reason


async def test_kb011_reports_each_failed_format(ctx, world):
    await _with_space(ctx, world)
    assert await run("KB-011", ctx) is None
    world.status_by_ext["xlsx"] = 3
    world.es.discard(s.token("csv"))
    outcome = await run("KB-011", ctx)
    assert outcome.status == "fail" and "xlsx" in outcome.reason and "csv" in outcome.reason


@pytest.fixture
def ocr_conf(monkeypatch):
    conf = SimpleNamespace(image_parser_enabled=True, loader_provider="etl4lm")
    worker = SimpleNamespace(ocr_queue_enabled=False, ocr_queue="ocr_celery")
    queues = {"ocr@a": [{"name": "ocr_celery"}]}
    monkeypatch.setattr(probes, "knowledge_conf", lambda: conf)
    monkeypatch.setattr(probes, "file_worker_conf", lambda: worker)

    async def inspect_workers(timeout=5.0):
        return queues, {}

    monkeypatch.setattr(probes, "inspect_workers", inspect_workers)
    return SimpleNamespace(conf=conf, worker=worker, queues=queues)


async def test_kb012_disabled_without_a_parse_service(ctx, world, ocr_conf):
    ocr_conf.conf.image_parser_enabled = False
    await _with_space(ctx, world)
    outcome = await run("KB-012", ctx)
    assert outcome.status == "disabled" and "loader_provider" in outcome.reason


async def test_kb012_passes_and_fails_on_recognised_text(ctx, world, ocr_conf):
    await _with_space(ctx, world)
    assert await run("KB-012", ctx) is None
    world.chunk_total = 0
    outcome = await run("KB-012", ctx)
    assert outcome.status == "fail" and "没有识别出任何文字" in outcome.reason


async def test_kb012_fails_when_the_ocr_queue_has_no_worker(ctx, world, ocr_conf):
    ocr_conf.worker.ocr_queue_enabled = True
    ocr_conf.queues.clear()
    await _with_space(ctx, world)
    outcome = await run("KB-012", ctx)
    assert outcome.status == "fail" and "ocr_celery" in outcome.reason


async def test_kb013_upload_preview(ctx, world, monkeypatch):
    from bisheng.knowledge.domain.services import upload_preview_service

    result = {"status": "completed", "data": {"chunks": [{"text": "x"}]}}

    class FakePreview:
        def __init__(self, svc):
            pass

        async def stage(self, space_id, parent_id, file):
            assert file.filename.startswith(PREFIX)
            return {"upload_id": "u1"}

        async def start(self, space_id, upload_id, overrides):
            assert overrides.document.chunk_size == 200
            return {}, None, "p1"

        async def parse(self, receipt, rule, preview_id):
            pass

        async def read(self, space_id, upload_id):
            return {}

        @staticmethod
        def preview(receipt, preview_id):
            return result

    monkeypatch.setattr(upload_preview_service, "UploadPreviewService", FakePreview)
    await run("KB-009", ctx)
    assert await run("KB-013", ctx) is None
    result.update(status="error", data={"message": "no worker"})
    outcome = await run("KB-013", ctx)
    assert outcome.status == "fail" and "no worker" in outcome.reason


async def test_kb014_retry_requeues_the_failed_file(ctx, world):
    world.status_by_ext["docx"] = 3
    await run("KB-009", ctx)
    assert await run("KB-014", ctx) is None
    assert world.retried and world.retried[0]["file_objs"][0]["id"] in world.files


async def test_kb014_fails_when_retry_leaves_the_file_untouched(ctx, world, monkeypatch):
    world.status_by_ext["docx"] = 3
    world.retry_status = 3
    monkeypatch.setattr(space.time, "monotonic", iter(range(0, 10_000, 100)).__next__)
    await run("KB-009", ctx)
    outcome = await run("KB-014", ctx)
    assert outcome.status == "fail" and outcome.failed_step == "重试"


def test_kb014_broken_file_is_a_zip_without_a_word_part():
    # Random bytes parse as plain text through LibreOffice; a ZIP with no word/document.xml fails both converters.
    import zipfile
    from io import BytesIO

    names = zipfile.ZipFile(BytesIO(space._zip_named_docx())).namelist()
    assert names and "word/document.xml" not in names


async def test_kb014_fails_when_the_broken_file_parses(ctx, world):
    await run("KB-009", ctx)
    outcome = await run("KB-014", ctx)
    assert outcome.failed_step == "制造失败文件"


async def test_kb015_needs_preview_and_download_links(ctx, world):
    await _with_space(ctx, world)
    assert await run("KB-015", ctx) is None
    world.preview_url = ""
    outcome = await run("KB-015", ctx)
    assert outcome.status == "fail" and "下载链接为空" in outcome.reason


async def test_kb016_edits_the_first_chunk_and_checks_both_stores(ctx, world, monkeypatch):
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

    calls = []
    monkeypatch.setattr(KnowledgeService, "update_knowledge_chunk", lambda *a: calls.append(a))
    await _with_space(ctx, world)
    assert await run("KB-016", ctx) is None
    assert space.EDIT_TOKEN in calls[0][5] and "原文" in calls[0][5]
    world.vector = ["旧内容"]
    outcome = await run("KB-016", ctx)
    assert outcome.failed_step == "向量库同步"


@pytest.fixture
def chat_model(monkeypatch):
    holder = {"id": 9}

    async def model_id():
        return holder["id"]

    monkeypatch.setattr(space, "chat_model_id", model_id)
    return holder


async def test_kb017_chat_answers_with_the_passphrase_and_cleans_up(ctx, world, chat_model):
    await _with_space(ctx, world)
    assert await run("KB-017", ctx) is None
    assert s.state(ctx)["citations"] == ["c1"]
    kind, ref, remove = ctx.cleanup.entries[-1]
    assert (kind, ref) == ("knowledge_chat", "chat-1")
    await remove()
    assert "session:chat-1" in world.deleted


async def test_kb017_fails_without_a_model_or_passphrase(ctx, world, chat_model):
    await _with_space(ctx, world)
    world.chat_answer = "不知道"
    assert (await run("KB-017", ctx)).status == "fail"
    chat_model["id"] = None
    outcome = await run("KB-017", ctx)
    assert outcome.status == "fail" and "对话模型" in outcome.reason


@pytest.fixture
def citations(monkeypatch):
    from bisheng.citation.domain.services import citation_resolve_service
    from bisheng.core import database

    resp = SimpleNamespace(items=[SimpleNamespace(sourcePayload={"snippet": "x"})], unresolved=[])

    class FakeResolve:
        def __init__(self, repo):
            pass

        async def resolve_citations_with_reasons(self, ids, user, share):
            return resp

    @asynccontextmanager
    async def session():
        yield None

    monkeypatch.setattr(citation_resolve_service, "CitationResolveService", FakeResolve)
    monkeypatch.setattr(database, "get_async_db_session", session)
    return resp


async def test_kb018_resolves_citations(ctx, citations):
    from bisheng.citation.domain.schemas.citation_schema import UnresolvedCitationSchema

    s.state(ctx)["citations"] = ["c1"]
    assert await run("KB-018", ctx) is None
    citations.items = []
    citations.unresolved = [UnresolvedCitationSchema(citationId="c1", reason="expired")]
    outcome = await run("KB-018", ctx)
    assert outcome.status == "fail" and "已过期" in outcome.reason and "expired" not in outcome.reason


async def test_kb018_does_not_fail_when_the_model_cited_nothing(ctx, citations):
    outcome = await run("KB-018", ctx)
    assert outcome.status == "pass" and "没有带引用" in outcome.reason


async def test_kb022_ofd(ctx, world):
    await _with_space(ctx, world)
    assert await run("KB-022", ctx) is None
    world.status_by_ext["ofd"] = 3
    assert (await run("KB-022", ctx)).status == "fail"


@pytest.fixture
def processing(monkeypatch):
    from bisheng.core import database
    from bisheng.knowledge.application import knowledge_processing_commands
    from bisheng.knowledge.domain.repositories.implementations import knowledge_document_version_repository_impl

    state = {"plan": {"can_execute": True, "confirmation_id": "c", "plan_digest": "d" * 64}, "jobs": []}

    class FakeVersions:
        def __init__(self, session):
            pass

        async def find_by_knowledge_file_id(self, file_id):
            return SimpleNamespace(id=1, document_id=2)

    class FakeService:
        async def aget(self, session, space_id, job_id, identity):
            return state["jobs"].pop(0)

    class FakeCommands:
        service = FakeService()

        async def aprecheck(self, space_id, request, identity):
            state["precheck"] = request
            return state["plan"]

        async def aconfirm(self, space_id, request, identity):
            return {"job_id": "job-1"}

    @asynccontextmanager
    async def session():
        yield None

    monkeypatch.setattr(database, "get_async_db_session", session)
    monkeypatch.setattr(knowledge_processing_commands, "KnowledgeProcessingCommands", FakeCommands)
    monkeypatch.setattr(
        knowledge_document_version_repository_impl, "KnowledgeDocumentVersionRepositoryImpl", FakeVersions
    )
    return state


async def test_kb024_reprocess_job_succeeds_and_keeps_the_job_row(ctx, world, processing):
    processing["jobs"] = [{"state": "running"}, {"state": "succeeded", "failed_count": 0}]
    await _with_space(ctx, world)
    assert await run("KB-024", ctx) is None
    assert processing["precheck"].kind == "file_resplit"
    kind, ref, keep = ctx.cleanup.entries[-1]
    assert (kind, ref) == ("processing_job", "job-1") and await keep()


async def test_kb024_fails_on_failed_items_or_precheck(ctx, world, processing):
    processing["jobs"] = [{"state": "partial_failed", "failed_count": 1}]
    await _with_space(ctx, world)
    assert (await run("KB-024", ctx)).status == "fail"
    processing["jobs"] = [{"state": "failed", "failed_count": 1, "failure_reason": "model_unavailable"}]
    assert "向量模型不可用" in (await run("KB-024", ctx)).reason
    processing["jobs"] = [{"state": "failed", "failed_count": 1, "error_code": 10900}]
    assert "错误码 10900" in (await run("KB-024", ctx)).reason
    processing["plan"] = {"can_execute": False, "invalid_items": [{"reason": "embedding_model_invalid"}]}
    outcome = await run("KB-024", ctx)
    assert outcome.failed_step == "预检" and "已失效" in outcome.reason


# ---- QA knowledge base ---------------------------------------------------------


@pytest.fixture
def knowledge_llm(monkeypatch):
    cfg = SimpleNamespace(
        embedding_model_id=1,
        asr_model_id=2,
        extract_title_model_id=3,
        qa_similar_model_id=4,
        abstract_enabled=False,
        auto_tag_enabled=False,
    )

    async def fake(slots):
        return cfg

    monkeypatch.setattr(probes, "knowledge_llm", fake)
    return cfg


async def test_kb019_creates_a_prefixed_qa_base(ctx, knowledge_llm, monkeypatch):
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

    created, deleted = [], []

    async def acreate(request, user, knowledge):
        created.append(knowledge)
        return SimpleNamespace(id=77)

    async def delete(bot, kb_id):
        deleted.append(kb_id)

    async def no_sweep(fn, bot):
        pass

    monkeypatch.setattr(KnowledgeService, "acreate_knowledge", acreate)
    monkeypatch.setattr(s, "delete_legacy_knowledge", delete)
    monkeypatch.setattr(s, "safe_sweep", no_sweep)
    assert await run("KB-019", ctx) is None
    assert created[0].name == f"{PREFIX}_qa" and created[0].type == 1 and created[0].model == "1"
    kind, _, remove = ctx.cleanup.entries[0]
    await remove()
    assert (kind, deleted) == ("qa_knowledge", [77])

    knowledge_llm.embedding_model_id = None
    outcome = await run("KB-019", ctx)
    assert outcome.status == "fail" and "embedding" in outcome.reason


async def test_kb020_add_qa_and_search(ctx, monkeypatch):
    from bisheng.api.services import knowledge_imp
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    s.state(ctx)["qa_kb_id"] = 77
    saved = SimpleNamespace(id=5, status=1, remark="")
    docs = [SimpleNamespace(metadata={"file_id": 5}, page_content="")]

    async def query(kb_id):
        return SimpleNamespace(id=kb_id)

    async def search(bot, kb, question):
        return docs

    monkeypatch.setattr(KnowledgeDao, "aquery_by_id", query)
    monkeypatch.setattr(knowledge_imp, "add_qa", lambda kb, data: saved)
    monkeypatch.setattr(qa, "search_qa", search)
    assert await run("KB-020", ctx) is None
    docs.clear()
    assert (await run("KB-020", ctx)).failed_step == "检索"
    saved.status, saved.remark = 3, "milvus down"
    outcome = await run("KB-020", ctx)
    assert outcome.failed_step == "写入向量库" and "milvus down" in outcome.reason


async def test_kb021_imports_two_rows_through_the_celery_path(ctx, monkeypatch):
    import pandas as pd

    from bisheng.api.services import knowledge_imp
    from bisheng.knowledge.domain.models.knowledge_file import QAKnoweldgeDao
    from bisheng.knowledge.domain.services.qa_import_service import QAImportService
    from bisheng.worker.knowledge import qa as qa_worker

    s.state(ctx)["qa_kb_id"] = 77
    rows = {}
    queued = []
    final_status = {"value": 1}

    async def stage(bot, name, data):
        assert name.startswith(PREFIX)
        return "url", "ref"

    async def source(login_user, file_url, preview_upload_ref):
        return SimpleNamespace(data=qa._template_xlsx())

    async def dataframe(src):
        from io import BytesIO

        return pd.read_excel(BytesIO(src.data))

    def insert(items):
        out = []
        for item in items:
            row = SimpleNamespace(id=len(rows) + 1, status=2, remark="bad", question=item.questions[0])
            rows[row.id] = row
            out.append(row)
        return out

    def delay(qa_id):
        queued.append(qa_id)
        rows[qa_id].status = final_status["value"]

    async def list_qa(kb_id, page_size, page_num):
        return list(rows.values()), len(rows)

    monkeypatch.setattr(qa, "stage_qa_file", stage)
    monkeypatch.setattr(QAImportService, "source", source)
    monkeypatch.setattr(QAImportService, "dataframe", dataframe)
    monkeypatch.setattr(QAKnoweldgeDao, "batch_insert_qa", insert)
    monkeypatch.setattr(qa_worker.insert_qa_celery, "delay", delay)
    monkeypatch.setattr(knowledge_imp, "list_qa_by_knowledge_id", list_qa)
    assert await run("KB-021", ctx) is None
    assert queued == [1, 2] and all(
        qa.IMPORT_TOKENS[0] in r.question or qa.IMPORT_TOKENS[1] in r.question for r in rows.values()
    )

    rows.clear()
    final_status["value"] = 3
    outcome = await run("KB-021", ctx)
    assert outcome.status == "fail" and "bad" in outcome.reason


# ---- dataset and annotation task ----------------------------------------------


async def test_kb025_dataset_imports_lists_and_deletes_through_the_catalog(ctx, monkeypatch):
    from bisheng.finetune.domain.repositories.dataset_catalog import DatasetCatalogRepository
    from bisheng.finetune.domain.services.finetune_file import FinetuneFileService

    store = {}

    # Fake only storage and the catalog rows, so the real upload validation parses the JSONL.
    async def to_minio(files, file_root, user):
        assert file_root == "finetune/train_file/personal" and user is ctx.bot
        return [SimpleNamespace(id="ds1", name=files[0].filename, url="finetune/train_file/personal/1/7/ds1.jsonl")]

    async def store_preview(url, report, preview):
        return report

    async def save(catalog, version):
        assert catalog.name == f"{PREFIX}_ds" and catalog.user_id == "7" and catalog.data_type == "text"
        store[catalog.id] = (catalog, version)
        return catalog

    async def listing(data_type=None, source_type=None, keyword=None, page=1, limit=20, ready_only=False):
        rows = [(c, v) for c, v in store.values() if keyword in c.name]
        return rows, len(rows)

    async def find(identifier, **kw):
        return store.get(identifier, (None,))[0]

    async def delete(identifier):
        return store.pop(identifier, None) is not None

    async def no_sweep(fn, bot):
        pass

    monkeypatch.setattr(s, "safe_sweep", no_sweep)
    monkeypatch.setattr(FinetuneFileService, "upload_file_to_minio", to_minio)
    monkeypatch.setattr(FinetuneFileService, "store_preview", store_preview)
    monkeypatch.setattr(DatasetCatalogRepository, "save", save)
    monkeypatch.setattr(DatasetCatalogRepository, "list", listing)
    monkeypatch.setattr(DatasetCatalogRepository, "find", find)
    monkeypatch.setattr(DatasetCatalogRepository, "delete", delete)
    assert await run("KB-025", ctx) is None
    kind, ref, remove = ctx.cleanup.entries[0]
    assert (kind, ref) == ("dataset", f"{PREFIX}_ds")
    assert await remove() == dataset_mark.DATASET_KEPT and store == {}

    async def empty(*a, **kw):
        return [], 0

    monkeypatch.setattr(DatasetCatalogRepository, "list", empty)
    assert (await run("KB-025", ctx)).status == "fail"


async def test_kb026_mark_task_create_list_and_delete(ctx, monkeypatch):
    from bisheng.database.models.mark_record import MarkRecordDao
    from bisheng.database.models.mark_task import MarkTaskDao

    tasks = {}

    def create(task, app_ids, user_ids):
        assert app_ids == [f"{PREFIX}_app"] and user_ids == [7]
        task.id = 41
        tasks[41] = task
        return task

    async def no_sweep(fn, bot):
        pass

    monkeypatch.setattr(s, "safe_sweep", no_sweep)
    monkeypatch.setattr(MarkTaskDao, "create_task_with_assignments", create)
    monkeypatch.setattr(MarkTaskDao, "get_task_list", lambda *a: (list(tasks.values()), len(tasks)))
    monkeypatch.setattr(MarkTaskDao, "delete_task", lambda task_id: tasks.pop(task_id))
    monkeypatch.setattr(MarkRecordDao, "del_record", lambda task_id: None)
    assert await run("KB-026", ctx) is None
    kind, ref, remove = ctx.cleanup.entries[0]
    assert (kind, ref) == ("mark_task", "41")
    assert await remove() == dataset_mark.MARK_KEPT and tasks == {}

    monkeypatch.setattr(MarkTaskDao, "get_task_list", lambda *a: ([], 0))
    assert (await run("KB-026", ctx)).status == "fail"


async def test_sweepers_delete_only_the_bots_prefixed_leftovers(monkeypatch):
    from bisheng.finetune.domain.services.datasets import DatasetService
    from bisheng.finetune.domain.services.finetune_file import FinetuneFileService
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    bot = SimpleNamespace(user_id=7)
    deleted = []

    async def spaces(user_id):
        return [
            SimpleNamespace(id=1, name="selfcheck_20261201000000ab01_space"),
            SimpleNamespace(id=2, name="客户空间"),
            SimpleNamespace(id=3, name="selfcheck_demo"),  # the user's own, only shares the word
        ]

    async def delete_space(bot, space_id):
        deleted.append(("space", space_id))

    datasets = [
        {"id": "ds3", "name": "selfcheck_20261201000000ab01_ds", "user_id": "7"},
        {"id": "ds5", "name": "selfcheck_demo", "user_id": "7"},
        {"id": "ds4", "name": "selfcheck_other", "user_id": "8"},
    ]

    async def catalog(keyword=None, page=1, limit=20):
        assert keyword == "selfcheck_"
        return {"data": datasets, "total": 2}

    async def delete_dataset(file_id, b):
        deleted.append(("ds", file_id))

    monkeypatch.setattr(KnowledgeDao, "async_get_spaces_by_user", spaces)
    monkeypatch.setattr(s, "delete_space", delete_space)
    monkeypatch.setattr(DatasetService, "list_catalog", catalog)
    monkeypatch.setattr(FinetuneFileService, "delete_preset_file", delete_dataset)
    assert await s.sweep_spaces(bot) == []
    assert await dataset_mark.sweep_datasets(bot) == []
    assert deleted == [("space", 1), ("ds", "ds3")]


async def test_registered_sweepers_skip_while_the_bot_is_disabled(monkeypatch):
    async def no_bot():
        return None

    monkeypatch.setattr(s, "bot_user", no_bot)
    for kind in ("knowledge_space", "qa_knowledge", "dataset", "mark_task"):
        assert await Cleanup._sweepers[kind]() == []


# ---- probes --------------------------------------------------------------------


@pytest.fixture
def nodes(monkeypatch):
    replies = {}

    async def broadcast(item_id, timeout=40.0):
        return replies.get(item_id, {"ok": True, "failed_nodes": [], "detail": "1 node(s) passed"})

    monkeypatch.setattr(probes, "broadcast", broadcast)
    return replies


async def test_kb001_libreoffice_on_every_node(ctx, nodes):
    assert await run("KB-001", ctx) is None
    missing = {"ok": False, "detail": "FileNotFoundError: LibreOffice (soffice) is not installed"}
    nodes["libreoffice"] = {
        "ok": False,
        "nodes": {"knowledge@b": missing, "celery@b": {"ok": True, "detail": "LibreOffice 7.6"}},
        "failed_nodes": ["knowledge@b"],
        "detail": "knowledge@b: FileNotFoundError: LibreOffice (soffice) is not installed",
    }
    outcome = await run("KB-001", ctx)
    assert outcome.status == "fail" and outcome.node == "knowledge@b"
    # The reason names the background process by its role, not the Celery node name.
    assert "后台进程「知识库处理」没有安装 LibreOffice" in outcome.reason and "@" not in outcome.reason
    nodes["libreoffice"] = {"ok": False, "nodes": {}, "failed_nodes": [], "detail": "no worker node replied"}
    assert "没有后台进程应答" in (await run("KB-001", ctx)).reason


def test_node_probes_for_libreoffice_and_ffmpeg(monkeypatch):
    monkeypatch.setattr(worker_selfcheck.shutil, "which", lambda name: None)
    from bisheng.knowledge.rag.pipeline.loader.utils import libreoffice_converter

    monkeypatch.setattr(libreoffice_converter.shutil, "which", lambda name: None)
    assert worker_selfcheck.run_node_probe("ffmpeg")["ok"] is False
    assert worker_selfcheck.run_node_probe("libreoffice")["ok"] is False
    monkeypatch.setattr(worker_selfcheck.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    assert worker_selfcheck.run_node_probe("ffmpeg") == {"ok": True, "detail": "/usr/bin/ffmpeg"}


async def test_kb002_tool_visibility(ctx, monkeypatch):
    from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService

    async def enabled(self, key):
        assert key == "bisheng_knowledge_search"

    async def hidden(self, key):
        raise HTTPException(403, "hidden")

    monkeypatch.setattr(WorkCapabilitiesService, "ensure_tool_key_permitted", enabled)
    assert await run("KB-002", ctx) is None
    monkeypatch.setattr(WorkCapabilitiesService, "ensure_tool_key_permitted", hidden)
    assert (await run("KB-002", ctx)).status == "fail"


@pytest.fixture
def model_probe(monkeypatch):
    calls = []
    failing = set()

    async def fake(model_id, user_id):
        calls.append(model_id)
        if model_id in failing:
            raise RuntimeError("401 unauthorized")

    monkeypatch.setattr(probes, "probe_model", fake)
    return SimpleNamespace(calls=calls, failing=failing)


async def test_kb003_asr_model_and_ffmpeg(ctx, knowledge_llm, model_probe, nodes):
    assert await run("KB-003", ctx) is None
    assert model_probe.calls == [2]
    nodes["ffmpeg"] = {
        "ok": False,
        "nodes": {"celery@a": {"ok": False, "detail": "no reply within 40s"}},
        "failed_nodes": ["celery@a"],
        "detail": "celery@a: no reply within 40s",
    }
    assert "后台进程「通用任务」没有应答" in (await run("KB-003", ctx)).reason
    model_probe.failing.add(2)
    assert "401" in (await run("KB-003", ctx)).reason
    knowledge_llm.asr_model_id = None
    assert (await run("KB-003", ctx)).status == "disabled"


async def test_kb004_abstract_and_tag_model(ctx, knowledge_llm, model_probe):
    assert (await run("KB-004", ctx)).status == "disabled"
    knowledge_llm.abstract_enabled = True
    assert await run("KB-004", ctx) is None
    model_probe.failing.add(3)
    assert (await run("KB-004", ctx)).status == "fail"
    knowledge_llm.extract_title_model_id = None
    assert "文件摘要/标签生成模型" in (await run("KB-004", ctx)).reason


async def test_kb005_shows_version_management_values(ctx, monkeypatch):
    vm = SimpleNamespace(enabled=True, simhash_similarity_threshold=0.85)
    monkeypatch.setattr(probes, "knowledge_conf", lambda: SimpleNamespace(version_management=vm))
    outcome = await run("KB-005", ctx)
    assert outcome.status == "pass" and "已打开" in outcome.reason and "0.85" in outcome.reason


async def test_kb006_similar_questions(ctx, knowledge_llm, monkeypatch):
    from bisheng.api.services import knowledge_imp

    monkeypatch.setattr(knowledge_imp, "recommend_question", lambda uid, q, a, n: ["如何提交报销"])
    assert await run("KB-006", ctx) is None
    monkeypatch.setattr(knowledge_imp, "recommend_question", lambda uid, q, a, n: [])
    assert (await run("KB-006", ctx)).status == "fail"
    knowledge_llm.qa_similar_model_id = None
    assert "相似问模型" in (await run("KB-006", ctx)).reason


async def test_kb007_evaluation_model(ctx, monkeypatch):
    from bisheng.evaluation.domain.services import answer_correctness
    from bisheng.llm.domain.services.llm import LLMService

    cfg = SimpleNamespace(model_id=5)

    async def get_cfg(slots):
        return cfg

    async def get_llm(user_id):
        return "llm"

    monkeypatch.setattr(LLMService, "get_evaluation_llm", get_cfg)
    monkeypatch.setattr(LLMService, "get_evaluation_llm_object", get_llm)
    monkeypatch.setattr(answer_correctness, "compute_answer_correctness", lambda *a: {"answer_f1": [1.0]})
    assert await run("KB-007", ctx) is None
    monkeypatch.setattr(answer_correctness, "compute_answer_correctness", lambda *a: {})
    assert (await run("KB-007", ctx)).status == "fail"
    cfg.model_id = None
    assert "评测模型" in (await run("KB-007", ctx)).reason


async def test_kb008_fair_scheduler(ctx, monkeypatch):
    conf = SimpleNamespace(
        fair_scheduler_enabled=False,
        ocr_queue="ocr_celery",
        ocr_queue_enabled=False,
        fair_scheduler=SimpleNamespace(queue_concurrency={"knowledge_celery": 20, "ocr_celery": 5}),
    )
    beat = {"alive": True}
    stats = {"k@a": {"pool": {"max-concurrency": 20}}}

    async def inspect_workers(timeout=5.0):
        return {"k@a": [{"name": "knowledge_celery"}]}, stats

    monkeypatch.setattr(probes, "file_worker_conf", lambda: conf)
    monkeypatch.setattr(probes, "inspect_workers", inspect_workers)
    monkeypatch.setattr(worker_selfcheck, "read_beat_heartbeat", lambda: beat)
    assert (await run("KB-008", ctx)).status == "disabled"
    conf.fair_scheduler_enabled = True
    assert await run("KB-008", ctx) is None
    stats["k@a"]["pool"]["max-concurrency"] = 8
    beat["alive"] = False
    outcome = await run("KB-008", ctx)
    assert outcome.status == "fail" and "实际并发合计 8" in outcome.reason and "定时任务服务" in outcome.reason


async def test_kb023_web_fetch(ctx, monkeypatch):
    from bisheng.knowledge.domain.services.web_link_import_service import KnowledgeWebLinkImportService

    async def ok(url):
        return SimpleNamespace(markdown="# 百度")

    async def blocked(url):
        raise RuntimeError("request failed or destination is not allowed")

    monkeypatch.setattr(KnowledgeWebLinkImportService, "fetch", ok)
    assert await run("KB-023", ctx) is None
    monkeypatch.setattr(KnowledgeWebLinkImportService, "fetch", blocked)
    outcome = await run("KB-023", ctx)
    assert outcome.status == "fail" and "not allowed" in outcome.reason


def test_wait_files_stops_at_terminal_status_or_deadline(monkeypatch):
    import asyncio

    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

    rows = [SimpleNamespace(id=1, status=5)]

    async def get(ids):
        rows[0].status = 2 if rows[0].status == 1 else 1
        return rows

    monkeypatch.setattr(KnowledgeFileDao, "aget_file_by_ids", get)
    monkeypatch.setattr(s, "POLL_INTERVAL", 0)
    assert asyncio.run(s.wait_files([1], 5))[1].status == 2
    rows[0].status = 5
    assert asyncio.run(s.wait_files([1], 0))[1].status == 1


async def test_safe_sweep_stops_at_its_budget(monkeypatch):
    # Leftovers from a failed run must not use up the check's own timeout (run 3 on 119: KB-009).
    import asyncio

    monkeypatch.setattr(s, "SWEEP_BUDGET", 0.05)

    async def slow(bot):
        await asyncio.sleep(5)

    async def broken(bot):
        raise RuntimeError("boom")

    await s.safe_sweep(slow, None)
    await s.safe_sweep(broken, None)
