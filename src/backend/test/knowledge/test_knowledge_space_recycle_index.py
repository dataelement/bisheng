from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.documents import Document

from bisheng.common.errcode.http_error import NotFoundError
from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum
from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository
from bisheng.knowledge.domain.services import knowledge_service
from bisheng.knowledge.domain.services import knowledge_space_recycle_index as recycle
from bisheng.knowledge.domain.services import knowledge_space_recycle_retrieval
from bisheng.knowledge.rag.pipeline.base import NormalPipeline


def test_recycle_prefilters_keep_old_segments_without_a_marker():
    milvus, es = recycle.recycle_index_conditions()

    assert 'user_metadata is null' in milvus
    assert 'not exists user_metadata["__bisheng_recycle"]["is_trashed"]' in milvus
    assert 'user_metadata["__bisheng_recycle"]["is_trashed"] == false' in milvus
    assert es == [{"bool": {"must_not": [{"term": {"metadata.is_trashed": True}}]}}]


def test_recycle_guard_runs_after_transformation_before_publishing():
    vector_store = Mock()
    before_publish = Mock(side_effect=recycle.RecycleIndexWriteBlocked())
    transform = Mock()
    pipeline = NormalPipeline(
        loader=Mock(), transformers=[transform], vector_store=[vector_store],
        before_publish=before_publish,
    )

    with pytest.raises(recycle.RecycleIndexWriteBlocked):
        pipeline.run()

    transform.transform_documents.assert_called_once()
    vector_store.add_documents.assert_not_called()


def test_resumed_parse_publishes_the_restored_version(monkeypatch):
    session = AsyncMock()
    session.get.return_value = SimpleNamespace(desired_hidden=False, version=4, applied_version=4)
    context = AsyncMock()
    context.__aenter__.return_value = session
    monkeypatch.setattr(recycle, "get_async_db_session", lambda: context)
    monkeypatch.setattr(recycle, "ensure_index_writable", AsyncMock())
    document = Document(page_content="text", metadata={"user_metadata": {"department": "finance"}})

    recycle.prepare_index_documents(SimpleNamespace(tenant_id=1), 42, [document])

    assert document.metadata["user_metadata"] == {
        "department": "finance",
        "__bisheng_recycle": {"is_trashed": False, "version": 4},
    }


def test_legacy_chunk_search_combines_keyword_with_recycle_filter(monkeypatch):
    service = knowledge_service.KnowledgeService
    space = SimpleNamespace(id=20, type=KnowledgeTypeEnum.SPACE.value, tenant_id=1, index_name="col_20")
    client = Mock()
    client.search.return_value = {"hits": {"hits": [], "total": {"value": 0}}}
    monkeypatch.setattr(service, "judge_knowledge_access", Mock(return_value=space))
    monkeypatch.setattr(knowledge_service.KnowledgeRag, "init_knowledge_es_vectorstore_sync", Mock(
        return_value=SimpleNamespace(client=client),
    ))
    monkeypatch.setattr(knowledge_space_recycle_repository, "locked_ids", AsyncMock(return_value={42}))
    monkeypatch.setattr(knowledge_space_recycle_retrieval, "recall_recycle_filter", AsyncMock(
        return_value=recycle.recycle_index_conditions(),
    ))

    assert service.get_knowledge_chunks(None, None, 20, [42, 43], "hello", 1, 10) == ([], 0)

    body = client.search.call_args.kwargs["body"]
    assert body["post_filter"] == {"terms": {"metadata.document_id": [43]}}
    assert body["query"]["bool"] == {
        "filter": [{"bool": {"must_not": [{"term": {"metadata.is_trashed": True}}]}}],
        "must": [{"match_phrase": {"text": "hello"}}],
    }


async def test_old_file_share_cannot_issue_a_url_for_a_recycled_file(monkeypatch):
    service = knowledge_service.KnowledgeService
    file = SimpleNamespace(id=42, knowledge_id=20, tenant_id=1)
    share = Mock()
    monkeypatch.setattr(knowledge_service.KnowledgeFileDao, "query_by_id", AsyncMock(return_value=file))
    monkeypatch.setattr(knowledge_service, "require_business_action", AsyncMock())
    monkeypatch.setattr(knowledge_space_recycle_repository, "locked_ids", AsyncMock(return_value={42}))
    monkeypatch.setattr(service, "get_file_share_url", share)

    with pytest.raises(NotFoundError):
        await service.aget_file_share_with_auth(None, 42)

    share.assert_not_called()


