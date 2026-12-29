from datetime import datetime

from sqlalchemy import delete, event, update
from sqlmodel import Session, create_engine

from bisheng.chat_session.domain.repositories import search as repo
from bisheng.chat_session.domain.repositories import search_index as index
from bisheng.chat_session.domain.services import search_events as events
from bisheng.chat_session.domain.services.search_text import visible_text
from bisheng.chat_session.domain.session_subject import SessionSubject


def test_visible():
    assert visible_text("agent_answer", '{"msg":"<think>secret</think>ok","events":["secret"]}') == "ok"
    assert visible_text("question", '{"query":"hello","files":["hidden"]}') == "hello"
    assert visible_text("agent_tool_call", "secret") == ""


def test_window(monkeypatch):
    engine = create_engine("sqlite://")
    for model in [repo.Chat, repo.Message, repo.Text, repo.Version, repo.Project, repo.Membership]:
        model.__table__.create(engine)
    monkeypatch.setattr(repo, "get_sync_db_session", lambda: Session(engine))
    monkeypatch.setattr(index, "get_sync_db_session", lambda: Session(engine))
    now = datetime(2025, 2, 2)
    user = SessionSubject.natural_person(tenant_id=1, user_id=1)
    with Session(engine) as db:
        for idx in range(1, 9):
            db.add(
                repo.Chat(
                    chat_id=str(idx),
                    tenant_id=2 if idx == 7 else 1,
                    user_id=2 if idx == 6 else 1,
                    name="work" if idx == 1 else "test",
                    is_delete=idx == 5,
                    flow_type=[0, 5, 10, 15, 20, 15, 15, 15, 30][idx],
                    update_time=now,
                    create_time=now,
                )
            )
        db.add(repo.Project(id="p", tenant_id=1, user_id=1, name="Travel"))
        db.add(repo.Membership(tenant_id=1, user_id=1, chat_id="2", project_id="p"))
        for i in range(1, 105):
            db.add(
                repo.Message(
                    id=i,
                    is_bot=True,
                    source=0,
                    flow_id="flow",
                    tenant_id=1,
                    user_id=1,
                    chat_id="2",
                    category="output_msg",
                    type="end",
                    message='{"msg":"Work_%"}' if i in (1, 50) else "test",
                    create_time=now,
                )
            )
        db.commit()
    seen = []
    event.listen(engine, "before_cursor_execute", lambda conn, cur, sql, *args: seen.append(sql.lower()))
    assert len(repo.search(user, "", 0)["items"]) == 4
    assert repo.search(user, "work", 0)["items"][0]["target"] is None
    assert not any("chatmessage" in sql or "linsight_session_version" in sql or "max(" in sql for sql in seen)
    assert index.reconcile_batch(1, limit=2) == "2"
    assert index.reconcile_batch(1, "2") is None
    seen.clear()
    assert index.reconcile_batch(1) is None
    assert not any(sql.startswith(("insert", "delete", "update")) for sql in seen)
    assert len(repo.search(user, "", 0)["items"]) == 4
    hits = repo.search(user, "WORK", 0)["items"]
    assert [h["chat_id"] for h in hits] == ["1", "2"]
    assert hits[1]["target"] == "50"
    assert hits[1]["project"] == "Travel" and not hits[0]["project"]
    assert repo.search(user, "_%", 0)["total"] == 1
    assert repo.search(user, "_x", 0)["total"] == 0
    page = repo.locate(user, "2", "50", "around")
    assert len(page["items"]) == 41 and page["items"][20]["id"] == "50"
    assert repo.locate(user, "2", page["older"], "older")["items"][-1]["id"] == "29"
    assert repo.locate(user, "2", page["newer"], "newer")["items"][0]["id"] == "71"
    assert not repo.locate(SessionSubject.natural_person(tenant_id=1, user_id=2), "2", "50", "around")

    with Session(engine) as db:
        db.add(
            repo.Message(
                id=105,
                tenant_id=1,
                user_id=1,
                chat_id="2",
                flow_id="flow",
                category="answer",
                type="end",
                message="Work",
                is_bot=True,
                create_time=now,
            )
        )
        db.commit()
    index.update_messages(2, "2", ["105"])
    assert repo.search(user, "work", 0)["items"][1]["target"] == "50"
    index.update_messages(1, "2", ["105"])
    assert repo.search(user, "work", 0)["items"][1]["target"] == "105"
    with Session(engine) as db:
        db.delete(db.get(repo.Message, 105))
        db.commit()
    assert repo.locate(user, "2", "105", "around") is None


