"""History keeps stored provenance even when the answer has no inline markers."""

from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.chat_session.domain import chat
from bisheng.citation.domain.models.message_citation import MessageCitation, MessageCitationRelation
from bisheng.citation.domain.schemas.citation_schema import (
    RagCitationItemSchema,
    RagCitationPayloadSchema,
)
from bisheng.citation.domain.services.citation_registry_service import CitationRegistryService
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.message import ChatMessage
from bisheng.database.models.session import MessageSession


@pytest.mark.parametrize("audit", [False, True])
async def test_history_loads_page_citations_including_legacy_relations_and_strips_signed_urls(monkeypatch, audit):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(MessageCitation.__table__.create)
        await connection.run_sync(MessageCitationRelation.__table__.create)

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    payload = RagCitationPayloadSchema(
        knowledgeId=5,
        documentId=8,
        documentName="sample.txt",
        items=[RagCitationItemSchema(itemId="1", content="stored source")],
        previewUrl="https://storage.test/private?signature=old",
        downloadUrl="https://storage.test/private?signature=old",
        sourceUrl="https://storage.test/private",
    )
    with tenant_execution_scope(7):
        async with sessions() as session:
            # Message 10 has both a legacy owner and a relation to the same citation.
            # Message 11 reuses the citation; message 12 is not on this history page.
            session.add(
                MessageCitation(
                    tenant_id=7,
                    citation_id="knowledgesearch_one",
                    message_id=10,
                    chat_id="chat",
                    flow_id="flow",
                    citation_type="rag",
                    access_scope="shared",
                    source_payload=CitationRegistryService.dump_source_payload(payload),
                )
            )
            session.add(
                MessageCitation(
                    tenant_id=7,
                    citation_id="knowledgesearch_other",
                    message_id=12,
                    chat_id="other",
                    flow_id="flow",
                    citation_type="rag",
                    source_payload=CitationRegistryService.dump_source_payload(payload),
                )
            )
            session.add_all(
                [
                    MessageCitationRelation(tenant_id=7, message_id=message_id, citation_id="knowledgesearch_one")
                    for message_id in (10, 11)
                ]
            )
            await session.commit()

        messages = [
            ChatMessage(
                id=ident,
                user_id=22,
                tenant_id=7,
                chat_id="chat",
                flow_id="flow",
                is_bot=True,
                source=0,
                category="output_msg",
                type="over",
                message="answer without markers",
                create_time=datetime(2026, 12, 4),
            )
            for ident in (10, 11, 13)
        ]
        session_info = MessageSession(
            chat_id="chat",
            flow_id="flow",
            user_id=22,
            tenant_id=7,
            flow_type=10,
            flow_name="workflow",
        )
        monkeypatch.setattr("bisheng.core.database.get_async_db_session", sessions)
        monkeypatch.setattr(chat.MessageSessionDao, "async_get_one", AsyncMock(return_value=session_info))
        page = AsyncMock(return_value=messages)
        monkeypatch.setattr(chat.ChatMessageDao, "afilter_message_by_chat_id", page)
        monkeypatch.setattr(chat.UserDao, "aget_user", AsyncMock(return_value=SimpleNamespace(user_name="runner")))
        monkeypatch.setattr(
            "bisheng.api.v1.schema.chat_schema.rewrite_current_browser_object_text", lambda value: value
        )
        avatars = AsyncMock(return_value={})
        monkeypatch.setattr(chat, "read_visible_user_avatar_urls", avatars)
        result = await chat.ChatSessionService.get_chat_history("chat", "flow", "14", 3, include_audit_avatars=audit)

    await engine.dispose()
    assert [row.id for row in result] == [10, 11, 13]
    assert [row.source for row in result] == [0, 0, 0]
    assert result[2].citations == []
    for row in result[:2]:
        assert row.message == "answer without markers"
        assert [item["citationId"] for item in row.citations] == ["knowledgesearch_one"]
        source = row.citations[0]["sourcePayload"]
        assert source["documentName"] == "sample.txt" and source["items"][0]["content"] == "stored source"
        assert not any(key in source for key in ("previewUrl", "downloadUrl", "sourceUrl"))
    page.assert_awaited_once_with(chat_id="chat", flow_id="flow", message_id="14", page_size=3)
    assert avatars.await_count == int(audit)


async def test_history_citation_batches_bound_database_parameters_without_losing_messages():
    repository = SimpleNamespace(find_by_message_ids_grouped=AsyncMock(return_value={}))
    registry = CitationRegistryService(repository)
    ids = list(range(501))
    assert await registry.list_message_citations_grouped(ids) == {}
    batches = [call.args[0] for call in repository.find_by_message_ids_grouped.await_args_list]
    assert max(map(len, batches)) <= 200
    assert [ident for batch in batches for ident in batch] == ids
