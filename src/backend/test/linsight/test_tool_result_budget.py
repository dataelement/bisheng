"""F087 P1: one tool result may take at most 10% of the usable input (spec AC-19, AC-20)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from deepagents.graph import DeepAgentState
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from bisheng.linsight.domain.services.context_budget import ToolResultBudgetMiddleware, estimate_text_tokens

USABLE_INPUT = 20_000  # → 2000-token budget per result


class _Scripted(BaseChatModel):
    replies: Any = None

    @property
    def _llm_type(self) -> str:
        return "result-budget-scripted"

    def bind_tools(self, *args, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        assert any(isinstance(m, SystemMessage) for m in messages)
        return ChatResult(generations=[ChatGeneration(message=next(self.replies))])


@tool
def big_search(query: str) -> str:
    """Return a long Chinese result: 3000 CJK characters (~3000 tokens)."""
    return "检索结果" * 750


@tool
def small_search(query: str) -> str:
    """Return a short result."""
    return "命中 3 条"


def _run_agent(tool_name: str):
    backend = StateBackend()
    model = _Scripted(
        replies=iter(
            [AIMessage("", tool_calls=[{"name": tool_name, "args": {"query": "q"}, "id": "c1"}]), AIMessage("done")]
        )
    )
    agent = create_deep_agent(
        model=model,
        tools=[big_search, small_search],
        middleware=[ToolResultBudgetMiddleware(backend, USABLE_INPUT)],
        state_schema=DeepAgentState,
        backend=backend,
        checkpointer=InMemorySaver(),
    )
    return agent.invoke({"messages": [{"role": "user", "content": "go"}]}, {"configurable": {"thread_id": "t"}})


def _tool_message(result) -> ToolMessage:
    return next(m for m in result["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "c1")


def test_result_over_budget_is_offloaded():
    # 3000 CJK chars is only 3000 characters: under the framework's own
    # 80000-character threshold, so only the CJK-aware budget catches it.
    result = _run_agent("big_search")

    message = _tool_message(result)
    assert "/large_tool_results/c1" in message.content
    assert estimate_text_tokens(message.content) < 2000
    assert "/large_tool_results/c1" in result["files"]


def test_result_within_budget_is_untouched():
    result = _run_agent("small_search")

    assert _tool_message(result).content == "命中 3 条"
    assert not any(path.startswith("/large_tool_results/") for path in result.get("files", {}))


def _read_request(path="/uploads/report.md"):
    return SimpleNamespace(tool_call={"name": "read_file", "args": {"file_path": path}, "id": "r1"}, runtime=None)


def test_read_file_page_is_clipped_not_offloaded():
    middleware = ToolResultBudgetMiddleware(StateBackend(), USABLE_INPUT)
    page = ToolMessage(content="正文" * 2000, tool_call_id="r1", name="read_file")  # 4000 CJK chars

    clipped = middleware.wrap_tool_call(_read_request(), lambda request: page)

    assert estimate_text_tokens(clipped.content) <= 2000
    assert "offset" in clipped.content and "/uploads/report.md" in clipped.content
    assert clipped.content.startswith("正文正文")


def test_small_read_file_page_is_untouched():
    middleware = ToolResultBudgetMiddleware(StateBackend(), USABLE_INPUT)
    page = ToolMessage(content="短内容", tool_call_id="r1", name="read_file")

    assert middleware.wrap_tool_call(_read_request(), lambda request: page) is page


def test_write_file_result_is_never_touched():
    middleware = ToolResultBudgetMiddleware(StateBackend(), USABLE_INPUT)
    message = ToolMessage(content="已写入" * 2000, tool_call_id="w1", name="write_file")
    request = SimpleNamespace(tool_call={"name": "write_file", "args": {}, "id": "w1"}, runtime=None)

    assert middleware.wrap_tool_call(request, lambda r: message) is message


def test_factory_mounts_the_full_budget_only_for_a_known_window():
    from bisheng.linsight.domain.services.agent_factory import _result_budget
    from bisheng.linsight.domain.services.context_budget import KnowledgeResultBudgetMiddleware

    # Unknown window: only the knowledge result is handled (F028).
    (unknown,) = _result_budget(StateBackend(), {"usable_input": None})
    assert isinstance(unknown, KnowledgeResultBudgetMiddleware)
    (mounted,) = _result_budget(StateBackend(), {"usable_input": 50_000})
    assert type(mounted) is ToolResultBudgetMiddleware


def test_grep_output_is_clipped_with_a_narrowing_hint():
    middleware = ToolResultBudgetMiddleware(StateBackend(), USABLE_INPUT)
    hits = ToolMessage(content="匹配行" * 2000, tool_call_id="g1", name="grep")
    request = SimpleNamespace(tool_call={"name": "grep", "args": {"pattern": "合同"}, "id": "g1"}, runtime=None)

    clipped = middleware.wrap_tool_call(request, lambda r: hits)

    assert estimate_text_tokens(clipped.content) <= 2000
    assert "缩小" in clipped.content


# ---------------------------------------------------------------------------
# F028: an oversized knowledge result shows its top chunks inline
# ---------------------------------------------------------------------------

_KB_ERROR = "{<knowledge_base_id>9</knowledge_base_id><retrieval_error>timeout</retrieval_error>}"
_KB_ITEMS = [_KB_ERROR] + [f"<chunk_id>{i}</chunk_id>" + "段落内容" * 25 for i in range(40)]


def _kb_tool(items, name="search_knowledge_bases", metadata=None):
    from bisheng.linsight.domain.services.context_budget import json_array_lines

    @tool(name, response_format="content_and_artifact")
    def search_knowledge_bases(query: str) -> tuple[str, str]:
        """Knowledge search returning one item per line."""
        text = json_array_lines(items)
        return text, text

    search_knowledge_bases.metadata = metadata
    return search_knowledge_bases


def _run_kb(items, name="search_knowledge_bases", metadata=None):
    backend = StateBackend()
    model = _Scripted(
        replies=iter(
            [
                AIMessage("", tool_calls=[{"name": name, "args": {"query": "q"}, "id": "c1"}]),
                AIMessage("done"),
            ]
        )
    )
    agent = create_deep_agent(
        model=model,
        tools=[_kb_tool(items, name, metadata)],
        middleware=[ToolResultBudgetMiddleware(backend, USABLE_INPUT)],
        state_schema=DeepAgentState,
        backend=backend,
        checkpointer=InMemorySaver(),
    )
    return agent.invoke({"messages": [{"role": "user", "content": "go"}]}, {"configurable": {"thread_id": "t"}})


def test_kb_result_over_budget_shows_top_chunks_and_offloads_the_rest():
    import json
    import re

    from bisheng.linsight.domain.services.context_budget import json_array_lines

    result = _run_kb(_KB_ITEMS)
    message = _tool_message(result)
    full = json_array_lines(_KB_ITEMS)

    # The UI copy is untouched; the full result is in the workspace.
    assert message.artifact == full
    assert "/large_tool_results/c1" in result["files"]
    # The model sees a budget-sized head, failure first, then where the rest is.
    assert estimate_text_tokens(message.content) <= USABLE_INPUT // 10
    head, note = message.content.split("\n\n[", 1)
    shown = json.loads(head)
    assert shown[0] == _KB_ERROR
    assert shown == _KB_ITEMS[: len(shown)]
    assert 1 < len(shown) < len(_KB_ITEMS)
    assert f"共 {len(_KB_ITEMS)} 条结果" in note and "/large_tool_results/c1" in note
    # read_file offset is 0-indexed: that line of the file is the first unseen item.
    offset = int(re.search(r"offset=(\d+)", note).group(1))
    assert full.split("\n")[offset].rstrip(",") == json.dumps(_KB_ITEMS[len(shown)], ensure_ascii=False)


def test_kb_result_within_budget_is_untouched():
    from bisheng.linsight.domain.services.context_budget import json_array_lines

    items = _KB_ITEMS[:3]
    message = _tool_message(_run_kb(items))

    assert message.content == json_array_lines(items)
    assert message.artifact == message.content


@pytest.mark.parametrize("name", ["knowledge_1", "knowledge_space_retriever"])
def test_assistant_knowledge_adapters_receive_the_shared_chunk_preview(name):
    import json

    result = _run_kb(_KB_ITEMS, name, {"knowledge_result": True})
    message = _tool_message(result)
    head, _ = message.content.split("\n\n[", 1)
    shown = json.loads(head)
    assert shown == _KB_ITEMS[: len(shown)] and 0 < len(shown) < len(_KB_ITEMS)
    assert "/large_tool_results/c1" in result["files"]


@pytest.mark.parametrize(
    "name,metadata", [("search_knowledge_bases", None), ("knowledge_1", {"knowledge_result": True})]
)
def test_unknown_window_shows_kb_top_chunks_and_leaves_other_tools_alone(tmp_path, name, metadata):
    from deepagents.backends import FilesystemBackend

    from bisheng.linsight.domain.services.context_budget import KnowledgeResultBudgetMiddleware, json_array_lines

    # ~45000 tokens of CJK: over the framework's 20000-token threshold.
    items = [f"<chunk_id>{i}</chunk_id>" + "段落内容" * 250 for i in range(45)]
    backend = FilesystemBackend(root_dir=tmp_path, virtual_mode=True)
    mw = KnowledgeResultBudgetMiddleware(backend)
    text = json_array_lines(items)
    kb = ToolMessage(content=text, artifact=text, tool_call_id="k1", name=name)
    kb_request = SimpleNamespace(tool_call={"name": name, "id": "k1"}, tool=SimpleNamespace(metadata=metadata))
    other = ToolMessage(content="检索结果" * 30000, tool_call_id="o1", name="big_search")
    other_request = SimpleNamespace(tool_call={"name": "big_search", "id": "o1"})

    out = mw.wrap_tool_call(kb_request, lambda _: kb)
    assert "/large_tool_results/k1" in out.content and "offset=" in out.content
    assert out.content.startswith("[\n" + '"<chunk_id>0</chunk_id>')
    assert estimate_text_tokens(out.content) <= 20000
    assert out.artifact == text
    assert (tmp_path / "large_tool_results" / "k1").read_text() == text
    assert mw.wrap_tool_call(other_request, lambda _: other) is other
