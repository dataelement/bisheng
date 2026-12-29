"""Issue 163: observable provider batching, without network or persistence."""

import json
import math
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.embeddings import Embeddings

from bisheng.common.constants.enums.telemetry import StatusEnum
from bisheng.llm.domain import utils
from bisheng.llm.domain.const import LLMModelStatus
from bisheng.llm.domain.llm.embedding import (
    AzureOpenAIEmbeddings,
    BishengEmbedding,
    OpenAIEmbeddings,
    _get_azure_openai_params,
    _get_openai_params,
)


class RecordingEmbeddings(Embeddings):
    def __init__(self, *, fail_at=None, short_at=None, vector_for_text=None):
        self.calls = []
        self.fail_at = fail_at
        self.short_at = short_at
        self.vector_for_text = vector_for_text or (lambda text: [1.0, 0.0])

    def embed_documents(self, texts):
        self.calls.append(list(texts))
        if len(self.calls) == self.fail_at:
            raise RuntimeError("synthetic provider failure")
        vectors = [self.vector_for_text(text) for text in texts]
        return vectors[:-1] if len(self.calls) == self.short_at else vectors

    def embed_query(self, text):
        raise AssertionError("document embedding must not use query endpoint")


@pytest.fixture
def make_embedding(monkeypatch):
    quota = Mock()
    telemetry = Mock()
    status = Mock()
    monkeypatch.setattr(utils, "sync_bisheng_model_limit_check", quota)
    monkeypatch.setattr(utils, "upload_telemetry_log", telemetry)
    monkeypatch.setattr(BishengEmbedding, "sync_update_model_status", status)

    def make(**kwargs):
        provider = RecordingEmbeddings(**kwargs)
        model = BishengEmbedding.model_construct(embeddings=provider)
        object.__setattr__(model, "model_info", SimpleNamespace(model_type="embedding", name="synthetic"))
        return model, provider, quota, telemetry, status

    return make


def test_167_documents_are_split_before_provider_call(make_embedding):
    model, provider, quota, telemetry, status = make_embedding()
    texts = [f"synthetic chunk {index}" for index in range(167)]

    vectors = model.embed_documents(texts)

    sizes = [len(batch) for batch in provider.calls]
    assert all(size <= 32 for size in sizes), f"provider batch sizes {sizes}; maximum is 32"
    assert [text for batch in provider.calls for text in batch] == texts
    assert vectors == [[1.0, 0.0]] * len(texts)
    quota.assert_called_once()
    telemetry.assert_called_once()
    status.assert_called_once()
    assert telemetry.call_args.args[4] == StatusEnum.SUCCESS
    assert telemetry.call_args.kwargs["result"] == vectors
    status.assert_called_once_with(LLMModelStatus.NORMAL.value, "")


def test_ascii_escaped_json_budget_splits_unicode_input(make_embedding):
    model, provider, *_ = make_embedding()
    texts = ["中" * 11000, "文" * 11000, "tail"]

    model.embed_documents(texts)

    assert [text for batch in provider.calls for text in batch] == texts
    assert all(len(json.dumps(batch, ensure_ascii=True)) <= 128000 for batch in provider.calls)


def test_single_oversized_text_is_sent_unchanged_and_alone(make_embedding):
    model, provider, *_ = make_embedding()
    oversized = "中" * 22000
    texts = ["before", oversized, "after"]

    assert len(model.embed_documents(texts)) == 3

    assert [text for batch in provider.calls for text in batch] == texts
    assert [oversized] in provider.calls


def test_empty_documents_do_not_call_provider(make_embedding):
    model, provider, *_ = make_embedding()

    assert model.embed_documents([]) == []
    assert provider.calls == []


def test_later_provider_failure_propagates_without_partial_success(make_embedding):
    model, provider, quota, telemetry, status = make_embedding(fail_at=2)

    with pytest.raises(RuntimeError, match="synthetic provider failure"):
        model.embed_documents([str(index) for index in range(65)])

    assert len(provider.calls) == 2
    quota.assert_called_once()
    telemetry.assert_called_once()
    status.assert_called_once()
    assert telemetry.call_args.args[4] == StatusEnum.FAILED
    assert telemetry.call_args.kwargs["result"] is None
    status.assert_called_once_with(LLMModelStatus.ERROR.value, "synthetic provider failure")


def test_provider_vector_count_mismatch_fails_logical_call(make_embedding):
    model, provider, quota, telemetry, status = make_embedding(short_at=2)

    with pytest.raises(ValueError) as caught:
        model.embed_documents([str(index) for index in range(65)])

    assert len(provider.calls) == 2
    quota.assert_called_once()
    telemetry.assert_called_once()
    assert telemetry.call_args.args[4] == StatusEnum.FAILED
    assert telemetry.call_args.kwargs["result"] is None
    status.assert_called_once_with(LLMModelStatus.ERROR.value, str(caught.value))


@pytest.mark.parametrize("count,expected_sizes", [(1, [1]), (31, [31]), (32, [32]), (33, [32, 1])])
def test_small_batch_count_boundaries(make_embedding, count, expected_sizes):
    model, provider, *_ = make_embedding()
    texts = [str(index) for index in range(count)]

    assert model.embed_documents(texts) == [[1.0, 0.0]] * count
    assert [len(batch) for batch in provider.calls] == expected_sizes
    assert [text for batch in provider.calls for text in batch] == texts