def test_rebuild_preserves_es_visibility_in_the_fixed_milvus_schema():
    metadata = {
        "pk": 101,
        "document_id": 42,
        "user_metadata": {"department": "finance"},
        "is_trashed": True,
        "recycle_visibility_version": 3,
    }

    assert recycle.milvus_metadata_from_es(metadata) == {
        "document_id": 42,
        "user_metadata": {
            "department": "finance",
            "__bisheng_recycle": {"is_trashed": True, "version": 3},
        },
    }


def test_milvus_rewrites_a_full_row_without_reembedding():
    original = {
        "pk": 21,
        "vector": [0.2, 0.3],
        "document_id": 42,
        "chunk_index": 1,
        "text": "original",
        "user_metadata": {"department": "marketing"},
    }
    iterator = Mock()
    iterator.next.side_effect = [[original], []]
    col = Mock()
    col.schema.fields = [SimpleNamespace(name=key) for key in original]
    col.query_iterator.return_value = iterator
    col.query.return_value = [{"count(*)": 1}]
    col.upsert.return_value = SimpleNamespace(upsert_count=1)

    recycle._set_milvus_visibility(col, file_id=42, hidden=True, version=9)

    assert col.upsert.call_args.args[0] == [{
        **original,
        "user_metadata": {
            "department": "marketing",
            "__bisheng_recycle": {"is_trashed": True, "version": 9},
        },
    }]
    assert col.query_iterator.call_args.kwargs["consistency_level"] == "Strong"
    assert col.query.call_args.kwargs["consistency_level"] == "Strong"
    iterator.close.assert_called_once()


def test_milvus_refuses_an_older_visibility_write():
    col = Mock()
    col.schema.fields = [SimpleNamespace(name="pk")]
    col.query.return_value = [{"count(*)": 1}]
    iterator = Mock()
    col.query_iterator.return_value = iterator
    iterator.next.return_value = [{
        "pk": 21,
        "user_metadata": {"__bisheng_recycle": {"is_trashed": False, "version": 10}},
    }]

    with pytest.raises(RuntimeError, match="newer visibility version"):
        recycle._set_milvus_visibility(col, file_id=42, hidden=True, version=9)

    col.upsert.assert_not_called()
    iterator.close.assert_called_once()


async def test_es_requires_a_refresh_and_verifies_the_exact_version():
    client = SimpleNamespace(
        indices=SimpleNamespace(exists=AsyncMock(return_value=True)),
        update_by_query=AsyncMock(return_value={"version_conflicts": 0, "failures": []}),
        count=AsyncMock(side_effect=[{"count": 5}, {"count": 4}]),
    )

    with pytest.raises(RuntimeError, match="visibility verification"):
        await recycle._set_es_visibility(client, index_name="col_20", file_id=42, hidden=True, version=9)

    write = client.update_by_query.call_args.kwargs
    assert write["refresh"] is True
    assert write["script"]["params"] == {"hidden": True, "version": 9, "system_key": "__bisheng_recycle"}
    assert {"term": {"metadata.recycle_visibility_version": 9}} in (
        client.count.call_args.kwargs["query"]["bool"]["filter"]
    )


def test_milvus_unknown_upsert_result_is_distinct_from_read_failure():
    col = Mock()
    col.schema.fields = [SimpleNamespace(name="pk")]
    col.query.return_value = [{"count(*)": 1}]
    iterator = Mock()
    col.query_iterator.return_value = iterator
    iterator.next.return_value = [{"pk": 21}]
    col.upsert.side_effect = TimeoutError()

    with pytest.raises(recycle.MilvusRecycleWriteUncertain) as uncertain:
        recycle._set_milvus_visibility(col, file_id=42, hidden=True, version=9)

    assert uncertain.value.expected_count == 1
    iterator.close.assert_called_once()
