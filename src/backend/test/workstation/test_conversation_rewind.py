"""Rewind endpoint and storage cleanup for editing an old workbench message."""

from __future__ import annotations

import fnmatch
import json
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.exceptions import HTTPException
from fastapi.responses import ORJSONResponse
from sqlmodel import Session, create_engine, select

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.database.models import message as message_module
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.linsight.domain.models import linsight_session_version as version_module
from bisheng.linsight.domain.models.linsight_execute_task import ExecuteTaskTypeEnum, LinsightExecuteTask
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion, LinsightSessionVersionDao
from bisheng.linsight.domain.services.checkpointer import PlainRedisCheckpointer
from bisheng.workstation.api.endpoints import chat as chat_endpoint
from bisheng.workstation.domain.services import conversation_rewind, run_send
from bisheng.workstation.domain.services.run_lease import (
    FIELD_LEASE_UNTIL,
    FIELD_PROFILE,
    FIELD_RUN_ID,
    FIELD_STATUS,
    state_key,
)

OWNER = 7
TENANT = 3
CID = "conv-rewind-1"
PREFIX = "/api/v1/workstation"
REWIND = f"{PREFIX}/conversations/{CID}/messages/3/rewind"


def _handle(_req, exc):
    if isinstance(exc, HTTPException):
        return ORJSONResponse(content={"status_code": exc.status_code, "status_message": exc.detail})
    return ORJSONResponse(content={"status_code": exc.code, "status_message": exc.message})


def _row(
    message_id: int,
    *,
    chat_id: str = CID,
    is_bot: bool = False,
    category: str = "question",
    extra: str = "{}",
) -> ChatMessage:
    return ChatMessage(
        id=message_id,
        chat_id=chat_id,
        user_id=OWNER,
        is_bot=is_bot,
        category=category,
        type="over",
        flow_id="",
        message=json.dumps({"query": f"q{message_id}"}) if not is_bot else f"a{message_id}",
        extra=extra,
        tenant_id=TENANT,
        create_time=datetime(2026, 12, 1),
        update_time=datetime(2026, 12, 1),
    )


class _MemoryRedis:
    def __init__(self):
        self.values: dict[str, Any] = {}
        self.hashes: dict[str, dict[str, Any]] = {}

    async def set(self, key: str, value: Any) -> None:
        self.values[key] = value

    async def hmget(self, key: str, *fields: str) -> list[Any]:
        row = self.hashes.get(key, {})
        return [row.get(field) for field in fields]

    async def delete(self, *keys: Any) -> int:
        removed = 0
        for raw in keys:
            key = raw.decode() if isinstance(raw, bytes) else str(raw)
            if key in self.values:
                del self.values[key]
                removed += 1
        return removed

    async def scan_iter(self, match: str = "*", count: int | None = None):
        for key in list(self.values):
            if fnmatch.fnmatchcase(key, match):
                yield key.encode()


class _World:
    def __init__(self, redis: _MemoryRedis):
        self.redis = redis
        self.rows = [
            _row(1),
            _row(2, is_bot=True, category="agent_answer"),
            _row(3, extra=json.dumps({"linsight_session_version_id": "sv2"})),
            _row(4, is_bot=True, category="task", extra=json.dumps({"linsight_session_version_id": "sv2"})),
            _row(5, chat_id="another-chat"),
        ]
        self.checkpointer = SimpleNamespace(adelete_thread=AsyncMock(return_value=4))
        self.deleted_versions: list[list[str]] = []
        self.user: Any = SimpleNamespace(user_id=OWNER, user_name="owner", tenant_id=TENANT)
        self.sessions: dict[str, Any] = {CID: SimpleNamespace(chat_id=CID, user_id=OWNER, name="rewind")}

    async def get_message(self, _cls, message_id: int):
        return next((row for row in self.rows if row.id == message_id), None)

    async def delete_from_id(self, _cls, message_id: int, chat_id: str):
        deleted = sorted(
            (row for row in self.rows if row.chat_id == chat_id and row.id >= message_id),
            key=lambda row: row.id,
        )
        self.rows = [row for row in self.rows if not (row.chat_id == chat_id and row.id >= message_id)]
        return deleted

    async def delete_versions(self, ids: list[str]):
        self.deleted_versions.append(list(ids))
        return len(ids)

    def install(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ChatMessageDao, "aget_message_by_id", classmethod(self.get_message))
        monkeypatch.setattr(ChatMessageDao, "adelete_from_id_in_chat", classmethod(self.delete_from_id))
        monkeypatch.setattr(LinsightSessionVersionDao, "adelete_by_ids", staticmethod(self.delete_versions))

        async def fake_redis():
            return self.redis

        async def get_session(cid):
            return self.sessions.get(cid)

        monkeypatch.setattr(conversation_rewind, "_redis", fake_redis)
        monkeypatch.setattr(conversation_rewind, "_checkpointer", lambda: self.checkpointer)
        monkeypatch.setattr(run_send, "_get_session", get_session)


@pytest.fixture
async def world(monkeypatch: pytest.MonkeyPatch):
    w = _World(_MemoryRedis())
    w.install(monkeypatch)
    yield w


