"""Exercise production service/route bodies with isolated external dependencies.

AST loading keeps this lifecycle regression independent of LLM providers and
middleware startup. The compiled methods and endpoint bodies come from source;
only their database, storage, telemetry and schema collaborators are replaced.
"""

import ast
import sys
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Union
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import APIRouter, Body, Depends, FastAPI, Query
from pydantic import BaseModel

from bisheng.common.errcode.chat import ConversationUnavailableError

BACKEND = Path(__file__).resolve().parents[2]


def _load_nodes(path, names, namespace):
    tree = ast.parse((BACKEND / path).read_text())
    nodes = [node for node in tree.body if getattr(node, "name", None) in names]
    module = ast.Module(body=nodes, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(BACKEND / path), "exec"), namespace)


@pytest.fixture
def lifecycle(monkeypatch):
    row = SimpleNamespace(
        chat_id="chat-1",
        flow_id="app-1",
        flow_type=5,
        user_id=7,
        is_delete=False,
        flow_logo="logo",
        tenant_id=1,
        api_subject_type=None,
        name="",
    )
    state = SimpleNamespace(session=row, share=None)
    workspace_close = AsyncMock()
    monkeypatch.setattr("bisheng.assistant.application.runtime.AssistantRuntimeApplication.close_chat", workspace_close)
    state.workspace_close = workspace_close
    monkeypatch.setattr("bisheng.core.database.get_async_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(
        "bisheng.citation.domain.services.citation_registry_service.CitationRegistryService.list_message_citations_grouped",
        AsyncMock(return_value={}),
    )
    dao = SimpleNamespace(async_get_one=AsyncMock(side_effect=lambda *a, **kw: state.session))

    async def soft_delete(chat_id, **kwargs):
        assert chat_id == row.chat_id
        row.is_delete = True

    dao.delete_session = AsyncMock(side_effect=soft_delete)
    messages = SimpleNamespace(
        afilter_message_by_chat_id=AsyncMock(
            return_value=[SimpleNamespace(id=41, user_id=7, message="APP_DELETE_TEST")]
        )
    )
    schema = ModuleType("bisheng.api.v1.schema.chat_schema")
    schema.ChatMessageHistoryResponse = SimpleNamespace(from_chat_message_objs=lambda rows, *args: rows)
    monkeypatch.setitem(sys.modules, schema.__name__, schema)
    namespace = {
        "MessageSessionDao": dao,
        "_resolve_leaf_tenant_id": lambda user: 1,
        "WorkflowFileRepository": SimpleNamespace(soft_delete_owned_session=AsyncMock(side_effect=soft_delete)),
        "ChatMessageDao": messages,
        "UserDao": SimpleNamespace(aget_user=AsyncMock(return_value=SimpleNamespace(id=7))),
        "WorkFlowService": SimpleNamespace(get_logo_share_link=Mock(return_value="logo-url")),
        "AssistantDao": SimpleNamespace(aget_one_assistant=AsyncMock(return_value=object())),
        "FlowType": SimpleNamespace(ASSISTANT=SimpleNamespace(value=5), WORKSTATION=SimpleNamespace(value=4)),
        "AuditLogService": SimpleNamespace(delete_chat_assistant=AsyncMock()),
        "telemetry_service": SimpleNamespace(log_event=AsyncMock()),
        "BaseTelemetryTypeEnum": SimpleNamespace(DELETE_MESSAGE_SESSION="delete"),
        "trace_id_var": SimpleNamespace(get=lambda: "test"),
        "DeleteMessageSessionEventData": lambda **kw: kw,
    }
    # Postponed annotations let the isolated body retain production type hints.
    namespace["__builtins__"] = __builtins__
    source = ast.parse((BACKEND / "bisheng/chat_session/domain/chat.py").read_text())
    cls = next(node for node in source.body if isinstance(node, ast.ClassDef) and node.name == "ChatSessionService")
    cls.body = [
        node
        for node in cls.body
        if getattr(node, "name", None)
        in {
            "get_chat_history",
            "get_session_info",
            "delete_session",
        }
    ]
    module = ast.Module(
        body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), cls], type_ignores=[]
    )
    exec(compile(ast.fix_missing_locations(module), "chat.py", "exec"), namespace)
    service = namespace["ChatSessionService"]
    service._remove_attachments = AsyncMock()
    state.dao, state.messages, state.service, state.namespace = dao, messages, service, namespace
    return state


