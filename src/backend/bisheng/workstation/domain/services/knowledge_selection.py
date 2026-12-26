"""What the user picked for one message, written for the model (F021).

The knowledge tools of the workbench are always bound and take no selection, so
the model learns the picked knowledge bases, tags and skills from a note that
travels with the user's message. The note is never shown in the chat history.
"""

from __future__ import annotations

import re
from typing import Any

from loguru import logger

# ``UseKnowledgeBaseParam`` accepts at most this many ids per list.
_MAX_IDS = 50


def _clean(value: Any) -> str:
    """A name on one line, without the characters that could close or open the note's tags."""
    return re.sub(r"\s+", " ", re.sub(r"[<>]", "", str(value or ""))).strip()


def selected_ids(knowledge: Any) -> tuple[list[int], dict[int, int]]:
    """(knowledge base ids, pinned tag id by knowledge base) of either ``knowledge`` shape.

    A daily message carries the resolved list (``_knowledge_bases_info``), a deep
    research message the raw ``UseKnowledgeBaseParam`` dict.
    """
    if isinstance(knowledge, dict):
        raw = [*(knowledge.get("organization_knowledge_ids") or []), *(knowledge.get("knowledge_space_ids") or [])]
        pinned = {int(k): int(v) for k, v in (knowledge.get("knowledge_space_tag_filters") or {}).items()}
        return list(dict.fromkeys(int(i) for i in raw)), pinned
    rows = [kb for kb in (knowledge or []) if isinstance(kb, dict) and kb.get("id") is not None]
    pinned = {int(kb["id"]): int(kb["selected_tag_id"]) for kb in rows if kb.get("selected_tag_id") is not None}
    return list(dict.fromkeys(int(kb["id"]) for kb in rows)), pinned


def merge_knowledge(items: list[Any]) -> dict | None:
    """The union of several messages' selections, as a ``UseKnowledgeBaseParam`` dict.

    A knowledge base picked with different tags (or once without a tag) keeps no
    pinned tag: the union must not be narrower than any single message.
    """
    tags: dict[int, set[int | None]] = {}
    for item in items:
        ids, pinned = selected_ids(item)
        for kb_id in ids:
            tags.setdefault(kb_id, set()).add(pinned.get(kb_id))
    if not tags:
        return None
    if len(tags) > _MAX_IDS:
        logger.warning("[kb_selection] {} knowledge bases picked; only the first {} are kept", len(tags), _MAX_IDS)
    kept = dict(list(tags.items())[:_MAX_IDS])
    return {
        # Retrieval routes by the row's actual type, so one list is enough.
        "knowledge_space_ids": list(kept),
        "knowledge_space_tag_filters": {
            kb_id: next(iter(values)) for kb_id, values in kept.items() if len(values) == 1 and None not in values
        },
    }


# Next to the tag, because models keep the tag on the first search and drop it on a retry
# when only the system prompt says so.
_PINNED_TAG_RULE = "（检索本库时每次都用 filters 限定此标签；标签内没有结果时照实说明，不要去掉标签再查）"


async def _pinned_tag_name(kb_id: int, tag_id: int | None) -> str:
    if tag_id is None:
        return ""
    from bisheng.knowledge.domain.repositories.knowledge_space_tag_repository import KnowledgeSpaceTagRepository

    tags = await KnowledgeSpaceTagRepository().list_space_tags(kb_id)
    return next((tag.name for tag in tags if tag.id == tag_id), "")


async def _knowledge_lines(login_user: Any, knowledge: Any) -> list[str]:
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum
    from bisheng.workstation.domain.services.chat_service import _agent_search_conf, _knowledge_tags

    ids, pinned = selected_ids(knowledge)
    if not ids:
        return []
    rows = {kb.id: kb for kb in await KnowledgeDao.aget_list_by_ids(ids) if kb.type != KnowledgeTypeEnum.PRIVATE.value}
    allowed = await KnowledgeRag.afilter_usable_knowledge_ids(login_user, list(rows))
    kbs = [rows[i] for i in ids if i in rows and i in allowed]
    dropped = [i for i in ids if i not in rows or i not in allowed]
    logger.info("[kb_selection] user={} listed={} dropped={}", login_user.user_id, [kb.id for kb in kbs], dropped)
    if not kbs:
        return []
    tags_by_kb = await _knowledge_tags([{"id": kb.id} for kb in kbs], (await _agent_search_conf()).tag_list_limit)
    lines = ["知识库（优先检索；其中没有答案时，先查找并检索其他知识库，再下结论）："]
    for kb in kbs:
        line = f"- id={kb.id} 名称={_clean(kb.name)}"
        if picked := _clean(await _pinned_tag_name(kb.id, pinned.get(kb.id))):
            line += f" 选定标签={picked}{_PINNED_TAG_RULE}"
        names, omitted = tags_by_kb.get(str(kb.id), ([], 0))
        if names:
            line += f" 可用标签={'、'.join(_clean(name) for name in names)}"
            line += f"（另有 {omitted} 个未列出）" if omitted else ""
        lines.append(line)
    return lines


async def build_selection_note(login_user: Any, knowledge: Any, skills: list | None = None) -> str:
    """The note for one message, or "" when it picks nothing the user can still use."""
    lines = await _knowledge_lines(login_user, knowledge)
    if names := [name for name in (_clean(skill) for skill in skills or []) if name]:
        lines.append(f"技能：{'、'.join(names)}")
    return "\n".join(["<user_selection>", *lines, "</user_selection>"]) if lines else ""


def with_note(text: str, note: str | None) -> str:
    """The text the model reads for a message: what the user wrote, then the note."""
    return f"{text}\n\n{note}" if note else text


__all__ = ["build_selection_note", "merge_knowledge", "selected_ids", "with_note"]