@pytest.fixture
async def client(world: _World):
    app = FastAPI()
    for exc_type in (HTTPException, BaseErrorCode):
        app.add_exception_handler(exc_type, _handle)
    app.include_router(chat_endpoint.router, prefix=PREFIX)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: world.user
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_rewind_is_for_the_owner_only(world: _World, client: httpx.AsyncClient):
    world.user = SimpleNamespace(user_id=OWNER + 1, user_name="other", tenant_id=TENANT)

    response = await client.post(REWIND)

    assert response.json()["status_code"] == UnAuthorizedError.Code
    assert [row.id for row in world.rows] == [1, 2, 3, 4, 5]
    world.checkpointer.adelete_thread.assert_not_awaited()

    missing = await client.post(f"{PREFIX}/conversations/nope/messages/3/rewind")
    assert missing.json()["status_code"] == UnAuthorizedError.Code


async def test_rewind_rejects_a_busy_conversation(world: _World, client: httpx.AsyncClient):
    world.redis.hashes[state_key(CID)] = {
        FIELD_STATUS: "running",
        FIELD_RUN_ID: "run-1",
        FIELD_PROFILE: "direct",
        FIELD_LEASE_UNTIL: "9999999999999",
    }

    response = await client.post(REWIND)

    assert response.json()["status_code"] == 12048
    assert [row.id for row in world.rows] == [1, 2, 3, 4, 5]
    world.checkpointer.adelete_thread.assert_not_awaited()
    assert world.deleted_versions == []


async def test_rewind_deletes_the_target_and_later_rows(world: _World, client: httpx.AsyncClient):
    response = await client.post(REWIND)

    body = response.json()
    assert body["status_code"] == 200, body
    assert body["data"] == {"conversation_id": CID, "message_id": "3", "deleted_count": 2}
    assert [row.id for row in world.rows] == [1, 2, 5]
    world.checkpointer.adelete_thread.assert_awaited_once_with(CID)
    assert world.deleted_versions == [["sv2"]]


async def test_rewind_only_accepts_a_user_row_of_this_conversation(world: _World, client: httpx.AsyncClient):
    for message_id in (2, 5, 999):
        response = await client.post(f"{PREFIX}/conversations/{CID}/messages/{message_id}/rewind")
        assert response.json()["status_code"] == 12060

    assert [row.id for row in world.rows] == [1, 2, 3, 4, 5]
    world.checkpointer.adelete_thread.assert_not_awaited()


async def test_delete_from_id_dao_keeps_earlier_rows_and_other_chats(monkeypatch: pytest.MonkeyPatch):
    engine = create_engine("sqlite://")
    ChatMessage.__table__.create(engine)
    with Session(engine) as session:
        for index, chat_id in ((1, "chat-1"), (2, "chat-1"), (3, "chat-1"), (4, "chat-1"), (5, "other")):
            session.add(_row(index, chat_id=chat_id))
        session.commit()

        async def execute(statement):
            return session.exec(statement)

        async def commit():
            session.commit()

        @asynccontextmanager
        async def local_session():
            yield SimpleNamespace(exec=execute, commit=commit)

        monkeypatch.setattr(message_module, "get_async_db_session", local_session)

        deleted = await ChatMessageDao.adelete_from_id_in_chat(2, "chat-1")

        assert [row.id for row in deleted] == [2, 3, 4]
        remaining = list(session.exec(select(ChatMessage)).all())
        assert [row.id for row in remaining] == [1, 5]
    engine.dispose()


async def test_checkpointer_delete_thread_removes_only_thread_keys(monkeypatch: pytest.MonkeyPatch):
    redis = _MemoryRedis()
    keys = [
        f"linsight:ckpt:data:{CID}::1",
        f"linsight:ckpt:idx:{CID}:",
        f"linsight:ckpt:write:{CID}::1:abc:0",
        f"linsight:ckpt:writes:{CID}::1",
        "linsight:ckpt:data:other::1",
        f"linsight:ckpt:data:other:{CID}:1",
    ]
    for key in keys:
        await redis.set(key, "value")
    checkpointer = PlainRedisCheckpointer()

    async def fake_client():
        return SimpleNamespace(async_connection=redis)

    monkeypatch.setattr(checkpointer, "_get_redis_client", fake_client)

    removed = await checkpointer.adelete_thread(CID)

    assert removed == 4
    remaining = []
    async for key in redis.scan_iter(match="linsight:ckpt:*"):
        remaining.append(key.decode())
    assert sorted(remaining) == ["linsight:ckpt:data:other::1", f"linsight:ckpt:data:other:{CID}:1"]


async def test_version_delete_dao_removes_versions_and_their_execute_tasks(monkeypatch: pytest.MonkeyPatch):
    engine = create_engine("sqlite://")
    LinsightSessionVersion.__table__.create(engine)
    LinsightExecuteTask.__table__.create(engine)
    with Session(engine) as session:
        for version_id in ("sv-1", "sv-2"):
            session.add(
                LinsightSessionVersion(id=version_id, session_id="chat-1", user_id=1, question="q", tenant_id=1)
            )
            session.add(
                LinsightExecuteTask(
                    id=f"task-{version_id}",
                    session_version_id=version_id,
                    task_type=ExecuteTaskTypeEnum.SINGLE,
                    tenant_id=1,
                )
            )
        session.commit()

        async def execute(statement):
            return session.exec(statement)

        async def commit():
            session.commit()

        @asynccontextmanager
        async def local_session():
            yield SimpleNamespace(exec=execute, commit=commit)

        monkeypatch.setattr(version_module, "get_async_db_session", local_session)

        removed = await LinsightSessionVersionDao.adelete_by_ids(["sv-1", "sv-1"])

        assert removed == 1
        assert next(iter(session.exec(select(LinsightSessionVersion)).all())).id == "sv-2"
        assert [task.id for task in session.exec(select(LinsightExecuteTask)).all()] == ["task-sv-2"]
    engine.dispose()
