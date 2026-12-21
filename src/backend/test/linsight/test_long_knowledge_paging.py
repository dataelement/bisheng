"""Every subtotal and the tail survive read_file plus its model result budget."""

import re
from types import SimpleNamespace

import pytest
from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain_core.messages import ToolMessage

from bisheng.linsight.domain.services.context_budget import ToolResultBudgetMiddleware, json_array_lines
from test.linsight.test_workspace_read_window import _backend


@pytest.mark.parametrize("limit", [1, 2000])
@pytest.mark.parametrize("detail", ["detail ", "\u660e\u7ec6"])
async def test_long_single_knowledge_item_is_fully_reachable_through_real_file_tool(tmp_path, limit, detail):
    body = "".join(f"section-{i}-subtotal:{i * 100};" + detail * 800 for i in range(16)) + "TAIL_CHECK"
    text = json_array_lines([body])
    backend = _backend(tmp_path, {"large_tool_results/kb": text})
    budget = ToolResultBudgetMiddleware(backend, 8000)
    head = budget._kb_head(ToolMessage(content=text, tool_call_id="kb"), [body], "/large_tool_results/kb")
    assert "offset=0" in head.content
    tool = next(tool for tool in FilesystemMiddleware(backend=backend).tools if tool.name == "read_file")
    offset, pages, fragments = 0, [], []
    while offset is not None:
        result = backend.read("/large_tool_results/kb", offset, limit)
        fragments.append(result.file_data["content"])
        request = SimpleNamespace(tool_call={"name": "read_file", "args": {"file_path": "/large_tool_results/kb"}})
        message = await tool.coroutine(
            file_path="/large_tool_results/kb", runtime=SimpleNamespace(tool_call_id="read"), offset=offset, limit=limit
        )

        async def handler(_request, message=message):
            return message

        visible = await budget.awrap_tool_call(request, handler)
        assert visible.content == message.content  # No second truncation after advancing the cursor.
        pages.append(visible.content)
        if result.next_offset is not None:
            assert result.next_offset > offset
            assert re.search(rf"next offset {result.next_offset} @@", visible.content)
        offset = result.next_offset
        assert len(pages) < 1000
    restored = "\n".join(fragments).split("]\n", 1)[-1].replace("\n", "")
    assert restored == text.replace("\n", "")
    for i in range(16):
        assert f"section-{i}-subtotal:{i * 100}" in restored
    assert restored.endswith('TAIL_CHECK"]')
    assert backend._cache_read("large_tool_results/kb").decode() == text


def test_short_source_lines_keep_line_offsets_when_a_page_is_bounded(tmp_path):
    text = "\n".join(f"line-{i}" for i in range(400))
    backend = _backend(tmp_path, {"report.txt": text})
    ToolResultBudgetMiddleware(backend, 8000)
    result = backend.read("/report.txt", 10, 2000)
    assert result.total_lines == 400
    assert result.next_offset < 400
    assert result.file_data["content"].splitlines()[0] == "line-10"
    following = backend.read("/report.txt", result.next_offset, 1)
    assert following.file_data["content"] == f"line-{result.next_offset}"


def test_knowledge_resume_position_survives_a_model_budget_change(tmp_path):
    text = json_array_lines(["content " * 3000])
    backend = _backend(tmp_path, {"large_tool_results/kb": text})
    backend.set_read_budget(800)
    first = backend.read("/large_tool_results/kb", 0, 2000)
    before = backend.read("/large_tool_results/kb", first.next_offset, 1)
    backend.set_read_budget(3200)
    after = backend.read("/large_tool_results/kb", first.next_offset, 1)
    assert before == after
