import json
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlmodel import Session, SQLModel, create_engine

from bisheng.chat_session.application.chat.client import ChatClient
from bisheng.database.models import message as model


async def test_reconnect_loads_whole_tool_rich_rounds_in_stable_order(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'history.sqlite'}")
    SQLModel.metadata.create_all(engine, tables=[model.ChatMessage.__table__])
    same_second = datetime(2026, 12, 1)
    rows = [("question", json.dumps({"input": "q"}))]
    for index in range(25):
        call = AIMessage(content="", tool_calls=[{"id": str(index), "name": "tool", "args": {}}])
        reply = ToolMessage(content="result", tool_call_id=str(index))
        rows.extend([("tool_call", call.model_dump_json()), ("tool_result", reply.model_dump_json())])
    rows.append(("answer", "final"))
    with Session(engine) as session:
        for category, content in rows:
            session.add(
                model.ChatMessage(
                    is_bot=category != "question",
                    flow_id="app",
                    chat_id="chat",
                    user_id=7,
                    tenant_id=1,
                    category=category,
                    message=content,
                    type="over",
                    create_time=same_second,
                )
            )
        session.commit()

    @contextmanager
    def sessions():
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(model, "get_sync_db_session", sessions)
    client = ChatClient.__new__(ChatClient)
    client.chat_id, client.chat_history, client.latest_history_num = "chat", [], 10
    await client._init_chat_history_in_scope()
    restored = await client.get_latest_history()
    assert len(client.chat_history) == 52
    assert isinstance(restored[0], HumanMessage) and restored[0].content == "q"
    assert len([item for item in restored if isinstance(item, ToolMessage)]) == 25
    assert restored[-1].content == "final"
    engine.dispose()


async def test_assistant_reply_preserves_json_and_notices_in_existing_metadata():
    client = ChatClient.__new__(ChatClient)
    client.client_key, client.client_id, client.chat_id, client.user_id = "key", "app", "chat", 7
    client.gpts_agent = SimpleNamespace(runtime_warnings=["notice"])
    client.send_json = AsyncMock()
    await client.send_response("answer", "end_cover", '{"ok":true}')
    response = client.send_json.await_args.args[0]
    assert json.loads(response.message) == {"ok": True}
    assert json.loads(response.extra) == {"client_key": "key", "answer_format": "text", "runtime_warnings": ["notice"]}
