"""Shared helpers for the F132 assistant memory tests (Wave 9).

Not a test module (no ``test_`` prefix). The memory fixtures come from
``test/memory/conftest.py``; test modules import the ones they use so pytest
registers them in that module (``memory_runtime_config`` is autouse there).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from bisheng.assistant.application.execution_admission import AssistantExecutionAdmission
from bisheng.chat_session.application.chat.client import ChatClient
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.database.models.assistant import Assistant
from bisheng.database.models.session import MessageSession
from bisheng.memory.domain.services.resident import RESIDENT_HEADER
from bisheng.resource_reference.application.contracts import SourceKey
from bisheng.resource_reference.application.source_contracts import (
    AuthorizedSourceSnapshot,
    SourceReferenceReadResult,
    canonical_payload_json,
    payload_digest,
)
from bisheng.user.domain.models.user import User
from test.memory.conftest import TENANT_A, USER_1

ASSISTANT_ID = "asst-mem-1"
PROMPT = "You are the test assistant."
EXECUTORS = ["ReAct", "function call"]


class StubChatModel(BaseChatModel):
    """Returns scripted replies and records every message list and tool binding."""

    replies: list[Any]
    received: list[list[BaseMessage]]
    bound: list[list[str]]

    @property
    def _llm_type(self) -> str:
        return "stub"

    def bind_tools(self, tools, **kwargs):
        self.bound.append([getattr(t, "name", None) or t.get("name") for t in tools])
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        if kwargs.get("tools"):
            self.bound.append([item.get("function", item)["name"] for item in kwargs["tools"]])
        self.received.append(list(messages))
        reply = self.replies.pop(0) if self.replies else "done"
        if isinstance(reply, Exception):
            raise reply
        msg = reply if isinstance(reply, AIMessage) else AIMessage(content=reply)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        message = self._generate(messages, stop=stop, **kwargs).generations[0].message
        yield ChatGenerationChunk(message=AIMessageChunk(content=message.content, tool_calls=message.tool_calls))

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        for chunk in self._stream(messages, stop=stop, **kwargs):
            yield chunk


def final_reply(executor: str, text: str = "好的"):
    return AIMessage(content=text)


def tool_reply(executor: str, name: str, args: dict, call_id: str = "call_1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def make_llm(replies) -> StubChatModel:
    return StubChatModel(replies=list(replies), received=[], bound=[])


async def build_agent(executor: str, replies, chat_id="chat-a1", tools=None, max_token=32000, user_id=USER_1):
    from bisheng.api.services.assistant_agent import AssistantAgent

    assistant = Assistant(
        id=ASSISTANT_ID, prompt=PROMPT, max_token=max_token, name="差旅助手", desc="", tenant_id=TENANT_A, user_id=1
    )
    _SOURCES[ASSISTANT_ID] = assistant
    # 3.1: every run re-admits the persisted assistant snapshot with the caller's identity.
    login_user = UserPayload(user_id=user_id, user_name=f"u{user_id}", tenant_id=TENANT_A, user_role=[])
    agent = AssistantAgent(assistant, chat_id=chat_id, invoke_user_id=user_id, login_user=login_user)
    agent.memory_allowed = True  # what ChatClient sets on a logged-in connection

    async def _source_is_current():
        # Source admission (the saved-reference gate) is not under test here.
        return None

    agent._require_current_source = _source_is_current
    llm = make_llm(replies)
    llm.profile = {"tool_calling": True}
    agent.llm = llm
    agent.tools = list(tools or [])
    agent.llm_agent_executor = executor
    await agent.init_agent()
    return agent, llm


def system_texts(messages) -> list[str]:
    return [m.content for m in messages if isinstance(m, SystemMessage)]


def has_resident(messages) -> bool:
    return any(RESIDENT_HEADER in str(m.content) for m in messages)


def tool_names(agent) -> list[str]:
    return [t.name for t in agent.tools]


def client_slice(result, _chat_history=None):
    """Exactly what ``common/chat/client.py`` does with ``run()``'s result."""
    new_history = ChatClient.turn_messages(result)
    kinds = []
    for one in new_history:
        if isinstance(one, AIMessage):
            kinds.append("tool_call")
        elif isinstance(one, ToolMessage):
            kinds.append("tool_result")
        else:
            kinds.append(f"unexpected:{type(one).__name__}")
    return result[-1].content, kinds


class SignalSpy(AsyncCallbackHandler):
    """A callback handler that only records memory signals."""

    def __init__(self):
        self.signals: list[dict] = []

    async def send_memory_signal(self, payload: dict):
        self.signals.append(dict(payload))


# Assistant snapshots served by the stubbed source admission, keyed by assistant id.
_SOURCES: dict[str, Assistant] = {}


