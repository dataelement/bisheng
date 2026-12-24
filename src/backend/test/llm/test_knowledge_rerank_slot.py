"""F002 T002: the knowledge rerank model is a typed, admitted model-default slot.

覆盖 AC: AC-18, AC-26
"""

from bisheng.llm.domain.schemas import KnowledgeLLMConfig
from bisheng.llm.domain.services.default_reference_extractor import (
    extract_model_default_references,
    model_default_slot_types,
    project_model_default,
    validate_model_default_slots,
)
from bisheng.llm.domain.services.system_model_autofill import SLOTS


def test_rerank_slot_extracted():
    refs = extract_model_default_references("knowledge_llm", {"rerank_model_id": 7})
    assert [(r.slot_key, r.target.target_id) for r in refs] == [("rerank_model_id", "7")]


def test_rerank_slot_projection():
    payload = {"embedding_model_id": 1, "rerank_model_id": 7}
    projected = project_model_default("knowledge_llm", payload, ("rerank_model_id",))
    # Only the requested slot keeps its value; every other knowledge slot is blanked.
    assert projected["rerank_model_id"] == 7
    assert {k: v for k, v in projected.items() if k != "rerank_model_id"} == dict.fromkeys(
        set(projected) - {"rerank_model_id"}
    )
    assert project_model_default("knowledge_llm", payload, ("embedding_model_id",))["rerank_model_id"] is None
    # A slot that is registered statically is valid even when the tenant has not set it.
    validate_model_default_slots("knowledge_llm", ("rerank_model_id",), ())


def test_rerank_slot_type():
    assert model_default_slot_types("knowledge_llm", "rerank_model_id") == frozenset({"rerank"})


def test_rerank_unset_by_default():
    assert KnowledgeLLMConfig().rerank_model_id is None


def test_autofill_does_not_register_rerank():
    assert not any("rerank" in slot.id for slot in SLOTS)
