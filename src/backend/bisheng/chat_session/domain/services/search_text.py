"""Only project rendered message content. Never stringify a tool or an event envelope."""

import json

from bisheng.common.utils.think_tags import ThinkBlockStreamFilter

CATEGORIES = (
    "question",
    "answer",
    "agent_answer",
    "output_msg",
    "stream_msg",
    "output_with_choose_msg",
    "output_with_input_msg",
)


def visible_text(category, raw):
    if category not in CATEGORIES or not raw:
        return ""
    value = raw
    if raw.lstrip().startswith(("{", "[")):
        try:
            value = json.loads(raw)
        except ValueError:
            if category not in ("question", "answer"):
                return ""
    if isinstance(value, dict):
        fields = (
            ("query", "question", "text", "input", "msg")
            if category == "question"
            else ("msg", "answer", "text", "content")
        )
        value = next((value[k] for k in fields if isinstance(value.get(k), str)), "")
    if not isinstance(value, str):
        return ""
    if category == "question":
        return value
    return ThinkBlockStreamFilter().feed(value)


def fragment(body, keyword):
    folded = body.lower()
    start = folded.find(keyword.lower())
    if start < 0:
        return None
    left = max(0, start - 20)
    right = start + len(keyword) + 20
    return ("…" if left else "") + body[left:right] + ("…" if right < len(body) else "")
