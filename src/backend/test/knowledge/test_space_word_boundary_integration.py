"""Space word-boundary checks across routes, parser entry points and tag review."""

import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI
from langchain_core.documents import Document
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session, create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.api.services import knowledge_imp
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.knowledge_space import SpaceFileNameSensitiveWordError, SpaceNameSensitiveWordError
from bisheng.common.errcode.llm_tenant import LLMModelSharedReadonlyError
from bisheng.core.context.tenant import current_tenant_id
from bisheng.knowledge.api.endpoints import knowledge_space
from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile, KnowledgeFileStatus
from bisheng.knowledge.domain.services import knowledge_space_review_tag_service as tag_service
from bisheng.knowledge.domain.services import shared_space_content_loader as rebuild
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService
from bisheng.knowledge.rag import base_file_pipeline, shared_space_storage
from bisheng.knowledge.rag.knowledge_file_pipeline import KnowledgeFilePipeline
from bisheng.knowledge.rag.pipeline.transformer.content_safety import ContentSafetyTransformer
from bisheng.qa_expert.api.endpoints import check_question_content
from bisheng.sensitive_word.api.endpoints import policies
from bisheng.sensitive_word.domain.models import sensitive_word_policy as storage
from bisheng.sensitive_word.domain.schemas import SensitiveWordBusinessType
from bisheng.sensitive_word.domain.services.exceptions import ContentSafetyViolation
from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService

BUSINESS = SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE.value
POLICY_URL = f"/sensitive-word-policies/{BUSINESS}"
PRECHECK_URL = "/knowledge/space/41/sensitive-word-check"


def _policy(tenant_id: int, **extra: object) -> storage.SensitiveWordPolicy:
    return storage.SensitiveWordPolicy(
        tenant_id=tenant_id,
        business_type=BUSINESS,
        scope_type="tenant",
        scope_id=str(tenant_id),
        enabled=True,
        words_types=["custom"],
        custom_words="CAT\n市长\n养护",
        auto_reply="review",
        extra_config=extra,
    )


@contextmanager
def _tenant(tenant_id: int) -> Iterator[None]:
    token = current_tenant_id.set(tenant_id)
    try:
        yield
    finally:
        current_tenant_id.reset(token)


@pytest.fixture(autouse=True)
def worker_tenant(tenant_context) -> None:
    tenant_context(41)


