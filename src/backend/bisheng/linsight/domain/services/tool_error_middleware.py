"""Turn a tool exception into an error ``ToolMessage`` so the run goes on (F006 decision 22).

Without this, ToolNode re-raises any exception that is not a
``ToolInvocationError`` and the whole run stops (``tool_node.py:383-391``). That
includes the permission and personal-switch refusals ``ToolExecutor._arun``
raises outside its own try block (AC-41).

Mounted on the main agent and the researcher subagent, always, whether or not
``DeferredToolsMiddleware`` is mounted. It sits innermost in the tool-call
chain, so outer middleware (tool-loop breaker, resilience) still see the error
result and count it.

Not converted:
- ``task``: ``SubagentContextOverflowMiddleware`` turns a ``ContextOverflowError``
  of a subagent into a result in an outer layer (F087); catching it here first
  would change that.
- ``GraphBubbleUp`` (HITL interrupts and other graph control flow) and
  ``asyncio.CancelledError``: they must reach the graph.
"""

from __future__ import annotations

import json

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langgraph.errors import GraphBubbleUp
from loguru import logger

from bisheng.common.services.failure_context import IMAGE_EDIT_FAILURE, FailureContextAdapter
from bisheng_langchain.gpts.tools.image_generation.tool import ImageEditRejected

_PASSTHROUGH_TOOLS = frozenset({"task"})


def _error_message(request, exc: Exception) -> ToolMessage:
    call = request.tool_call or {}
    name = call.get("name") or ""
    logger.opt(exception=exc).warning("tool {} failed; the error goes back to the agent", name)
    if isinstance(exc, ImageEditRejected):
        # The event stream keeps only content. A structured error survives projection and replay.
        content = json.dumps(
            {"error": IMAGE_EDIT_FAILURE, "reference_id": FailureContextAdapter.reference(exc)}, ensure_ascii=False
        )
    else:
        detail = str(exc).strip() if isinstance(exc, PermissionError) else ""
        reference = FailureContextAdapter.safe_detail(exc)
        content = f"工具 {name} 调用失败：{detail}（{reference}）" if detail else f"工具 {name} 调用失败：{reference}"
    return ToolMessage(content=content, tool_call_id=call.get("id") or "", name=name, status="error")


class ToolErrorToMessageMiddleware(AgentMiddleware):
    """Every tool except ``task``: an exception becomes an error ``ToolMessage``."""

    def __init__(self) -> None:
        super().__init__()
        self.tools = []

    @property
    def name(self) -> str:
        return "ToolErrorToMessage"

    def wrap_tool_call(self, request, handler):
        if (request.tool_call or {}).get("name") in _PASSTHROUGH_TOOLS:
            return handler(request)
        try:
            return handler(request)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            return _error_message(request, exc)

    async def awrap_tool_call(self, request, handler):
        if (request.tool_call or {}).get("name") in _PASSTHROUGH_TOOLS:
            return await handler(request)
        try:
            return await handler(request)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            # asyncio.CancelledError is a BaseException and is never caught here.
            return _error_message(request, exc)
