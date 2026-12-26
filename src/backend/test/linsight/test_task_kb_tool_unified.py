"""F002 T007: deep research searches with the workstation knowledge tool.

覆盖 AC: AC-01, AC-02, AC-04, AC-06, AC-07; F021 AC-04, AC-06, AC-13, AC-18, AC-19
"""

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.linsight.domain import task_exec
from bisheng.linsight.domain.services.tool_loop_middleware import assemble_partial_result
from bisheng.linsight.domain.task_exec import LinsightWorkflowTask
from bisheng.workstation.domain.services import chat_service, knowledge_selection

USER = SimpleNamespace(user_id=7)
# An Open API run keeps the whitelist of the bases it selected (F021 AC-18).
OPEN_API = {"channel": "open_api_v2"}


def _task(monkeypatch, kbs, user=USER):
    task = LinsightWorkflowTask.__new__(LinsightWorkflowTask)
    scope = SimpleNamespace(svid="sv-1", enabled=True)
    monkeypatch.setattr(task, "_resolve_user_knowledge_bases", AsyncMock(return_value=kbs))
    monkeypatch.setattr(LinsightWorkflowTask, "_knowledge_search_user", AsyncMock(return_value=user))
    monkeypatch.setattr(task, "_run_citation_scope", AsyncMock(return_value=scope))
    build = AsyncMock(return_value=SimpleNamespace(name="search_knowledge_bases"))
    monkeypatch.setattr(chat_service, "_build_knowledge_search_tool", build)
    return task, build, scope


def test_three_paths_bind_same_tool():
    source = inspect.getsource(task_exec)
    # Fresh, continue and resume all build the knowledge tool through one helper.
    assert source.count("await self._build_task_knowledge_tool(session_model)") == 3
    assert "init_linsight_tools" not in source


async def test_selected_tag_reaches_tool(monkeypatch):
    kbs = [
        SimpleNamespace(id=7, name="制度", description="", type=3),
        SimpleNamespace(id=8, name="旧个人库", description="", type=2),
    ]
    task, build, scope = _task(monkeypatch, kbs)
    monkeypatch.setattr(KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(return_value={7}))
    # JSON columns read back with string keys.
    session = SimpleNamespace(id="sv-1", knowledge_space_tag_filters={"7": 11}, api_meta=OPEN_API)

    tools = await task._build_task_knowledge_tool(session)

    assert [t.name for t in tools] == ["search_knowledge_bases"]
    info, login_user, _collector = build.await_args.args
    assert info == [{"id": 7, "name": "制度", "description": "", "source": "space", "selected_tag_id": 11}]
    assert login_user is USER
    assert build.await_args.kwargs["citation_scope"] is scope
    assert build.await_args.kwargs["app_type"] == ApplicationTypeEnum.LINSIGHT


async def test_open_api_run_without_a_selection_gets_no_tool(monkeypatch):
    task, build, _ = _task(monkeypatch, [])
    assert await task._build_task_knowledge_tool(SimpleNamespace(id="sv-1", api_meta=OPEN_API)) == []
    build.assert_not_awaited()

    task, build, _ = _task(monkeypatch, [SimpleNamespace(id=7, name="a", description="", type=3)], user=None)
    assert await task._build_task_knowledge_tool(SimpleNamespace(id="sv-1", api_meta=OPEN_API)) == []
    build.assert_not_awaited()


@pytest.mark.parametrize("picked", [[], [SimpleNamespace(id=7, name="a", description="", type=3)]])
async def test_workbench_run_always_gets_both_tools(monkeypatch, picked):
    task, build, scope = _task(monkeypatch, picked)
    tools = await task._build_task_knowledge_tool(SimpleNamespace(id="sv-1"))
    assert [t.name for t in tools] == ["list_knowledge_bases", "search_knowledge_bases"]
    # What the user picked never reaches the tool: its text is the same for every run.
    assert build.await_args.args[0] == []
    assert build.await_args.kwargs["allow_discovery"] is True
    assert build.await_args.kwargs["citation_scope"] is scope
    task._resolve_user_knowledge_bases.assert_not_awaited()


async def test_selection_note_of_a_workbench_run_only(monkeypatch):
    task, _, _ = _task(monkeypatch, [])
    note = AsyncMock(return_value="NOTE")
    monkeypatch.setattr(knowledge_selection, "build_selection_note", note)
    session = SimpleNamespace(
        id="sv-1", knowledge_space_ids=[7], knowledge_space_tag_filters={"7": 11}, skills=["docx"], question="q"
    )
    assert await task._selection_note(session) == "NOTE"
    user, knowledge, skills = note.await_args.args
    assert user is USER and skills == ["docx"]
    assert knowledge_selection.selected_ids(knowledge) == ([7], {7: 11})
    content = LinsightWorkflowTask._build_agent_input(session, None, None, "NOTE")["messages"][0]["content"]
    assert content.endswith("# 用户问题\nq\n\nNOTE")

    session.api_meta = OPEN_API
    assert await task._selection_note(session) == ""


async def test_search_user_needs_a_run_owner(monkeypatch):
    from bisheng.common.dependencies.user_deps import UserPayload

    init = AsyncMock(return_value=USER)
    monkeypatch.setattr(UserPayload, "init_login_user", init)

    assert await LinsightWorkflowTask._knowledge_search_user(SimpleNamespace(user_id=None)) is None
    init.assert_not_awaited()
    assert await LinsightWorkflowTask._knowledge_search_user(SimpleNamespace(user_id=7)) is USER
    assert init.await_args.kwargs["user_id"] == 7


def test_partial_result_salvages_kb_results():
    messages = [
        AIMessage(content="先查制度"),
        ToolMessage(content="制度第三条 差旅标准", name="search_knowledge_bases", tool_call_id="1"),
    ]
    assert "差旅标准" in assemble_partial_result(messages)


def test_resume_from_pre_upgrade_checkpoint():
    # A run parked before F002 holds results of the retired tool; salvage still reads them.
    messages = [
        AIMessage(content="分析中"),
        ToolMessage(content="旧工具结果 报销上限", name="search_knowledge_base", tool_call_id="1"),
    ]
    assert "报销上限" in assemble_partial_result(messages)


async def test_revoked_knowledge_is_removed_before_tool_metadata(monkeypatch):
    kbs = [
        SimpleNamespace(id=7, name="制度", description="公开", type=3),
        SimpleNamespace(id=8, name="内部资料", description="不应发送", type=0),
    ]
    task, build, _ = _task(monkeypatch, kbs)
    permitted = AsyncMock(side_effect=[{7}, set()])
    monkeypatch.setattr(KnowledgeRag, "afilter_usable_knowledge_ids", permitted)
    session = SimpleNamespace(id="sv-1", knowledge_space_tag_filters={"7": 11}, api_meta=OPEN_API)
    assert await task._build_task_knowledge_tool(session)
    permitted.assert_awaited_once_with(USER, [7, 8])
    assert build.await_args.args[0] == [
        {"id": 7, "name": "制度", "description": "公开", "source": "space", "selected_tag_id": 11}
    ]
    build.reset_mock()
    assert await task._build_task_knowledge_tool(session) == []
    build.assert_not_awaited()