@pytest.fixture
async def seed_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Callable]:
    """Use the actual policy table and DAO in both sync checks and async routes."""
    db_path = tmp_path / "policies.db"
    engine = create_engine(f"sqlite:///{db_path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    storage.SensitiveWordPolicy.__table__.create(engine)
    monkeypatch.setattr(storage, "get_sync_db_session", lambda: Session(engine))
    monkeypatch.setattr(storage, "get_async_db_session", lambda: AsyncSession(async_engine))

    def seed(*rows: storage.SensitiveWordPolicy) -> None:
        for row in rows:
            with _tenant(row.tenant_id), Session(engine) as session:
                session.add(row)
                session.commit()

    SensitiveWordPolicyService.clear_cache()
    try:
        yield seed
    finally:
        SensitiveWordPolicyService.clear_cache()
        await async_engine.dispose()
        engine.dispose()


@pytest.fixture
async def api() -> AsyncIterator[tuple[httpx.AsyncClient, UserPayload]]:
    user = UserPayload(user_id=8, user_name="member", user_role=[11], tenant_id=41)
    app = FastAPI()
    app.include_router(knowledge_space.router)
    app.include_router(policies.router)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, user


async def test_precheck_agrees_with_name_guards_and_is_tenant_scoped(api, seed_policy) -> None:
    other = _policy(42)
    other.custom_words = "其他"
    seed_policy(_policy(41), other)
    client, user = api
    names = ["catalog", "CAT-01", "CAT_01"]
    for tenant, expected in ((41, ["CAT-01", "CAT_01"]), (42, []), (41, ["CAT-01", "CAT_01"])):
        with _tenant(tenant):
            user.tenant_id = tenant
            response = await client.post(PRECHECK_URL, json={"texts": names})
            assert response.json() == {
                "status_code": 200,
                "status_message": "SUCCESS",
                "data": {"has_violation": bool(expected), "violated_texts": expected},
            }
            svc = KnowledgeSpaceService(request=None, login_user=user)
            for name in names:
                for guard, error in (
                    (svc._check_filename_sensitive_words, SpaceFileNameSensitiveWordError),
                    (svc._check_name_sensitive_words, SpaceNameSensitiveWordError),
                ):
                    if name in expected:
                        with pytest.raises(error):
                            guard(name)
                    else:
                        guard(name)


async def test_confirmed_examples_agree_across_precheck_names_and_body(api, seed_policy) -> None:
    seed_policy(_policy(41))
    client, user = api
    examples = [
        ("南京市长江大桥", False),
        ("市长视察南京市长江大桥", True),
        ("南京市长在会上发言", False),
        ("CAT 项目", True),
        ("CAT-01", True),
        ("CAT_01", True),
        ("catalog", False),
        ("xCAT", False),
        ("CAT2", False),
        ("说明cat。", True),
    ]
    texts = [text for text, _violated in examples]
    expected = [text for text, violated in examples if violated]
    with _tenant(41):
        user.tenant_id = 41
        response = await client.post(PRECHECK_URL, json={"texts": texts})
        assert response.json()["data"] == {"has_violation": True, "violated_texts": expected}
        service = KnowledgeSpaceService(request=None, login_user=user)
        body = ContentSafetyTransformer(tenant_id=41, space_word_boundaries=True)
        for text, violated in examples:
            if violated:
                with pytest.raises(SpaceFileNameSensitiveWordError):
                    service._check_filename_sensitive_words(text)
                with pytest.raises(SpaceNameSensitiveWordError):
                    service._check_name_sensitive_words(text)
                with pytest.raises(ContentSafetyViolation):
                    body.transform_documents([Document(page_content=text)])
            else:
                service._check_filename_sensitive_words(text)
                service._check_name_sensitive_words(text)
                assert body.transform_documents([Document(page_content=text)])[0].page_content == text


async def test_precheck_propagates_checker_failure_off_event_loop(api, seed_policy, monkeypatch) -> None:
    from jieba.posseg import POSTokenizer

    seed_policy(_policy(41, word_match_modes={"市长": "zh_boundary"}))
    event_loop_thread = get_ident()

    def fail_tokenizer(*args, **kwargs) -> None:
        assert get_ident() != event_loop_thread
        assert current_tenant_id.get() == 41
        raise RuntimeError("test tokenizer unavailable")

    monkeypatch.setattr(POSTokenizer, "cut", fail_tokenizer)
    client, _ = api
    with pytest.raises(RuntimeError, match="test tokenizer unavailable"):
        await client.post(PRECHECK_URL, json={"texts": ["南京市长江大桥"]})


async def test_policy_routes_reject_member_then_round_trip_operator_edit(api, seed_policy) -> None:
    seed_policy(_policy(41, case_sensitive=True, max_hits=1, reserved="keep"))
    client, user = api
    payload = {
        "enabled": True,
        "words_types": ["custom"],
        "custom_words": "CAT\n市长\n养护",
        "auto_reply": "review",
        "extra_config": {
            "case_sensitive": True,
            "max_hits": 1,
            "reserved": "keep",
            "word_match_modes": {"CAT": "en_token"},
        },
    }
    with pytest.raises(LLMModelSharedReadonlyError):
        await client.put(POLICY_URL, json=payload)
    user.role_names = ["平台管理员"]
    initial = (await client.get(POLICY_URL)).json()["data"]
    assert initial["extra_config"] == {"case_sensitive": True, "max_hits": 1, "reserved": "keep"}
    saved = (await client.put(POLICY_URL, json=payload)).json()
    assert saved["status_code"] == 200
    assert (await client.get(POLICY_URL)).json() == saved
    assert saved["data"]["extra_config"] == {"case_sensitive": True, "max_hits": 1, "reserved": "keep"}
    assert {key: saved["data"][key] for key in payload if key != "extra_config"} == {
        key: value for key, value in payload.items() if key != "extra_config"
    }
    result = await client.post(PRECHECK_URL, json={"texts": ["CAT_01", "cat", "CAT", "桥梁养护"]})
    assert result.json()["data"] == {"has_violation": True, "violated_texts": ["CAT_01", "CAT", "桥梁养护"]}


def test_expert_questions_remain_strict(seed_policy) -> None:
    seed_policy(_policy(41, word_match_modes={"CAT": "en_token"}))
    with pytest.raises(ContentSafetyViolation) as error:
        check_question_content(41, "catalog")
    assert error.value.to_remark()["hits"] == [{"word": "CAT", "count": 1}]


@pytest.fixture
def local_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable:
    """Keep both loader chains real; replace object storage, metadata and config I/O."""
    monkeypatch.setattr(
        base_file_pipeline.settings,
        "get_knowledge",
        lambda: SimpleNamespace(chunking=SimpleNamespace(max_chunk_chars=10000)),
    )
    monkeypatch.setattr(KnowledgeFilePipeline, "file_metadata", property(lambda self: {}))
    monkeypatch.setattr(
        KnowledgeFilePipeline,
        "prepare_local_file",
        lambda self: setattr(self, "local_file_path", str(tmp_path / self.file_name)),
    )

    def create(text: str, filename: str = "input.txt") -> KnowledgeFile:
        (tmp_path / filename).write_text(text, encoding="utf-8")
        return KnowledgeFile(id=17, user_id=8, updater_id=8, tenant_id=41, knowledge_id=6, file_name=filename)

    return create


def _break_tokenizer(monkeypatch: pytest.MonkeyPatch) -> None:
    from jieba.posseg import POSTokenizer

    monkeypatch.setattr(POSTokenizer, "cut", Mock(side_effect=RuntimeError("test tokenizer unavailable")))


@pytest.mark.parametrize(
    "case,knowledge_type,filename,routed",
    [
        ("strict", KnowledgeTypeEnum.NORMAL, "input.txt", False),
        ("mixed", KnowledgeTypeEnum.SPACE, "input.txt", True),
        ("mixed", KnowledgeTypeEnum.SPACE, "input.csv", True),
        ("fault", KnowledgeTypeEnum.SPACE, "input.txt", True),
        ("fault", KnowledgeTypeEnum.SPACE, "input.txt", False),
    ],
)
def test_parse_worker_reports_filtered_violations_or_failure_before_index(
    seed_policy,
    local_source,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    knowledge_type: KnowledgeTypeEnum,
    filename: str,
    routed: bool,
) -> None:
    seed_policy(_policy(41, word_match_modes={"CAT": "en_token", "市长": "zh_boundary"}, max_hits=1))
    text = "catalog" if case == "strict" else "南京市长江大桥养护"
    file = local_source(f"内容\n{text}\n", filename)
    knowledge = SimpleNamespace(id=6, tenant_id=41, type=knowledge_type.value)
    monkeypatch.setattr(knowledge_imp.KnowledgeDao, "query_by_id", lambda _: knowledge)
    shared = object() if routed else None
    monkeypatch.setattr(shared_space_storage, "resolve_space_shared_routing", lambda **_: shared)
    index = Mock()
    monkeypatch.setattr(knowledge_imp.KnowledgeRag, "init_knowledge_milvus_vectorstore_sync", lambda *a, **kw: index)
    monkeypatch.setattr(knowledge_imp.KnowledgeUtils, "ensure_milvus_schema_ready", lambda **_: index)
    monkeypatch.setattr(knowledge_imp.KnowledgeRag, "init_knowledge_es_vectorstore_sync", lambda **_: index)
    shared_ingest = Mock()
    monkeypatch.setattr(rebuild.SharedSpaceDirectIngestionService, "ingest_documents_sync", shared_ingest)
    persist = Mock()
    monkeypatch.setattr(knowledge_imp, "persist_parse_result_with_fulltext_intent", persist)
    monkeypatch.setattr(knowledge_imp.telemetry_service, "log_event_sync", Mock())
    if case == "fault":
        _break_tokenizer(monkeypatch)

    knowledge_imp.addEmbedding(6, [file])

    persist.assert_called_once_with(file)
    remark = json.loads(file.remark)
    if case == "fault":
        assert file.status == KnowledgeFileStatus.FAILED.value
        assert remark["data"]["exception"] == "test tokenizer unavailable"
    else:
        assert file.status == KnowledgeFileStatus.VIOLATION.value
        assert remark == {
            "auto_reply": "review",
            "reason": "sensitive_check",
            "hits": [{"word": "CAT" if case == "strict" else "养护", "count": 1}],
        }
    index.add_documents.assert_not_called()
    shared_ingest.assert_not_called()


async def test_rebuild_from_original_propagates_checker_failure_without_embedding(
    seed_policy,
    local_source,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_policy(_policy(41, word_match_modes={"市长": "zh_boundary"}))
    file = local_source("南京市长江大桥")
    _break_tokenizer(monkeypatch)
    monkeypatch.setattr(rebuild, "resolve_space_shared_routing", lambda *_: SimpleNamespace(embedding_model_id=7))
    embed = Mock()
    monkeypatch.setattr(rebuild.LLMService, "get_bisheng_knowledge_embedding_sync", embed)
    with pytest.raises(RuntimeError, match="test tokenizer unavailable"):
        await rebuild.load_shared_content_from_original(file)
    embed.assert_not_called()


@pytest.mark.parametrize(
    "parts,allowed",
    [
        (["市", "长在会上发言"], True),
        (["南京市长江大桥"], True),
        (["南京市长在会上发言"], True),
        (["市长视察"], False),
    ],
)
def test_tag_review_agrees_with_body_before_invoking_llm(
    seed_policy, monkeypatch: pytest.MonkeyPatch, parts: list[str], allowed: bool
) -> None:
    seed_policy(_policy(41, word_match_modes={"市长": "zh_boundary"}))
    docs = [Document(page_content=part) for part in parts]
    guard = ContentSafetyTransformer(tenant_id=41, space_word_boundaries=True)
    if allowed:
        assert guard.transform_documents(docs) == docs
    else:
        with pytest.raises(ContentSafetyViolation):
            guard.transform_documents(docs)
    file = KnowledgeFile(
        id=1, file_name="a.txt", user_id=8, tenant_id=41, knowledge_id=6, status=KnowledgeFileStatus.SUCCESS.value
    )
    space = SimpleNamespace(id=6, type=KnowledgeTypeEnum.SPACE.value, auto_tag_enabled=True)
    monkeypatch.setattr(tag_service.KnowledgeSpaceAutoTagService, "is_tenant_auto_tag_enabled", lambda: True)
    monkeypatch.setattr(
        tag_service.LLMService,
        "get_knowledge_llm",
        lambda **_: SimpleNamespace(review_tag_enabled=True, extract_title_model_id=7, review_tag_prompt=""),
    )
    llm = Mock()
    llm.invoke.return_value.content = '{"tags": []}'
    monkeypatch.setattr(tag_service.LLMService, "get_bisheng_llm_sync", lambda **_: llm)
    monkeypatch.setattr(tag_service.KnowledgeSpaceAutoTagService, "_resolve_library_ids", lambda _: [])
    monkeypatch.setattr(tag_service.KnowledgeSpaceAutoTagService, "_blacklist_catalog", lambda: [])
    monkeypatch.setattr(
        tag_service.TagLibraryTagService,
        "load_link_b_tenant_catalog_sync",
        lambda *_: SimpleNamespace(library_by_key={}, pending_catalog=[], library_names=[]),
    )
    tag_service.KnowledgeSpaceReviewTagService.apply_after_review_upload_parse(space, file, docs)
    if allowed:
        llm.invoke.assert_called_once()
        assert llm.invoke.call_args.args[0][1]["content"].endswith("\n" + "".join(parts))
    else:
        llm.invoke.assert_not_called()
