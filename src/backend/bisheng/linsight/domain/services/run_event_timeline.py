"""Order of a run's events, kept for readers that receive a ``resync``.

``run_event_stream`` trims the event Stream to its last entries. The snapshot
hash keeps the whole ``text`` and ``thinking`` of the run as two strings, which
says neither where a tool call sat between them nor which tools ran at all. This
module owns the Redis list that records it: one *mark* per tool call frame,
question and answer, and one per change of text segment. A mark carries the byte
length ``text`` and ``thinking`` had when it was written, so the strings can be
cut back into deltas at the right places without being stored twice.

Mark format (written by the Lua script of ``run_event_stream.append``)::

    <bytes of text> <bytes of thinking> <event type> <data json>

``data`` of a ``text`` / ``thinking`` mark holds the segment fields only.
"""

from __future__ import annotations

import json
from typing import Any

from loguru import logger

TIMELINE_KEY = "bisheng:run:timeline:{{{cid}}}"
# Events a reader needs in order besides ``text`` / ``thinking``.
STEP_TYPES = frozenset({"tool_call", "ask_user", "ask_user_answered"})
# Bounds the list of a runaway run. The oldest marks go first; the text they
# covered is still sent, ahead of everything else.
TIMELINE_MAXLEN = 10000


def timeline_key(conversation_id: str) -> str:
    return TIMELINE_KEY.format(cid=conversation_id)


def build_timeline(text: str, thinking: str, marks: list[Any]) -> list[dict[str, Any]]:
    """Rebuild the ordered events ``[{type, data}]`` of a run from its marks.

    Applying them one by one gives the state a reader has that received every
    event live. Returns ``[]`` when nothing was marked (a run written by a node
    that does not record marks yet); the caller then only has the two strings.
    """
    if not marks:
        return []
    raw = {"text": text.encode(), "thinking": thinking.encode()}
    done = {"text": 0, "thinking": 0}
    segment: dict[str, dict] = {"text": {}, "thinking": {}}
    events: list[dict[str, Any]] = []

    def take(kind: str, end: int) -> None:
        part = raw[kind][done[kind] : end].decode(errors="ignore")
        done[kind] = max(done[kind], end)
        if part:
            events.append({"type": kind, "data": {"text": part, **segment[kind]}})

    for mark in marks:
        line = mark.decode() if isinstance(mark, bytes) else str(mark)
        try:
            text_end, thinking_end, kind, payload = line.split(" ", 3)
            data = json.loads(payload)
            ends = int(text_end), int(thinking_end)
        except ValueError:
            logger.warning("run event timeline holds an unreadable mark, skipped")
            continue
        # Only one of the two grew since the previous mark: a switch is marked.
        take("thinking", ends[1])
        take("text", ends[0])
        if kind in raw:
            segment[kind] = data
        else:
            events.append({"type": kind, "data": data})
    take("thinking", len(raw["thinking"]))
    take("text", len(raw["text"]))
    return events
