"""Task-mode context budgeting on top of deepagents (F087 P1).

Token counting (design.md decision 10): deepagents estimates four characters per
token, which undercounts Chinese by half or more. Here a CJK character counts as
one token, and the full-context count starts from the provider-reported total of
the latest model reply, so only the messages after it are estimated.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import math
from collections.abc import Iterator, Sequence
from typing import Any

from deepagents import HarnessProfile, register_harness_profile
from deepagents._models import get_model_provider
from deepagents.backends.utils import sanitize_tool_call_id
from deepagents.middleware.filesystem import (
    TOOLS_EXCLUDED_FROM_EVICTION,
    FilesystemMiddleware,
    _extract_text_from_message,
)
from deepagents.middleware.summarization import SummarizationMiddleware, compute_summarization_defaults
from langchain.agents.middleware.types import AgentMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage, get_buffer_string, trim_messages
from langchain_core.messages.utils import count_tokens_approximately
from loguru import logger

from bisheng.common.errcode.linsight import LinsightContextCompressFailedError

# Roughly what langchain's approximate counter adds per message for role/framing.
_PER_MESSAGE_OVERHEAD = 3
_CHARS_PER_TOKEN = 4

# CJK Unified Ideographs (+ Extension A), compatibility ideographs, Hiragana,
# Katakana, Hangul syllables, CJK symbols/punctuation and full-width forms.
_CJK_RANGES = (
    (0x3000, 0x303F),
    (0x3040, 0x30FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF),
    (0xFF00, 0xFFEF),
)


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return any(low <= code <= high for low, high in _CJK_RANGES)


def estimate_text_tokens(text: str) -> int:
    cjk = sum(1 for char in text if _is_cjk(char))
    other = len(text) - cjk
    return cjk + math.ceil(other / _CHARS_PER_TOKEN)


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    return ""


def _message_text(message: BaseMessage) -> str:
    text = _content_text(message.content)
    if isinstance(message, AIMessage):
        # Sent back with tool-calling requests (core/ai/llm/reasoning_passback.py),
        # so it occupies the context like the visible text does.
        reasoning = message.additional_kwargs.get("reasoning_content")
        if isinstance(reasoning, str):
            text += reasoning
        if message.tool_calls:
            text += json.dumps([call.get("args", {}) for call in message.tool_calls], ensure_ascii=False)
    return text


def estimate_tokens(messages: Sequence[BaseMessage], tools: Sequence[Any] | None = None) -> int:
    """CJK-aware estimate for a list of messages (and, optionally, tool schemas)."""
    total = sum(estimate_text_tokens(_message_text(message)) + _PER_MESSAGE_OVERHEAD for message in messages)
    if tools:
        total += estimate_text_tokens(
            json.dumps([_tool_schema(tool) for tool in tools], ensure_ascii=False, default=str)
        )
    return total


def _tool_schema(tool: Any) -> Any:
    if isinstance(tool, dict):
        return tool
    return {"name": getattr(tool, "name", ""), "description": getattr(tool, "description", "")}


def _reported_total(message: BaseMessage) -> int | None:
    if not isinstance(message, AIMessage) or not message.usage_metadata:
        return None
    total = message.usage_metadata.get("total_tokens")
    return total if isinstance(total, int) and total > 0 else None


def count_context_tokens(messages: Sequence[BaseMessage], tools: Sequence[Any] | None = None) -> int:
    """Tokens the next request will carry.

    The latest reply with provider usage reports input + output of its own call,
    which is exactly the context up to and including that reply; only later
    messages (typically fresh tool results) are estimated. A reply without usage
    (a degraded synthetic message, a provider that omits usage) is skipped in
    favour of an earlier one. Without any usage, everything is estimated.
    """
    for index in range(len(messages) - 1, -1, -1):
        base = _reported_total(messages[index])
        if base is not None:
            return base + estimate_tokens(messages[index + 1 :])
    return estimate_tokens(messages, tools)


# ---------------------------------------------------------------------------
# BiSheng summarization middleware (design.md decision 7)
# ---------------------------------------------------------------------------

# What langchain returns instead of raising when the summary call fails, or when
# trimming left nothing to summarise. Neither is a summary.
_SUMMARY_FAILURE_PREFIXES = ("Previous conversation was too long to summarize",)
_SUMMARY_ATTEMPTS = 2

# Set around the synchronous ``create_deep_agent`` assembly; per asyncio task.
_SUMMARIZER_ACTIVE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "bisheng_linsight_summarizer_active", default=False
)
_REGISTERED_PROVIDERS: set[str] = set()

# The user's own messages that a compression cuts off, carried from
# ``_partition_messages`` to ``_build_new_messages_with_path``. The framework
# calls the two back to back in the same context (automatic compression and the
# compact tool alike); a ContextVar keeps parallel subagent runs that share one
# middleware instance apart.
_PINNED_USER_TEXTS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "bisheng_linsight_pinned_user_texts", default=()
)
# additional_kwargs key on the summary message listing the pinned texts, so the
# next compression forwards them instead of re-reading them from a summary.
_PINNED_KEY = "bisheng_pinned_user_texts"


def _pinned_section(texts: Sequence[str]) -> str:
    body = "\n\n---\n\n".join(texts)
    return (
        "The user's own messages from the compressed part of this conversation follow verbatim. "
        "They still define the task, its constraints and the expected output; the summary after "
        "them records progress only and never replaces them.\n\n"
        f"<user_messages>\n{body}\n</user_messages>\n\n"
    )


class BishengSummarizationMiddleware(SummarizationMiddleware):
    """deepagents' summarization with task-mode budgets.

    With a known usable input: compress at 85%, keep 10%, hand the summary call
    at most half of the usable input, and count the full context from the
    provider-reported usage (``count_context_tokens``). With an unknown window:
    exactly the framework defaults (spec AC-08). In both modes a failed summary
    is retried once and then fails the task instead of replacing the history
    with an error string (spec AC-17, AC-18).

    The user's own messages that a compression cuts off go into the summary
    message verbatim and are forwarded by every later compression. Before this,
    the task instruction survived only as the summary model's paraphrase; on 106
    (2026-11-16) the third chained compression of a run restated the task as
    "review this prospectus for investment value" and the run wrote a report
    instead of the requested JSON.

    Its ``name`` is the class name, not the framework's public alias, so the
    harness-profile exclusion of ``SummarizationMiddleware`` leaves it in place.
    """

    def __init__(self, model: BaseChatModel, backend: Any, usable_input: int | None):
        if usable_input is None:
            defaults = compute_summarization_defaults(model)
            super().__init__(
                model=model,
                backend=backend,
                trigger=defaults["trigger"],
                keep=defaults["keep"],
                token_counter=count_tokens_approximately,
                trim_tokens_to_summarize=None,
                truncate_args_settings=defaults["truncate_args_settings"],
            )
        else:
            super().__init__(
                model=model,
                backend=backend,
                trigger=("fraction", 0.85),
                keep=("fraction", 0.10),
                # Partial counts (keep cut-off, trimming) must be a pure estimate:
                # a usage base only describes the whole context.
                token_counter=estimate_tokens,
                trim_tokens_to_summarize=max(1, usable_input // 2),
                truncate_args_settings={"trigger": ("fraction", 0.85), "keep": ("fraction", 0.10)},
            )
        self._usable_input = usable_input
        # langchain 1.5 wraps the summary model in ``with_retry`` (3 attempts with
        # backoff) and raises when they run out. F087 AC-17 allows ONE retry and it
        # is ours (``_create_summary``), so the hidden one is removed: left in, a
        # failing summary would cost up to six model calls before the task fails.
        self._lc_helper._summary_model = self._lc_helper.model
        if usable_input is not None:
            # langchain trims with start_on="human"; a task-mode history has a
            # human message only at its head, so the trimmed tail came back empty
            # and every compression replaced the history with a canned sentence.
            self._lc_helper._trim_messages_for_summary = self._trim_for_summary

    def _trim_for_summary(self, messages: list) -> list:
        """Fit the summary input into half the usable input, keeping its newest part.

        Keeps the leading human message (the task instruction, or the previous
        summary) when it fits in half the budget, then the newest messages that
        fit, starting at an AI or human message so no tool result is orphaned.
        If even the newest step alone is too big, its text is clipped into one
        message so the summary model still sees the latest work.
        """
        budget = self._lc_helper.trim_tokens_to_summarize
        if not messages or estimate_tokens(messages) <= budget:
            return messages
        head = messages[:1] if isinstance(messages[0], HumanMessage) else []
        if head and estimate_tokens(head) > budget // 2:
            head = []
        rest = messages[len(head) :]
        remaining = max(1, budget - estimate_tokens(head))
        try:
            tail = trim_messages(
                rest,
                max_tokens=remaining,
                token_counter=estimate_tokens,
                strategy="last",
                start_on=("human", "ai"),
                allow_partial=False,
            )
        except Exception:
            # Same spirit as langchain's own fallback, but within budget: an
            # unexpected message shape falls back to the clipped-text path below.
            logger.opt(exception=True).warning("[linsight-context-window] trim_messages failed; clipping text")
            tail = []
        if not tail:
            text = get_buffer_string(rest)
            tail = [HumanMessage(content=_clip_suffix_to_tokens(text, remaining))]
        return [*head, *tail]

    def _count_tokens(self, messages, system_message, tools) -> int:
        if self._usable_input is None:
            return super()._count_tokens(messages, system_message, tools)
        counted = [system_message, *messages] if system_message is not None else list(messages)
        return count_context_tokens(counted, tools)

    def _partition_messages(self, conversation_messages: list, cutoff_index: int) -> tuple[list, list]:
        to_summarize, preserved = super()._partition_messages(conversation_messages, cutoff_index)
        texts: list[str] = []
        for message in to_summarize:
            if not isinstance(message, HumanMessage):
                continue
            if self._is_summary_message(message):
                texts.extend(message.additional_kwargs.get(_PINNED_KEY) or ())
            elif text := _content_text(message.content).strip():
                texts.append(text)
        _PINNED_USER_TEXTS.set(tuple(dict.fromkeys(texts)))
        return to_summarize, preserved

    def _build_new_messages_with_path(self, summary: str, file_path: str | None) -> list:
        texts = _PINNED_USER_TEXTS.get()
        _PINNED_USER_TEXTS.set(())
        messages = super()._build_new_messages_with_path(summary, file_path)
        if not texts:
            return messages
        head = messages[0]
        return [
            HumanMessage(
                content=_pinned_section(texts) + _content_text(head.content),
                additional_kwargs={**head.additional_kwargs, _PINNED_KEY: list(texts)},
            ),
            *messages[1:],
        ]

    def _check_summary(self, summary: str, attempt: int) -> bool:
        if not summary.startswith(_SUMMARY_FAILURE_PREFIXES):
            return True
        logger.error(
            "[linsight-context-window] summary generation failed (attempt {}/{}): {}",
            attempt,
            _SUMMARY_ATTEMPTS,
            summary,
        )
        return False

    # F132 (R3): the compaction file conversation_history/*.md gets memory tool
    # calls redacted; the state passed on to the summary is left as it is (R4).
    # ``session_id`` names the history file (deepagents 0.7; 0.6 derived the name
    # from the thread id inside the base method).
    def _offload_to_backend(self, backend: Any, messages: list, session_id: str) -> Any:
        from bisheng.linsight.domain.services.memory_turns import redact_messages

        return super()._offload_to_backend(backend, redact_messages(messages), session_id)

    async def _aoffload_to_backend(self, backend: Any, messages: list, session_id: str) -> Any:
        from bisheng.linsight.domain.services.memory_turns import redact_messages

        return await super()._aoffload_to_backend(backend, redact_messages(messages), session_id)

    def _summary_error(self, exc: Exception, attempt: int) -> str:
        """Record a summary call that raised; returns the text kept for the error."""
        logger.opt(exception=True).error(
            "[linsight-context-window] summary generation failed (attempt {}/{})", attempt, _SUMMARY_ATTEMPTS
        )
        return f"{type(exc).__name__}: {exc}"

    # A failed summary shows up in two ways. langchain 1.5 raises the model error
    # (1.3 returned an "Error generating summary" string instead); the "too long to
    # summarize" sentence is still returned as text. Both count as a failed attempt.
    def _create_summary(self, messages_to_summarize: list) -> str:
        failure = ""
        for attempt in range(1, _SUMMARY_ATTEMPTS + 1):
            try:
                summary = super()._create_summary(messages_to_summarize)
            except Exception as exc:
                failure = self._summary_error(exc, attempt)
                continue
            if self._check_summary(summary, attempt):
                return summary
            failure = summary
        raise LinsightContextCompressFailedError(msg=failure)

    async def _acreate_summary(self, messages_to_summarize: list) -> str:
        failure = ""
        for attempt in range(1, _SUMMARY_ATTEMPTS + 1):
            try:
                summary = await super()._acreate_summary(messages_to_summarize)
            except Exception as exc:
                failure = self._summary_error(exc, attempt)
                continue
            if self._check_summary(summary, attempt):
                return summary
            failure = summary
        raise LinsightContextCompressFailedError(msg=failure)


def _summarizer_guard() -> list[AgentMiddleware]:
    """harness-profile ``extra_middleware`` factory: adds nothing, only checks.

    The profile drops the framework's summarization for this provider in every
    process-wide build; ours is passed in ``middleware=`` by create_linsight_agent.
    A build outside ``bisheng_summarization()`` would silently run with no
    summarization at all, so it fails loudly instead.
    """
    if not _SUMMARIZER_ACTIVE.get():
        raise RuntimeError("deep agent assembled outside bisheng_summarization(); no summarizer configured")
    return []


def _ensure_profile(provider: str) -> None:
    if provider in _REGISTERED_PROVIDERS:
        return
    register_harness_profile(
        provider,
        HarnessProfile(excluded_middleware=frozenset({"SummarizationMiddleware"}), extra_middleware=_summarizer_guard),
    )
    _REGISTERED_PROVIDERS.add(provider)


@contextlib.contextmanager
def bisheng_summarization(model: BaseChatModel) -> Iterator[bool]:
    """Drop deepagents' summarization from every graph ``create_deep_agent`` builds here.

    Registers (once per provider) a harness profile excluding the framework's
    ``SummarizationMiddleware``. Yields whether it applies: the caller must then
    put a ``BishengSummarizationMiddleware`` FIRST in the main ``middleware=`` list
    and in each subagent's list, so it wraps the resilience middleware as the
    framework's did (a retry inside resilience must not re-run compression).
    A model whose provider cannot be determined keeps the framework middleware
    (yields False).
    """
    provider = get_model_provider(model)
    if not provider:
        yield False
        return
    _ensure_profile(provider)
    token = _SUMMARIZER_ACTIVE.set(True)
    try:
        yield True
    finally:
        _SUMMARIZER_ACTIVE.reset(token)


# ---------------------------------------------------------------------------
# Per-result budget (spec AC-19, AC-20)
# ---------------------------------------------------------------------------

# Share of the usable input one tool result may take: equal to what compression
# keeps verbatim, so a fresh result is never folded into the summary at once.
RESULT_SHARE = 0.10

_READ_FILE = "read_file"
# Self-truncating listing/search tools: offloading their output would only invite
# another listing, so they are clipped with a "narrow it down" hint instead.
_SEARCH_TOOLS = ("ls", "glob", "grep")
# F132: memory tool results are clipped in place, never offloaded to the workspace.
# F132: the built-in memory tools (exact names; other "memory_*" tools are untouched).
_MEMORY_TOOL_NAMES = frozenset({"memory_write", "memory_search"})
_MEMORY_TRUNCATION_HINT = "\n\n（记忆检索结果过长，已截断；请缩小检索范围或减少条数后重试。）"
_SEARCH_TRUNCATION_HINT = (
    "\n\n[结果超过本模型单次可读的长度，已截断。请缩小路径范围或改用更具体的匹配条件后重试。]"
    "\n[Output truncated: it exceeds what this model can read at once. Narrow the path or pattern.]"
)
# F028: an oversized knowledge result shows the model its top chunks, not the
# framework's 5+5-line preview; the full result is still offloaded.
_KB_TOOL = "search_knowledge_bases"


def _is_knowledge_result(request):
    metadata = getattr(getattr(request, "tool", None), "metadata", None) or {}
    return (request.tool_call or {}).get("name") == _KB_TOOL or metadata.get("knowledge_result") is True


_KB_OFFLOAD_NOTE = (
    "\n\n[共 {total} 条结果，上面是排名最前的 {shown} 条。完整结果已保存到 {path}，每行一条；"
    "需要更多内容时，用 read_file 从 offset={next_offset} 开始分页读取。]"
    "\n[{total} results; the top {shown} are shown above. The full result is saved at {path}, one per line. "
    "Read the rest with read_file starting at offset={next_offset}.]"
)
_READ_TRUNCATION_HINT = (
    "\n\n[输出超过本模型单次可读的长度，已截断。请用 read_file 的 offset / limit 参数分页继续读取 {file_path}。]"
    "\n[Output truncated: it exceeds what this model can read at once. Page through {file_path} "
    "with read_file offset / limit.]"
)


class _ResultEvictor(FilesystemMiddleware):
    """Never placed in a middleware stack: borrows the framework's offload writing
    (backend resolution, ``/large_tool_results/`` naming, preview, ``Command``
    handling) and only swaps the size test for a CJK-aware token count."""

    def __init__(self, backend: Any, limit_tokens: int):
        # Any positive limit enables eviction in the base class; the real test
        # happens in the overrides below.
        super().__init__(backend=backend, tool_token_limit_before_evict=1)
        self._limit_tokens = limit_tokens

    def _within_budget(self, message) -> bool:
        return estimate_text_tokens(_extract_text_from_message(message)) <= self._limit_tokens

    def _process_large_message(self, message, resolved_backend):
        if self._within_budget(message):
            return message, False
        return super()._process_large_message(message, resolved_backend)

    async def _aprocess_large_message(self, message, resolved_backend):
        if self._within_budget(message):
            return message, False
        return await super()._aprocess_large_message(message, resolved_backend)


def json_array_lines(items: Sequence[Any]) -> str:
    """A JSON array with exactly one item per line: item ``k`` (1-based) is on line ``k + 1``."""
    if not items:
        return "[]"
    return "[\n" + ",\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n]"


def _clip_suffix_to_tokens(text: str, limit_tokens: int) -> str:
    """Longest suffix of ``text`` whose CJK-aware estimate fits ``limit_tokens``."""
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_text_tokens(text[len(text) - middle :]) <= limit_tokens:
            low = middle
        else:
            high = middle - 1
    return text[len(text) - low :]


def _clip_to_tokens(text: str, limit_tokens: int) -> str:
    """Longest prefix of ``text`` whose CJK-aware estimate fits ``limit_tokens``."""
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_text_tokens(text[:middle]) <= limit_tokens:
            low = middle
        else:
            high = middle - 1
    return text[:low]


class ToolResultBudgetMiddleware(AgentMiddleware):
    """Cap one tool result at 10% of the usable input (F087 design decision 7, AC-19/20).

    Sits INSIDE the framework's FilesystemMiddleware (BiSheng middleware is
    appended after it), so it sees each result first: an oversized result is
    offloaded to ``/large_tool_results/<tool_call_id>`` with a preview, an
    oversized ``read_file`` page is clipped with a pagination hint (offloading a
    read would only invite reading it again). The framework's own 80000-character
    threshold never fires on what is left. Only mounted when the window is known.
    """

    def __init__(self, backend: Any, usable_input: int):
        super().__init__()
        self._limit_tokens = max(1, int(usable_input * RESULT_SHARE))
        if hasattr(backend, "set_read_budget"):
            backend.set_read_budget(self._limit_tokens)
        self._evictor = _ResultEvictor(backend, self._limit_tokens)

    def _clip_read(self, request, result):
        file_path = ((request.tool_call or {}).get("args") or {}).get("file_path", "")
        return self._clip(result, _READ_TRUNCATION_HINT.format(file_path=file_path))

    def _clip(self, result, hint: str):
        if not isinstance(result, ToolMessage) or not isinstance(result.content, str):
            return result
        if estimate_text_tokens(result.content) <= self._limit_tokens:
            return result
        clipped = _clip_to_tokens(result.content, max(1, self._limit_tokens - estimate_text_tokens(hint)))
        return result.model_copy(update={"content": clipped + hint})

    def _kb_items(self, result) -> list | None:
        """The items of an over-budget knowledge result, or None to leave it to the default path."""
        if not isinstance(result, ToolMessage) or not isinstance(result.content, str):
            return None
        if estimate_text_tokens(result.content) <= self._limit_tokens:
            return None
        try:
            items = json.loads(result.content)
        except ValueError:
            return None
        return items if isinstance(items, list) else None

    def _kb_head(self, result: ToolMessage, items: list, path: str) -> ToolMessage:
        """Top-ranked items that fit the budget, plus where the rest is."""
        total = len(items)
        note_cost = estimate_text_tokens(
            _KB_OFFLOAD_NOTE.format(total=total, shown=total, path=path, next_offset=total)
        )
        budget, shown = self._limit_tokens - note_cost, 0
        for item in items:
            # +1 for the line break and comma around each item
            budget -= estimate_text_tokens(json.dumps(item, ensure_ascii=False)) + 1
            if budget < 0:
                break
            shown += 1
        # Line 0 is "[", item k (1-based) is on 0-indexed line k: the next unseen
        # item is on line shown + 1.
        next_offset = shown + 1
        read_chars = getattr(self._evictor.backend, "read_max_chars", 60000)
        fragment_chars = getattr(self._evictor.backend, "tool_result_line_chars", read_chars - 16)
        if any(len(line) > fragment_chars for line in result.content.splitlines()):
            next_offset = 0  # A virtual-line read view has a different resume index.
        note = _KB_OFFLOAD_NOTE.format(total=total, shown=shown, path=path, next_offset=next_offset)
        return result.model_copy(update={"content": json_array_lines(items[:shown]) + note})

    def _kb_path(self, result: ToolMessage) -> str:
        return f"{self._evictor._large_tool_results_prefix}/{sanitize_tool_call_id(result.tool_call_id)}"

    def _offload_kb(self, result):
        items = self._kb_items(result)
        if items is None:
            return self._evictor._intercept_large_tool_result(result)
        path = self._kb_path(result)
        written = self._evictor.backend.write(path, result.content)
        if written is None or written.error:
            return self._evictor._intercept_large_tool_result(result)
        return self._kb_head(result, items, written.path or path)

    async def _aoffload_kb(self, result):
        items = self._kb_items(result)
        if items is None:
            return await self._evictor._aintercept_large_tool_result(result)
        path = self._kb_path(result)
        written = await self._evictor.backend.awrite(path, result.content)
        if written is None or written.error:
            return await self._evictor._aintercept_large_tool_result(result)
        return self._kb_head(result, items, written.path or path)

    def wrap_tool_call(self, request, handler):
        result = handler(request)
        name = (request.tool_call or {}).get("name")
        if _is_knowledge_result(request):
            return self._offload_kb(result)
        if name == _READ_FILE:
            return self._clip_read(request, result)
        if name in _SEARCH_TOOLS:
            return self._clip(result, _SEARCH_TRUNCATION_HINT)
        if name in _MEMORY_TOOL_NAMES:
            # F132 (R3): a memory result is never written to the workspace.
            return self._clip(result, _MEMORY_TRUNCATION_HINT)
        if name in TOOLS_EXCLUDED_FROM_EVICTION:
            return result
        return self._evictor._intercept_large_tool_result(result)

    async def awrap_tool_call(self, request, handler):
        result = await handler(request)
        name = (request.tool_call or {}).get("name")
        if _is_knowledge_result(request):
            return await self._aoffload_kb(result)
        if name == _READ_FILE:
            return self._clip_read(request, result)
        if name in _SEARCH_TOOLS:
            return self._clip(result, _SEARCH_TRUNCATION_HINT)
        if name in _MEMORY_TOOL_NAMES:
            # F132 (R3): a memory result is never written to the workspace.
            return self._clip(result, _MEMORY_TRUNCATION_HINT)
        if name in TOOLS_EXCLUDED_FROM_EVICTION:
            return result
        return await self._evictor._aintercept_large_tool_result(result)


# The framework's own eviction threshold (FilesystemMiddleware tool_token_limit_before_evict).
_FRAMEWORK_EVICT_TOKENS = 20000


class KnowledgeResultBudgetMiddleware(ToolResultBudgetMiddleware):
    """Unknown context window (F028): only the knowledge result gets the top-chunk
    preview, at the framework's own eviction size. Every other tool keeps the
    framework's behaviour, as before."""

    def __init__(self, backend: Any):
        super().__init__(backend, int(_FRAMEWORK_EVICT_TOKENS / RESULT_SHARE))

    def wrap_tool_call(self, request, handler):
        if not _is_knowledge_result(request):
            return handler(request)
        return super().wrap_tool_call(request, handler)

    async def awrap_tool_call(self, request, handler):
        if not _is_knowledge_result(request):
            return await handler(request)
        return await super().awrap_tool_call(request, handler)