class User(BaseModel):
    user_id: int = 7
    tenant_id: int = 1

    @staticmethod
    def get_login_user():
        return User()


class ShareLink(BaseModel):
    resource_id: str
    tenant_id: int = 1
    resource_type: str = "assistant"
    meta_data: dict = {}


@pytest.fixture
async def client(lifecycle, monkeypatch):
    from bisheng.chat_session.application import conversation_persistence
    from bisheng.chat_session.domain.services import session_read_authorization
    from bisheng.chat_session.domain.services.session_read_authorization import may_know_deleted, require_session_read

    # Keep the production read-scope rule; replace only its repository/context boundary.
    monkeypatch.setattr(
        conversation_persistence.ModerationRepository, "session_subject", lambda chat_id: lifecycle.session
    )
    monkeypatch.setattr(conversation_persistence, "get_current_tenant_id", lambda: 1)
    monkeypatch.setattr(session_read_authorization, "get_current_tenant_id", lambda: 1)
    router = APIRouter()
    namespace = {
        "MessageSessionDao": lifecycle.dao,
        "optional_session_reader": User.get_login_user,
        "require_session_read": require_session_read,
        "may_know_deleted": may_know_deleted,
        "conversation_read_scope": conversation_persistence.conversation_read_scope,
        "router": router,
        "Depends": Depends,
        "Query": Query,
        "Union": Union,
        "UserPayload": User,
        "ShareLink": ShareLink,
        "header_share_token_parser": lambda: lifecycle.share,
        "bypass_tenant_filter_if": lambda enabled: nullcontext(),
        "ChatSessionService": lifecycle.service,
        "resp_200": lambda data: {"status_code": 200, "data": data},
        "UnAuthorizedError": SimpleNamespace(return_resp=lambda: {"status_code": 403}),
        "ConversationUnavailableError": ConversationUnavailableError,
        "Body": Body,
        "LoginUserDep": Depends(User.get_login_user),
        "asyncio": SimpleNamespace(sleep=AsyncMock()),
    }
    _load_nodes("bisheng/chat_session/api/endpoints/chat.py", {"get_chat_message", "get_chat_info"}, namespace)
    _load_nodes("bisheng/workstation/api/endpoints/chat.py", {"gen_title"}, namespace)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        yield client


@pytest.mark.parametrize("shared", [False, True])
async def test_old_history_link_reports_unavailable_after_owner_deletes_session(client, lifecycle, shared):
    if shared:
        lifecycle.share = ShareLink(resource_id="chat-1")
    params = {"chat_id": "chat-1", "flow_id": "app-1"}
    before = await client.get("/api/v1/chat/history", params=params)
    assert before.json()["data"][0]["message"] == "APP_DELETE_TEST"

    await lifecycle.service.delete_session("chat-1", User(), "127.0.0.1")
    lifecycle.workspace_close.assert_awaited_once_with("chat-1")
    lifecycle.messages.afilter_message_by_chat_id.reset_mock()

    after = await client.get("/api/v1/chat/history", params=params)
    assert after.status_code == 200
    assert after.json()["status_code"] == 13013
    lifecycle.messages.afilter_message_by_chat_id.assert_not_awaited()
    assert lifecycle.session.is_delete is True


async def test_deleted_title_link_reports_unavailable_without_resolving_logo(client, lifecycle):
    lifecycle.session.is_delete = True
    response = await client.get("/api/v1/chat/info", params={"chat_id": "chat-1"})
    assert response.json()["status_code"] == 13013
    lifecycle.namespace["WorkFlowService"].get_logo_share_link.assert_not_called()


async def test_missing_session_keeps_new_draft_responses(client, lifecycle):
    lifecycle.session = None
    history = await client.get("/api/v1/chat/history", params={"chat_id": "draft", "flow_id": "app-1"})
    info = await client.get("/api/v1/chat/info", params={"chat_id": "draft"})
    assert history.json() == {"status_code": 200, "data": []}
    assert info.json() == {"status_code": 200, "data": None}


async def test_valid_session_with_no_messages_stays_a_draft(client, lifecycle):
    lifecycle.messages.afilter_message_by_chat_id.return_value = []
    response = await client.get("/api/v1/chat/history", params={"chat_id": "chat-1", "flow_id": "app-1"})
    assert response.json() == {"status_code": 200, "data": []}


