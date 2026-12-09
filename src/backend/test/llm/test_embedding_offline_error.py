"""Offline embedding configuration remains a structured, actionable error."""

from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.server import LlmModelOfflineError
from bisheng.llm.domain.llm.embedding import BishengEmbedding
from bisheng.llm.domain.models import LLMModel, LLMServer
from bisheng.llm.domain.services.llm import LLMService


@pytest.mark.parametrize("mode", ["sync", "async"])
async def test_offline_embedding_reports_provider_and_model_for_chunk_editing(monkeypatch, mode):
    model = LLMModel(
        id=22,
        server_id=11,
        model_name="example-embedding",
        model_type="embedding",
        online=False,
    )
    server = LLMServer(id=11, name="Embedding provider", type="openai")
    monkeypatch.setattr(BishengEmbedding, "get_model_server_info_sync", staticmethod(lambda _: (model, server)))
    monkeypatch.setattr(BishengEmbedding, "get_model_server_info", AsyncMock(return_value=(model, server)))

    with pytest.raises(LlmModelOfflineError) as caught:
        if mode == "sync":
            LLMService.get_bisheng_knowledge_embedding_sync(invoke_user_id=7, model_id=22)
        else:
            await LLMService.get_bisheng_knowledge_embedding(invoke_user_id=7, model_id=22)

    response = caught.value.return_resp_instance()
    assert response.status_code == 10012
    assert response.data["server_name"] == "Embedding provider"
    assert response.data["model_name"] == "example-embedding"
