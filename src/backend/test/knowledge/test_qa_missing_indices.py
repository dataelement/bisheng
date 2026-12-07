"""QA edits and cleanup work even when a failed first ingestion created no index."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng.api.services import knowledge_imp
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.knowledge.api.endpoints import knowledge as endpoint
from bisheng.knowledge.domain.models.knowledge_file import QAKnowledgeUpsert


@pytest.fixture
def cleanup(monkeypatch, tenant_context):
    tenant_context(3)
    knowledge = SimpleNamespace(
        id=11, tenant_id=3, user_id=7, name="FAQ", type=1, collection_name="col_qa", index_name="idx_qa"
    )
    collection = Mock()
    milvus = SimpleNamespace(col=collection)
    elastic = Mock()
    elastic.client.indices.exists.return_value = True
    milvus_init = Mock(return_value=milvus)
    elastic_init = Mock(return_value=elastic)
    monkeypatch.setattr(knowledge_imp.KnowledgeRag, "init_knowledge_milvus_cleanup_sync", milvus_init)
    monkeypatch.setattr(knowledge_imp.KnowledgeRag, "init_knowledge_es_cleanup_sync", elastic_init)
    return SimpleNamespace(
        knowledge=knowledge,
        milvus=milvus,
        collection=collection,
        elastic=elastic,
        milvus_init=milvus_init,
        elastic_init=elastic_init,
    )


@pytest.mark.parametrize("has_collection,has_index", [(False, False), (False, True), (True, False), (True, True)])
def test_cleanup_skips_only_missing_stores_and_deletes_the_exact_qa_ids(cleanup, has_collection, has_index):
    cleanup.milvus.col = cleanup.collection if has_collection else None
    cleanup.elastic.client.indices.exists.return_value = has_index
    assert knowledge_imp.delete_vector_data(cleanup.knowledge, [202]) is True
    cleanup.milvus_init.assert_called_once_with(cleanup.knowledge)
    cleanup.elastic_init.assert_called_once_with(cleanup.knowledge)
    if has_collection:
        cleanup.collection.delete.assert_called_once_with("file_id in [202]", timeout=10)
    else:
        cleanup.collection.delete.assert_not_called()
    cleanup.elastic.client.indices.exists.assert_called_once_with(index="idx_qa")
    if has_index:
        cleanup.elastic.client.delete_by_query.assert_called_once_with(
            index="idx_qa", body={"query": {"terms": {"metadata.file_id": [202]}}}
        )
    else:
        cleanup.elastic.client.delete_by_query.assert_not_called()


def test_cleanup_uses_the_same_legacy_index_fallback_as_its_store_factory(cleanup):
    cleanup.knowledge.index_name = None
    knowledge_imp.delete_vector_data(cleanup.knowledge, [202])
    cleanup.elastic.client.indices.exists.assert_called_once_with(index="col_qa")
    assert cleanup.elastic.client.delete_by_query.call_args.kwargs["index"] == "col_qa"


@pytest.mark.parametrize("store", ["milvus", "elastic"])
def test_cleanup_does_not_hide_connection_or_permission_failures(cleanup, store):
    failure = RuntimeError("search service unavailable")
    if store == "milvus":
        cleanup.collection.delete.side_effect = failure
    else:
        cleanup.elastic.client.indices.exists.side_effect = failure
    with pytest.raises(RuntimeError, match="search service unavailable"):
        knowledge_imp.delete_vector_data(cleanup.knowledge, [202])


def test_authorized_qa_edit_with_missing_indices_reaches_ingestion(cleanup, monkeypatch):
    """Reproduce the 116 edit path after permission admission, without a super-admin shortcut."""
    cleanup.milvus.col = None
    cleanup.elastic.client.indices.exists.return_value = False
    actor = SimpleNamespace(user_id=7, user_name="tenant-manager", tenant_id=3, user_role=[2])
    qa = SimpleNamespace(id=202, knowledge_id=11, tenant_id=3, user_id=7, questions=["old"], answers='["old answer"]')
    authorize = Mock(return_value=cleanup.knowledge)
    monkeypatch.setattr(endpoint.KnowledgeService, "judge_qa_knowledge_write", authorize)
    monkeypatch.setattr(endpoint.QAKnoweldgeDao, "select_list", Mock(return_value=[qa]))
    monkeypatch.setattr(endpoint.QAKnoweldgeDao, "get_qa_knowledge_by_name", Mock(return_value=None))
    monkeypatch.setattr(endpoint.QAKnoweldgeDao, "get_qa_knowledge_by_primary_id", Mock(return_value=qa))
    monkeypatch.setattr(endpoint.QAKnoweldgeDao, "update", Mock(return_value=qa))
    ingest = Mock(return_value=qa)
    monkeypatch.setattr(knowledge_imp, "QA_save_knowledge", ingest)
    monkeypatch.setattr(endpoint, "_audit_qa", Mock())
    response = endpoint.qa_add(
        QACreate=QAKnowledgeUpsert(id=202, knowledge_id=11, questions=["new"], answers=["new answer"]), login_user=actor
    )
    assert response.status_code == 200
    assert qa.questions == ["new"] and qa.answers == '["new answer"]'
    authorize.assert_called_once_with(actor, 11)
    ingest.assert_called_once_with(cleanup.knowledge, qa)


def test_unauthorized_edit_still_fails_before_qa_or_index_changes(cleanup, monkeypatch):
    actor = SimpleNamespace(user_id=9, user_name="reader", tenant_id=3, user_role=[2])
    monkeypatch.setattr(endpoint.KnowledgeService, "judge_qa_knowledge_write", Mock(side_effect=UnAuthorizedError()))
    read = Mock()
    monkeypatch.setattr(endpoint.QAKnoweldgeDao, "select_list", read)
    with pytest.raises(UnAuthorizedError):
        endpoint.qa_add(
            QACreate=QAKnowledgeUpsert(id=202, knowledge_id=11, questions=["new"], answers=["new answer"]),
            login_user=actor,
        )
    read.assert_not_called()
    cleanup.milvus_init.assert_not_called()
    cleanup.elastic_init.assert_not_called()