@pytest.mark.parametrize("first_is_unit", [False, True])
def test_distinct_vectors_keep_input_order_and_existing_normalization(make_embedding, first_is_unit):
    def vector_for_text(text):
        index = int(text)
        if first_is_unit and index == 0:
            return [1.0, 0.0]
        return [float(index + 2), 1.0]

    model, provider, *_ = make_embedding(vector_for_text=vector_for_text)
    texts = [str(index) for index in range(65)]

    vectors = model.embed_documents(texts)

    assert [len(batch) for batch in provider.calls] == [32, 32, 1]
    assert [text for batch in provider.calls for text in batch] == texts
    assert len(vectors) == len(texts)
    for text, actual in zip(texts, vectors, strict=True):
        expected = vector_for_text(text)
        # Preserve the existing whole-call rule: normalize all only if the
        # first returned vector is not unit length, rather than per batch.
        if not first_is_unit:
            norm = math.hypot(*expected)
            expected = [value / norm for value in expected]
        assert actual == pytest.approx(expected), f"vector no longer corresponds to input {text}"


@pytest.mark.parametrize("escaped_character", ['"', "\\", "\n"])
def test_json_escaping_counts_toward_input_budget(make_embedding, escaped_character):
    model, provider, *_ = make_embedding()
    texts = [escaped_character * 33000, escaped_character * 33000]
    assert len(json.dumps(texts, ensure_ascii=True)) > 128000
    assert sum(len(text) for text in texts) < 128000

    assert len(model.embed_documents(texts)) == len(texts)

    assert provider.calls == [[texts[0]], [texts[1]]]
    assert all(len(json.dumps(batch, ensure_ascii=True)) <= 128000 for batch in provider.calls)


def test_real_openai_sdk_preserves_167_full_texts_over_mock_http(make_embedding):
    texts = [f'chunk {index}: 中文 "quoted" \\ path\n' + "payload " * 200 for index in range(167)]
    requests = []
    positions = {text: index for index, text in enumerate(texts)}

    def respond(request):
        body = json.loads(request.content)
        inputs = body["input"]
        requests.append(inputs)
        assert all(isinstance(text, str) for text in inputs)
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "synthetic-embedding",
                "data": [
                    {"object": "embedding", "index": index, "embedding": [float(positions[text] + 2), 1.0]}
                    for index, text in enumerate(inputs)
                ],
                "usage": {"prompt_tokens": 0, "total_tokens": 0},
            },
        )

    params = _get_openai_params(
        {"model": "synthetic-embedding"},
        {"api_key": "synthetic-key", "base_url": "https://embedding.invalid/v1"},
        {},
    )
    assert params["check_embedding_ctx_length"] is False
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        sdk = OpenAIEmbeddings(**params, http_client=client, max_retries=0)
        assert sdk.check_embedding_ctx_length is False
        model, *_ = make_embedding()
        model.embeddings = sdk

        vectors = model.embed_documents(texts)

    assert [len(batch) for batch in requests] == [32, 32, 32, 32, 32, 7]
    assert [text for batch in requests for text in batch] == texts
    assert all(len(json.dumps(batch, ensure_ascii=True)) <= 128000 for batch in requests)
    assert len(vectors) == len(texts)
    for index, vector in enumerate(vectors):
        norm = math.hypot(index + 2, 1)
        assert vector == pytest.approx([(index + 2) / norm, 1 / norm])


def test_real_azure_sdk_can_expand_outer_batches_into_more_than_32_token_inputs(make_embedding, monkeypatch):
    """The adapter caps documents, not Azure SDK-internal token chunks/HTTP inputs.

    Keep the real SDK token-splitting/reassembly path, with an offline synthetic
    encoder so the test cannot download a tokenizer. No Azure config is changed.
    """
    import tiktoken

    monkeypatch.setattr(
        tiktoken,
        "encoding_for_model",
        lambda name: SimpleNamespace(encode_ordinary=lambda text: list(text.encode("ascii"))),
    )
    outer_calls = []
    http_inputs = []
    original_embed_documents = AzureOpenAIEmbeddings.embed_documents

    def record_outer(self, texts, *args, **kwargs):
        outer_calls.append(list(texts))
        return original_embed_documents(self, texts, *args, **kwargs)

    monkeypatch.setattr(AzureOpenAIEmbeddings, "embed_documents", record_outer)

    def respond(request):
        inputs = json.loads(request.content)["input"]
        http_inputs.append(inputs)
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "synthetic-embedding",
                "data": [
                    {"object": "embedding", "index": index, "embedding": [1.0, 0.0]} for index in range(len(inputs))
                ],
                "usage": {"prompt_tokens": 0, "total_tokens": 0},
            },
        )

    params = _get_azure_openai_params(
        {"model": "synthetic-embedding"},
        {
            "azure_endpoint": "https://azure-embedding.invalid",
            "openai_api_key": "synthetic-key",
            "openai_api_version": "2024-02-01",
        },
        {},
    )
    assert "check_embedding_ctx_length" not in params
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        # A small context exercises SDK-internal splitting with a tiny fixture.
        sdk = AzureOpenAIEmbeddings(**params, http_client=client, max_retries=0, embedding_ctx_length=2)
        assert sdk.check_embedding_ctx_length is True
        model, *_ = make_embedding()
        model.embeddings = sdk
        texts = [f"{index:03d}" for index in range(33)]

        assert model.embed_documents(texts) == [[1.0, 0.0]] * len(texts)

    assert [len(batch) for batch in outer_calls] == [32, 1]
    assert [text for batch in outer_calls for text in batch] == texts
    assert [len(batch) for batch in http_inputs] == [64, 2]
    assert all(isinstance(tokens, list) for batch in http_inputs for tokens in batch)