def test_http_search_and_history(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.pool import StaticPool

    from bisheng.chat_session.api.endpoints.search import UserPayload, router
    from bisheng.chat_session.domain.services import conversation_search as service

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for model in [repo.Chat, repo.Message, repo.Text, repo.Version, repo.Project, repo.Membership]:
        model.__table__.create(engine)
    monkeypatch.setattr(repo, "get_sync_db_session", lambda: Session(engine))
    monkeypatch.setattr(index, "get_sync_db_session", lambda: Session(engine))
    monkeypatch.setattr(service, "_resolve_leaf_tenant_id", lambda user: user.tenant_id)
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(tenant_id=1, user_id=1)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    client = TestClient(app)
    with Session(engine) as db:
        for idx in range(31):
            db.add(repo.Chat(chat_id=str(idx), tenant_id=1, user_id=1, flow_type=20, name="budget"))
        db.add(
            repo.Version(
                id="old",
                tenant_id=1,
                user_id=1,
                session_id="1",
                question="cost",
                output_result={"answer": "Travel allowance"},
            )
        )
        db.commit()
    assert index.reconcile_batch(1) is None
    monkeypatch.setattr(
        service, "get_redis_client_sync", lambda: SimpleNamespace(connection=SimpleNamespace(exists=lambda key: 0))
    )
    recent = client.post("/chat/search", json={}).json()["data"]
    assert len(recent["items"]) == 10 and recent["next"] == 10 and recent["total"] == 31
    second = client.post("/chat/search", json={"keyword": "  ", "offset": recent["next"]}).json()["data"]
    assert len(second["items"]) == 20 and second["next"] == 30
    last = client.post("/chat/search", json={"offset": second["next"]}).json()["data"]
    assert len(last["items"]) == 1 and last["next"] is None
    recent_ids = [hit["chat_id"] for batch in (recent, second, last) for hit in batch["items"]]
    assert set(recent_ids) == {str(i) for i in range(31)}
    matches = client.post("/chat/search", json={"keyword": "budget"}).json()["data"]
    assert len(matches["items"]) == 20 and matches["next"] == 20
    rest = client.post("/chat/search", json={"keyword": "budget", "offset": matches["next"]}).json()["data"]
    assert len(rest["items"]) == 11 and rest["next"] is None
    assert [hit["chat_id"] for hit in matches["items"] + rest["items"]] == recent_ids
    page = client.post("/chat/search", json={"keyword": "ALLOWANCE"}).json()["data"]
    assert page["total"] == 1 and page["items"][0]["target"] == "v:old"
    payload = {"chat_id": "1", "target": "v:old"}
    assert client.post("/chat/locate", json=payload).json()["data"]["items"][0]["text"].endswith("Travel allowance")
    user.tenant_id = 2
    assert not client.post("/chat/locate", json=payload).json().get("data")
    assert client.post("/chat/search", json={"keyword": "budget"}).json()["data"]["items"] == []


def test_commit_hooks(monkeypatch):
    class Writer(Session):
        pass

    events.register_search_events(Writer)
    events.register_search_events(Writer)
    engine = create_engine("sqlite://")
    for model in [repo.Chat, repo.Message, repo.Text, repo.Version]:
        model.__table__.create(engine)
    monkeypatch.setattr(index, "get_sync_db_session", lambda: Session(engine))
    calls = []
    monkeypatch.setattr(events, "_submit", lambda *args: calls.append(args))

    def message(i):
        return repo.Message(
            id=i,
            tenant_id=1,
            user_id=1,
            chat_id="a",
            flow_id="f",
            category="answer",
            type="end",
            message="before",
            is_bot=True,
        )

    with Writer(engine) as db:
        db.add(repo.Chat(chat_id="a", tenant_id=1, user_id=1, flow_type=15))
        db.add(message(1))
        db.flush()
        db.rollback()
        assert not calls
        db.add(repo.Chat(chat_id="a", tenant_id=1, user_id=1, flow_type=15))
        db.add(message(2))
        db.flush()
        savepoint = db.begin_nested()
        db.add(message(3))
        db.flush()
        savepoint.rollback()
        with db.begin_nested():
            db.add(message(4))
        assert not calls
        db.commit()
        assert calls == [(1, "a", ["2", "4"])]
        index.update_messages(*calls.pop())
        db.exec(update(repo.Message).where(repo.Message.id == 2).values(message="after"))
        db.commit()
        assert calls == [(1, "a", ["2"])]
        index.update_messages(*calls.pop())
        assert db.get(repo.Text, (1, 1, "a", "2")).body == "after"
        assert db.get(repo.Text, (1, 1, "a", "4")).body == "before"
        db.exec(delete(repo.Message).where(repo.Message.id == 2))
        db.commit()
        index.update_messages(*calls.pop())
        assert db.get(repo.Text, (1, 1, "a", "2")) is None
        db.add(repo.Version(id="v", session_id="b", tenant_id=1, user_id=1, question="hello"))
        db.commit()
        assert calls == [(1, "b", [])]


async def test_async_commit_indexing(tmp_path, monkeypatch):
    from threading import Event

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.core.context.tenant import get_current_tenant_id

    class Writer(Session):
        pass

    events.register_search_events(Writer)
    path = tmp_path / "index.db"
    engine = create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    for model in [repo.Chat, repo.Message, repo.Text, repo.Version, repo.Project, repo.Membership]:
        model.__table__.create(engine)
    monkeypatch.setattr(index, "get_sync_db_session", lambda: Session(engine))
    monkeypatch.setattr(repo, "get_sync_db_session", lambda: Session(engine))
    done = Event()
    contexts = []

    def update_index(*args):
        contexts.append(get_current_tenant_id())
        index.update_messages(*args)
        done.set()

    monkeypatch.setattr(events, "update_messages", update_index)
    async with AsyncSession(async_engine, sync_session_class=Writer) as db:
        db.add(repo.Chat(chat_id="ask", tenant_id=7, user_id=3, flow_type=5))
        db.add(
            repo.Message(
                tenant_id=7,
                user_id=3,
                chat_id="ask",
                flow_id="f",
                category="agent_answer",
                type="end",
                message='{"msg":"hello"}',
                is_bot=True,
            )
        )
        await db.flush()
        assert not done.is_set()
        await db.commit()
    assert done.wait(5)
    assert contexts == [7]
    user = SessionSubject.natural_person(tenant_id=7, user_id=3)
    assert repo.search(user, "hello", 0)["items"][0]["target"] == "1"
    await async_engine.dispose()
    engine.dispose()


def test_cursor_retry_and_complete(monkeypatch):
    from unittest.mock import MagicMock

    import pytest

    from bisheng.worker import conversation_search as worker

    redis = MagicMock()
    store = {}
    redis.get.side_effect = store.get
    redis.set.side_effect = lambda key, value, **kw: store.update({key: value})
    redis.exists.side_effect = lambda key: key in store
    redis.delete.side_effect = lambda key: store.pop(key, None)
    responses = iter(["a", RuntimeError("failed"), "b", None])
    seen = []

    def refresh(tenant, cursor):
        seen.append((tenant, cursor))
        result = next(responses)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(worker, "reconcile_batch", refresh)
    with pytest.raises(RuntimeError):
        worker.advance(redis, 7)
    assert store["chat:index:7:backfill"] == 1
    worker.advance(redis, 7)
    worker.advance(redis, 7)
    assert seen == [(7, None), (7, "a"), (7, "a"), (7, "b")]
    assert store == {"chat:index:7:complete": 1, "chat:index:7:pause": 1}


def test_history_job_isolates_tenants(monkeypatch):
    from unittest.mock import Mock

    import pytest
    from sqlalchemy.exc import SQLAlchemyError

    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.worker import conversation_search as worker
    from bisheng.worker.config import beat_schedule

    visited = []

    def advance(redis, tenant):
        visited.append((tenant, get_current_tenant_id()))
        if tenant == 1:
            raise SQLAlchemyError("failed")

    monkeypatch.setattr(worker, "get_redis_client_sync", Mock())
    monkeypatch.setattr(worker, "run_async_task", lambda fn: [1, 2])
    monkeypatch.setattr(worker, "advance", advance)
    assert beat_schedule["chat-index-history"]["task"] == "chat.index_history"
    with pytest.raises(ExceptionGroup):
        worker.index_history.run()
    assert visited == [(1, 1), (2, 2)]
