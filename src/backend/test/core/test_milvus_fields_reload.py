"""Regression tests for the concurrent-metadata-loss bug.

When several files are uploaded concurrently to a *new* knowledge base, only the
worker that first creates the collection builds its `self.fields` snapshot from
the freshly-created collection. Every other worker constructed its Milvus
instance while the collection still did not exist, so its `self.fields` stayed
empty. langchain-milvus only re-extracts fields inside `_init`, which runs solely
when the collection is *absent* -- so once a peer creates the collection, the
waiting workers keep an empty `self.fields` and `_prepare_insert_list` silently
drops every metadata field (e.g. the non-nullable `document_id`), making the
insert fail and the file land in a terminal FAILED state.

The wrapper must refresh immediately before metadata serialization: a peer can
create the collection during embedding, after `add_texts` has already started.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from langchain_core.embeddings import Embeddings
from pymilvus import MilvusException

from bisheng.core.vectorstore import milvus as milvus_module
from bisheng.core.vectorstore.milvus import Milvus


def _make_store(*, fields, collection_exists):
    store = object.__new__(Milvus)
    store.fields = list(fields)
    store.collection_name = "kb_99"
    # `client` is a read-only property backed by `_milvus_client`.
    store._milvus_client = SimpleNamespace(has_collection=lambda name: collection_exists)
    return store


def test_ensure_fields_loaded_reextracts_when_empty_and_collection_exists():
    store = _make_store(fields=[], collection_exists=True)

    def fake_extract():
        store.fields.extend(["pk", "text", "vector", "document_id", "knowledge_id"])

    store._extract_fields = fake_extract

    store._ensure_fields_loaded()

    assert "document_id" in store.fields


def test_ensure_fields_loaded_is_noop_when_fields_already_populated():
    populated = ["pk", "text", "vector", "document_id"]
    store = _make_store(fields=populated, collection_exists=True)
    calls = []
    store._extract_fields = lambda: calls.append(1)

    store._ensure_fields_loaded()

    assert calls == []
    assert store.fields == populated


def test_ensure_fields_loaded_is_noop_when_collection_missing():
    store = _make_store(fields=[], collection_exists=False)
    calls = []
    store._extract_fields = lambda: calls.append(1)

    store._ensure_fields_loaded()

    assert calls == []
    assert store.fields == []


def test_serialization_reloads_empty_fields_before_insert(monkeypatch):
    observed = {}

    def fake_super_prepare(self, *args, **kwargs):
        observed["fields_at_insert"] = list(self.fields)
        return [{"document_id": 1}]

    monkeypatch.setattr(milvus_module._LangchainMilvus, "_prepare_insert_list", fake_super_prepare)

    store = _make_store(fields=[], collection_exists=True)

    def fake_extract():
        store.fields.append("document_id")

    store._extract_fields = fake_extract

    store._prepare_insert_list(texts=["hello"], embeddings=[[[0.1, 0.2]]], metadatas=[{"document_id": 1}])

    assert "document_id" in observed["fields_at_insert"]


def _late_collection_store(state=None, embedding_gate=None):
    """A peer creates the collection while this worker is computing embeddings."""
    if state is None:
        state = SimpleNamespace(exists=False, inserted=[])

    class PeerCreatingEmbeddings(Embeddings):
        def embed_documents(self, texts):
            if embedding_gate is not None:
                embedding_gate.wait(timeout=5)
            state.exists = True
            return [[0.1, 0.2] for _ in texts]

        def embed_query(self, text):
            raise NotImplementedError

    def insert(collection_name, data, **kwargs):
        for item in data:
            if "file_id" not in item:
                raise MilvusException(message="Insert missed an field `file_id`")
        state.inserted.extend(data)
        return {"ids": [str(item["file_id"]) for item in data]}

    async def aexists(name):
        return state.exists

    async def ainsert(*args, **kwargs):
        return insert(*args, **kwargs)

    store = _make_store(fields=[], collection_exists=False)
    store._milvus_client = SimpleNamespace(has_collection=lambda name: state.exists, insert=insert)
    store._async_milvus_client = SimpleNamespace(has_collection=aexists, insert=ainsert)
    store.embedding_func = PeerCreatingEmbeddings()
    store.auto_id = True
    store._text_field = "text"
    store._metadata_field = None
    store.enable_dynamic_field = False
    store._vector_fields_from_embedding = ["vector"]
    store.timeout = None
    store._extract_fields = lambda: store.fields.extend(["pk", "text", "vector", "file_id", "knowledge_id"])
    return store, state


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_qa_metadata_survives_collection_created_during_embedding(asynchronous):
    store, state = _late_collection_store()
    metadata = [{"file_id": 81, "knowledge_id": "9"}, {"file_id": 82, "knowledge_id": "9"}]
    if asynchronous:
        ids = await store.aadd_texts(["question one", "question two"], metadatas=metadata)
    else:
        ids = store.add_texts(["question one", "question two"], metadatas=metadata)
    assert ids == ["81", "82"]
    assert [{key: row[key] for key in ("file_id", "knowledge_id")} for row in state.inserted] == metadata


def test_concurrent_first_qa_batch_preserves_every_record():
    state = SimpleNamespace(exists=False, inserted=[])
    gate = Barrier(8)
    stores = [_late_collection_store(state, gate)[0] for _ in range(8)]

    def add_qa(index):
        return stores[index].add_texts([f"question {index}"], metadatas=[{"file_id": index + 1, "knowledge_id": "9"}])

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(add_qa, range(8)))
    assert ids == [[str(index + 1)] for index in range(8)]
    assert {row["file_id"] for row in state.inserted} == set(range(1, 9))
    assert all(row["knowledge_id"] == "9" for row in state.inserted)


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_precomputed_qa_embeddings_load_fields_before_inserting(asynchronous):
    store, state = _late_collection_store()
    state.exists = True
    kwargs = {"texts": ["question"], "embeddings": [[0.1, 0.2]], "metadatas": [{"file_id": 81}]}
    if asynchronous:
        ids = await store.aadd_embeddings(**kwargs)
    else:
        ids = store.add_embeddings(**kwargs)
    assert ids == ["81"]
    assert state.inserted[0]["file_id"] == 81


def test_schema_read_failure_stops_before_metadata_is_dropped():
    store, state = _late_collection_store()
    state.exists = True

    def unavailable():
        raise MilvusException(message="schema unavailable")

    store._extract_fields = unavailable
    with pytest.raises(MilvusException, match="schema unavailable"):
        store.add_embeddings(texts=["question"], embeddings=[[0.1, 0.2]], metadatas=[{"file_id": 81}])
    assert state.inserted == []