async def _prepare_source(login_user, assistant_id, session=None):
    """Stand-in for ``AssistantExecutionAdmission.prepare`` (3.1 reference admission).

    The memory tests do not exercise reference admission (covered by
    test/knowledge_unification/test_as_runtime_admission.py); they only need
    the agent to receive the assistant snapshot ``build_agent`` registered.
    """
    row = _SOURCES[assistant_id]
    payload = canonical_payload_json({"assistant": row.model_dump(mode="json"), "links": []})
    snapshot = AuthorizedSourceSnapshot(
        SourceKey(row.tenant_id, "assistant", assistant_id, "current"), (), "v1", payload_digest(payload), payload
    )
    return SourceReferenceReadResult(snapshot, ())


@pytest.fixture
def wired(memory_db, service, index, details, kv, monkeypatch):
    """Production factory seeded with the in-memory doubles."""
    from sqlmodel import Session, SQLModel
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.api.services.assistant_agent import AssistantAgent
    from bisheng.assistant.domain.models.runtime import (
        AssistantSkillBinding,
        AssistantWorkspace,
        AssistantWorkspaceFile,
    )
    from bisheng.assistant.domain.schemas.runtime import RunContext
    from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
    from bisheng.assistant.domain.services.workspace_service import WorkspaceService
    from bisheng.chat_session.domain.session_subject import SessionSubject
    from bisheng.common.services.config_service import ConfigService
    from bisheng.core.config.settings import LinsightConf
    from bisheng.memory.domain.services import factory
    from bisheng.memory.domain.services.metrics import MemoryMetrics
    from bisheng.memory.domain.services.resident import ResidentService
    from bisheng.memory.domain.services.search import SearchService
    from test.assistant.test_workspace_service import MemoryObjects

    SQLModel.metadata.create_all(
        memory_db.engine,
        tables=[AssistantSkillBinding.__table__, AssistantWorkspace.__table__, AssistantWorkspaceFile.__table__],
    )
    workspace = WorkspaceService(
        sessions=lambda: AsyncSession(memory_db.async_engine, expire_on_commit=False),
        sync_sessions=lambda: Session(memory_db.engine),
        store=MemoryObjects(),
    )
    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())

    async def invoke_runtime(agent, inputs, callback=None, *, on_chunk=None):
        # Memory is tested with the real shared graph. Workspace metadata/model
        # selection are independent owners, so bind an ephemeral scope and the
        # already-scripted provider instead of accessing deployment services.
        context = RunContext(
            source_channel="assistant_evaluation",
            execution_tenant_id=TENANT_A,
            source_tenant_id=TENANT_A,
            subject=SessionSubject.natural_person(tenant_id=TENANT_A, user_id=agent.invoke_user_id),
            app_id=ASSISTANT_ID,
        )
        result = await AssistantRuntimeService(workspace=workspace).execute(
            context=context,
            model=agent.llm,
            tools=agent.tools,
            system_prompt=agent.assistant.prompt,
            messages=inputs,
            context_window={"usable_input": 32000},
            callbacks=callback,
            on_chunk=on_chunk,
        )
        return result.messages

    monkeypatch.setattr(AssistantAgent, "_invoke_runtime", invoke_runtime)

    monkeypatch.setattr(AssistantExecutionAdmission, "prepare", _prepare_source)
    factory.reset()
    metrics = MemoryMetrics(kv)
    factory._instances.update(
        kv=kv,
        index=index,
        details=details,
        metrics=metrics,
        service=service,
        search=SearchService(index=index, details=details, metrics=metrics),
        resident=ResidentService(kv=kv, metrics=metrics),
    )
    yield SimpleNamespace(db=memory_db, service=service, kv=kv, index=index)
    factory.reset()


def seed_assistant(memory_db, enabled: bool | None = None, assistant_id=ASSISTANT_ID):
    with memory_db.session() as s:
        kw = {} if enabled is None else {"memory_enabled": enabled}
        s.add(Assistant(id=assistant_id, name="差旅助手", tenant_id=TENANT_A, user_id=1, **kw))
        s.commit()


def set_switch(memory_db, enabled: bool, assistant_id=ASSISTANT_ID):
    with memory_db.session() as s:
        row = s.get(Assistant, assistant_id)
        row.memory_enabled = enabled
        s.add(row)
        s.commit()


def seed_chat(memory_db, chat_id="chat-a1", owner=USER_1, assistant_id=ASSISTANT_ID):
    with memory_db.session() as s:
        if s.get(User, owner) is None:
            s.add(User(user_id=owner, user_name=f"u{owner}", password="x"))
        s.add(MessageSession(chat_id=chat_id, flow_id=assistant_id, flow_type=5, user_id=owner, name="c"))
        s.commit()


async def register(chat_id="chat-a1", user_id=USER_1):
    from bisheng.memory.domain.services.gate import MemoryGate

    await MemoryGate.open(chat_id, SimpleNamespace(user_id=user_id))