@pytest.mark.parametrize("name", ["New Chat", "Saved title"])
async def test_title_poll_returns_every_nonempty_name(client, lifecycle, name):
    lifecycle.session.name = name
    response = await client.post("/api/v1/gen_title", json={"conversationId": "chat-1"})
    assert response.json() == {"status_code": 200, "data": {"title": name}}
    lifecycle.dao.async_get_one.assert_awaited_once()


async def test_title_poll_does_not_return_a_deleted_title(client, lifecycle):
    lifecycle.session.is_delete = True
    response = await client.post("/api/v1/gen_title", json={"conversationId": "chat-1"})
    assert response.json()["status_code"] == 13013


async def test_title_poll_keeps_empty_name_when_generation_is_unavailable(client, lifecycle):
    response = await client.post("/api/v1/gen_title", json={"conversationId": "chat-1"})
    assert response.json() == {"status_code": 200, "data": {"title": ""}}


async def test_active_title_retains_its_metadata(client, lifecycle):
    response = await client.get("/api/v1/chat/info", params={"chat_id": "chat-1"})
    assert response.json()["data"]["flow_logo"] == "logo-url"


@pytest.mark.parametrize("session_state", ["missing", "deleted", "different-app"])
async def test_unavailable_history_skips_message_lookup(lifecycle, session_state):
    if session_state == "missing":
        lifecycle.session = None
    elif session_state == "deleted":
        lifecycle.session.is_delete = True
    else:
        lifecycle.session.flow_id = "app-2"
    assert await lifecycle.service.get_chat_history("chat-1", "app-1") == []
    lifecycle.messages.afilter_message_by_chat_id.assert_not_awaited()


async def test_active_history_keeps_its_pagination(lifecycle):
    rows = await lifecycle.service.get_chat_history("chat-1", "app-1", "30", 10)
    assert rows[0].message == "APP_DELETE_TEST"
    lifecycle.messages.afilter_message_by_chat_id.assert_awaited_once_with(
        chat_id="chat-1",
        flow_id="app-1",
        message_id="30",
        page_size=10,
    )


@pytest.mark.parametrize(
    "owner_id,owner_tenant,share,allowed",
    [
        (7, 1, None, True),
        (8, 1, {"resource_id": "chat-1"}, True),
        (8, 1, {"resource_id": "chat-1", "meta_data": {"flowId": "app-1"}}, True),
        (8, 1, None, False),  # no share, or one the header parser found expired
        (7, 2, None, False),
        (8, 1, {"resource_id": "chat-2"}, False),
        (8, 1, {"resource_id": "chat-1", "tenant_id": 2}, False),
        (8, 1, {"resource_id": "chat-1", "resource_type": "workflow"}, False),
        (8, 1, {"resource_id": "chat-1", "meta_data": {"flowId": "app-2"}}, False),
    ],
)
async def test_only_owner_or_matching_share_learns_of_a_deletion(
    client, lifecycle, owner_id, owner_tenant, share, allowed
):
    """The caller is user 7 of tenant 1; a refused caller sees what a missing id returns."""
    lifecycle.session.user_id, lifecycle.session.tenant_id = owner_id, owner_tenant
    lifecycle.session.is_delete = True
    lifecycle.session.name = "Secret title"
    lifecycle.share = ShareLink(**share) if share else None

    async def answers():
        return [
            (await client.get("/api/v1/chat/history", params={"chat_id": "chat-1", "flow_id": "app-1"})).json(),
            (await client.get("/api/v1/chat/info", params={"chat_id": "chat-1"})).json(),
        ]

    deleted = await answers()
    if allowed:
        assert [one["status_code"] for one in deleted] == [13013, 13013]
        return
    title = (await client.post("/api/v1/gen_title", json={"conversationId": "chat-1"})).json()
    lifecycle.session = None
    assert deleted == await answers()
    assert title == (await client.post("/api/v1/gen_title", json={"conversationId": "chat-1"})).json()


async def test_title_poll_waits_for_a_slow_title(client, lifecycle):
    rows = [SimpleNamespace(name="", is_delete=False)] * 3 + [SimpleNamespace(name="Slow title", is_delete=False)]
    lifecycle.dao.async_get_one.side_effect = rows
    response = await client.post("/api/v1/gen_title", json={"conversationId": "chat-1"})
    assert response.json()["data"] == {"title": "Slow title"}
    assert lifecycle.dao.async_get_one.await_count == 4
