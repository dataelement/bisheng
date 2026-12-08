"""QA activation keeps model-reference errors structured from ingestion to the API."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng.api.services import knowledge_imp
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.knowledge import KnowledgeEmbeddingUnavailableError, ResourceReferenceInvalidError
from bisheng.knowledge.api.endpoints import knowledge as endpoint
from bisheng.knowledge.domain.models.knowledge_file import QAStatus


@pytest.fixture
def activation(monkeypatch, tenant_context):
    tenant_context(60)
    knowledge = SimpleNamespace(id=4300, tenant_id=60, name="FAQ", model="884", collection_name="qa", index_name="qa")
    qa = SimpleNamespace(
        id=47461,
        knowledge_id=4300,
        tenant_id=60,
        user_id=849,
        questions=["question"],
        answers='["answer"]',
        extra_meta=None,
        status=QAStatus.FAILED.value,
        remark="previous failure",
    )
    actor = SimpleNamespace(user_id=849, user_name="tenant-manager", tenant_id=60, user_role=[2])
    monkeypatch.setattr(endpoint.QAKnoweldgeDao, "select_list", Mock(return_value=[qa]))
    authorize = Mock(return_value=knowledge)
    monkeypatch.setattr(endpoint.KnowledgeService, "judge_qa_knowledge_write", authorize)
    monkeypatch.setattr(knowledge_imp.QAKnoweldgeDao, "update", Mock(side_effect=lambda row: row))
    persist = Mock(side_effect=lambda row: row)
    monkeypatch.setattr(knowledge_imp.KnowledgeFileDao, "update", persist)
    milvus, elastic = Mock(), Mock()
    init_milvus = Mock(return_value=milvus)
    init_elastic = Mock(return_value=elastic)
    monkeypatch.setattr(knowledge_imp.KnowledgeRag, "init_knowledge_milvus_vectorstore_sync", init_milvus)
    monkeypatch.setattr(knowledge_imp.KnowledgeRag, "init_knowledge_es_vectorstore_sync", init_elastic)
    audit = Mock()
    monkeypatch.setattr(endpoint, "_audit_qa", audit)
    return SimpleNamespace(**locals())


@pytest.mark.parametrize("state", ["invalid_missing", "invalid_deleted", "invalid_legacy", "invalid_scope"])
def test_failed_model_reference_stays_rejected_with_its_original_code_and_recovery_details(activation, state):
    ctx = activation
    details = [{"resource_type": "model", "target_id": "884", "state": state}]
    ctx.init_milvus.side_effect = ResourceReferenceInvalidError(
        reason="reference_target_invalid", reference_errors=details
    )

    response = endpoint.qa_status_switch(status=1, id=ctx.qa.id, login_user=ctx.actor)

    assert response.status_code == 10996
    assert response.data["reason"] == "reference_target_invalid"
    assert response.data["reference_errors"] == details
    assert json.loads(ctx.qa.remark) == response.model_dump()
    assert ctx.qa.status == QAStatus.FAILED.value
    ctx.persist.assert_called_once_with(ctx.qa)
    ctx.init_elastic.assert_not_called()
    ctx.milvus.add_texts.assert_not_called()
    ctx.audit.assert_not_called()


def test_unavailable_embedding_keeps_knowledge_name_for_the_localized_tip(activation):
    ctx = activation
    ctx.init_milvus.side_effect = KnowledgeEmbeddingUnavailableError(knowledge_name=ctx.knowledge.name)
    response = endpoint.qa_status_switch(status=1, id=ctx.qa.id, login_user=ctx.actor)
    assert response.status_code == 10903
    assert response.data["knowledge_name"] == "FAQ"
    assert ctx.qa.status == QAStatus.FAILED.value


def test_unexpected_index_failure_remains_a_failed_entry_and_a_registered_error(activation):
    ctx = activation
    ctx.elastic.add_texts.side_effect = RuntimeError("index write failed")
    response = endpoint.qa_status_switch(status=1, id=ctx.qa.id, login_user=ctx.actor)
    assert response.status_code == 10953
    assert ctx.qa.status == QAStatus.FAILED.value
    ctx.audit.assert_not_called()


@pytest.mark.parametrize("remark", ["", "{", '{"status_code": 10996}', None])
def test_incomplete_failure_record_returns_a_registered_error_instead_of_another_500(activation, monkeypatch, remark):
    ctx = activation
    ctx.qa.remark = remark
    monkeypatch.setattr(knowledge_imp, "qa_status_change", Mock(return_value=ctx.qa))
    response = endpoint.qa_status_switch(status=1, id=ctx.qa.id, login_user=ctx.actor)
    assert response.status_code == 10953
    assert response.data is None
    ctx.audit.assert_not_called()


def test_successful_retry_clears_the_previous_failure_after_writing_both_indexes(activation):
    ctx = activation
    response = endpoint.qa_status_switch(status=1, id=ctx.qa.id, login_user=ctx.actor)
    assert response.status_code == 200
    assert ctx.qa.status == QAStatus.ENABLED.value
    assert ctx.qa.remark == ""
    ctx.milvus.add_texts.assert_called_once()
    ctx.elastic.add_texts.assert_called_once()
    ctx.audit.assert_called_once()


def test_denied_qa_write_does_not_attempt_ingestion_or_change_the_status(activation):
    ctx = activation
    ctx.authorize.side_effect = UnAuthorizedError()
    with pytest.raises(UnAuthorizedError):
        endpoint.qa_status_switch(status=1, id=ctx.qa.id, login_user=ctx.actor)
    assert ctx.qa.status == QAStatus.FAILED.value and ctx.qa.remark == "previous failure"
    ctx.init_milvus.assert_not_called()
    ctx.persist.assert_not_called()
