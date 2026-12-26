from datetime import datetime

from sqlmodel import Session, create_engine

from bisheng.chat_session.domain.repositories import search as repo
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
    assert not repo.refresh(user)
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
    assert repo.search(user, "work", 0)["indexing"]
    repo.refresh(user)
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
    monkeypatch.setattr(service, "_resolve_leaf_tenant_id", lambda user: user.tenant_id)
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(tenant_id=1, user_id=1)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    client = TestClient(app)
    with Session(engine) as db:
        for idx in range(21):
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
    recent = client.post("/chat/search", json={}).json()["data"]
    assert len(recent["items"]) == 10
    assert len(client.post("/chat/search", json={"keyword": "budget", "offset": 20}).json()["data"]["items"]) == 1
    page = client.post("/chat/search", json={"keyword": "ALLOWANCE"}).json()["data"]
    assert page["total"] == 1 and page["items"][0]["target"] == "v:old"
    payload = {"chat_id": "1", "target": "v:old"}
    assert client.post("/chat/locate", json=payload).json()["data"]["items"][0]["text"].endswith("Travel allowance")
    user.tenant_id = 2
    assert not client.post("/chat/locate", json=payload).json().get("data")
    assert client.post("/chat/search", json={"keyword": "budget"}).json()["data"]["items"] == []


def test_polling_does_not_start_overlapping_backfills(monkeypatch):
    from bisheng.chat_session.domain.services import conversation_search as service

    subject = service.SessionSubject.natural_person(tenant_id=11, user_id=7)
    calls = []

    def refresh(owner, limit):
        calls.append(owner)
        if len(calls) == 1:
            service.backfill(owner)
        return False

    monkeypatch.setattr(service.search, "refresh", refresh)
    service.backfill(subject)
    service.backfill(subject)
    assert calls == [subject, subject]
