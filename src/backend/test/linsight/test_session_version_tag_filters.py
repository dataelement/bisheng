"""F002 T003: deep research keeps the tag the user pinned on a knowledge space.

覆盖 AC: AC-04, AC-15
"""

from bisheng.api.v1.schema.chat_schema import APIChatCompletion, UseKnowledgeBaseParam
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion
from bisheng.workstation.domain.services import chat_service


def _data(ukb: UseKnowledgeBaseParam | None) -> APIChatCompletion:
    return APIChatCompletion(
        clientTimestamp="t",
        conversationId="chat-1",
        model="m",
        text="调研",
        task_mode=True,
        use_knowledge_base=ukb,
    )


def test_submit_carries_tag_filters():
    ukb = UseKnowledgeBaseParam(knowledge_space_ids=[12, 13], knowledge_space_tag_filters={12: 7})
    submit = chat_service._to_linsight_submit(_data(ukb))
    assert submit.knowledge_space_ids == [12, 13]
    assert submit.knowledge_space_tag_filters == {12: 7}


def test_submit_without_pinned_tag_is_none():
    assert (
        chat_service._to_linsight_submit(
            _data(UseKnowledgeBaseParam(knowledge_space_ids=[12]))
        ).knowledge_space_tag_filters
        is None
    )
    assert chat_service._to_linsight_submit(_data(None)).knowledge_space_tag_filters is None


def test_version_persists_tag_filters():
    column = LinsightSessionVersion.__table__.c.knowledge_space_tag_filters
    assert column.nullable
    version = LinsightSessionVersion(session_id="s", user_id=1, question="q", knowledge_space_tag_filters={12: 7})
    assert version.knowledge_space_tag_filters == {12: 7}
