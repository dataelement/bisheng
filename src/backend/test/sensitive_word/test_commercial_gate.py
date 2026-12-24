"""Content safety is commercial-only for channel articles and knowledge-space file parsing."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.documents import Document

from bisheng.channel.domain.services.channel_service import ChannelService
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.knowledge.rag.knowledge_file_pipeline import KnowledgeFilePipeline
from bisheng.knowledge.rag.pipeline.transformer.content_safety import ContentSafetyTransformer
from bisheng.sensitive_word.domain.schemas import SensitiveWordBusinessType, SensitiveWordPolicyPayload
from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService

GET_POLICY = "bisheng.sensitive_word.domain.models.sensitive_word_policy.SensitiveWordPolicyDao.get_policy"
DAO = "bisheng.sensitive_word.domain.services.sensitive_word_policy_service.SensitiveWordPolicyDao"
BUSINESS_TYPES = [SensitiveWordBusinessType.CHANNEL_ARTICLE, SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE]


def _stored_policy():
    return SimpleNamespace(
        enabled=True,
        words_types=["custom"],
        custom_words="拦截词",
        auto_reply="命中",
        extra_config={},
    )


@pytest.fixture
def open_source(monkeypatch):
    monkeypatch.delenv("BISHENG_PRO", raising=False)


@pytest.fixture
def stored_policy(monkeypatch):
    calls = []

    def get_policy(**kwargs):
        calls.append(kwargs)
        return _stored_policy()

    monkeypatch.setattr(GET_POLICY, get_policy)
    return calls


def _article():
    return SimpleNamespace(title="标题", content="正文含拦截词", sensitive_review=None)


async def _review_channel_article(monkeypatch):
    monkeypatch.setattr(ChannelService, "_current_tenant_id", staticmethod(lambda _u: 1))
    monkeypatch.setattr(ChannelService, "_can_view_sensitive_article", AsyncMock(return_value=False))
    article = _article()
    await ChannelService.apply_article_sensitive_reviews([article], SimpleNamespace())
    return article.sensitive_review


def _knowledge_pipeline():
    pipeline = object.__new__(KnowledgeFilePipeline)
    pipeline.db_file = SimpleNamespace(tenant_id=1)
    return pipeline


async def test_channel_article_not_reviewed_in_open_source(monkeypatch, open_source, stored_policy):
    review = await _review_channel_article(monkeypatch)
    assert review.enabled is False
    assert review.violated is False
    assert review.can_view is True
    assert stored_policy == []  # stored policy is neither read nor changed


async def test_channel_article_reviewed_in_commercial(monkeypatch, stored_policy):
    review = await _review_channel_article(monkeypatch)
    assert review.enabled is True
    assert review.violated is True
    assert review.can_view is False


def test_knowledge_file_parse_skips_content_safety_in_open_source(open_source, stored_policy):
    assert _knowledge_pipeline()._init_content_safety_transformers() == []
    docs = [Document(page_content="这里包含拦截词")]
    assert ContentSafetyTransformer(tenant_id=1).transform_documents(docs) == docs
    assert stored_policy == []


def test_knowledge_file_parse_checks_content_in_commercial(stored_policy):
    transformers = _knowledge_pipeline()._init_content_safety_transformers()
    assert [type(t) for t in transformers] == [ContentSafetyTransformer]


@pytest.mark.parametrize("business_type", BUSINESS_TYPES)
async def test_open_source_cannot_read_or_write_policy(monkeypatch, open_source, business_type):
    dao = SimpleNamespace(aget_policy=AsyncMock(), aupsert_policy=AsyncMock())
    monkeypatch.setattr(DAO, dao)
    user = SimpleNamespace(user_id=7, tenant_id=1, user_name="admin")
    with pytest.raises(UnAuthorizedError):
        await SensitiveWordPolicyService.aget_policy(user, business_type)
    with pytest.raises(UnAuthorizedError):
        await SensitiveWordPolicyService.aupsert_policy(
            user, business_type, SensitiveWordPolicyPayload(enabled=True, words_types=["custom"], custom_words="x")
        )
    dao.aget_policy.assert_not_awaited()
    dao.aupsert_policy.assert_not_awaited()


@pytest.mark.parametrize("business_type", BUSINESS_TYPES)
async def test_commercial_can_write_policy(monkeypatch, business_type):
    monkeypatch.setattr(SensitiveWordPolicyService, "_current_tenant_id", staticmethod(lambda _u: 1))
    saved = SimpleNamespace(
        tenant_id=1,
        business_type=business_type.value,
        scope_type="tenant",
        scope_id="1",
        enabled=True,
        words_types=["custom"],
        custom_words="x",
        auto_reply="命中",
        extra_config={},
    )
    dao = SimpleNamespace(aupsert_policy=AsyncMock(return_value=saved))
    monkeypatch.setattr(DAO, dao)
    monkeypatch.setattr("bisheng.api.services.audit_log.AuditLogService.record", lambda **_k: None)
    resp = await SensitiveWordPolicyService.aupsert_policy(
        SimpleNamespace(user_id=7, tenant_id=1, user_name="admin"),
        business_type,
        SensitiveWordPolicyPayload(enabled=True, words_types=["custom"], custom_words="x", auto_reply="命中"),
    )
    dao.aupsert_policy.assert_awaited_once()
    assert resp.enabled is True
