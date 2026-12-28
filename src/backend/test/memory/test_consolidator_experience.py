"""P1: experience consolidation from deep-research rounds (AC-50, AC-54, AC-55)."""

import json
from unittest.mock import AsyncMock

from loguru import logger
from sqlmodel import select

from bisheng.memory.domain.models.memory_item import MemoryItem
from bisheng.memory.domain.repositories import _db
from bisheng.memory.domain.services import metrics as m
from bisheng.memory.domain.services.consolidation_content import ConsolidationContent
from bisheng.memory.domain.services.consolidation_linsight import LinsightRoundConsolidation
from bisheng.memory.domain.services.consolidation_prompt import (
    CHAT_INSTRUCTIONS,
    CUSTOM_PROMPT_RULES,
    LINSIGHT_INSTRUCTIONS,
)
from bisheng.memory.domain.services.resident import ResidentService
from bisheng.memory.domain.services.search import SearchService
from test.memory.conftest import TENANT_A, USER_1
from test.memory.test_consolidator_linsight import _add_round, _seed_chat


async def _run_round(memory_db, service, llm, answer):
    _seed_chat(memory_db)
    _add_round(memory_db, 501)

    async def reader(chat_id, message_id):
        return {"finished": True, "question": "调研国内向量数据库选型，按我的固定格式出报告", "answer": "报告正文……"}

    llm.answers = [answer]
    step = LinsightRoundConsolidation(service=service, content=ConsolidationContent(llm), reader=reader)
    await step(TENANT_A, USER_1)


async def test_ac50_round_uses_experience_prompt_and_yields_experience_item(
    memory_db, service, llm, make_ctx, kv, index, details
):
    answer = json.dumps(
        {
            "candidates": [
                {
                    "content": "做选型调研时先列评估维度再填数据，用户认可这样效果好",
                    "type": "experience",
                    "pinned": True,
                }
            ]
        },
        ensure_ascii=False,
    )
    await _run_round(memory_db, service, llm, answer)
    assert LINSIGHT_INSTRUCTIONS.splitlines()[0] in llm.prompts[0]
    async with _db.async_session() as s:
        items = list((await s.exec(select(MemoryItem))).all())
    assert [(i.type, i.pinned, i.source_scene, i.origin) for i in items] == [("experience", False, "linsight", "auto")]

    resident = ResidentService(kv=kv, metrics=m.MemoryMetrics(kv))
    ctx = make_ctx()
    search = SearchService(index=index, details=details, metrics=m.MemoryMetrics(kv))
    related = await resident.related(ctx, "调研 RAG 选型的评估维度", [], search=search)
    assert "先列评估维度" in related.text  # AC-55: next deep-research task finds it by the task question
    assert "先列评估维度" not in (await resident.resident(ctx, "chat")).text  # AC-54


async def test_daily_sessions_keep_the_chat_prompt(memory_db, service, llm, make_ctx):
    await ConsolidationContent(llm).from_messages(make_ctx(scene="daily"), [("用户", "我在华东区")])
    assert LINSIGHT_INSTRUCTIONS.splitlines()[0] not in llm.prompts[0]


async def test_f023_custom_prompt_replaces_only_the_chat_instructions(memory_db, llm, make_ctx):
    """F023 AC-05, AC-06: conversations use the edited prompt plus fixed rules; deep research does not."""
    content = ConsolidationContent(llm, prompt_loader=AsyncMock(return_value='记录业务术语，例如 {"a": 1} {today}'))
    for scene in ("daily", "assistant", "workflow"):
        await content.from_messages(make_ctx(scene=scene), [("用户", "我在华东区")])
        prompt = llm.prompts[-1]
        assert prompt.startswith('记录业务术语，例如 {"a": 1} {today}\n\n' + CUSTOM_PROMPT_RULES)
        assert CHAT_INSTRUCTIONS not in prompt
        assert "[用户] 我在华东区" in prompt and '{"candidates"' in prompt
    await content.from_messages(make_ctx(scene="linsight"), [("用户", "我在华东区")])
    assert llm.prompts[-1].startswith(LINSIGHT_INSTRUCTIONS) and "业务术语" not in llm.prompts[-1]


async def test_f023_default_prompt_text_is_unchanged(memory_db, llm, make_ctx):
    """F023 AC-07: without a custom prompt nothing is added to the built-in text."""
    await ConsolidationContent(llm, prompt_loader=AsyncMock(return_value=None)).from_messages(
        make_ctx(scene="workflow"), [("用户", "我在华东区")]
    )
    assert llm.prompts[0].startswith(CHAT_INSTRUCTIONS + "\n用户时区下今天是")
    assert CUSTOM_PROMPT_RULES not in llm.prompts[0]


async def test_f023_log_has_counts_but_no_text(memory_db, llm, make_ctx):
    """F023 AC-10: one candidate dropped by the content rules is visible as candidates=2 ops=1."""
    llm.answers = [
        json.dumps({"candidates": [{"content": "用户在华东区"}, {"content": "用户明天出差"}]}, ensure_ascii=False)
    ]
    lines = []
    sink = logger.add(lines.append, level="INFO", format="{message}")
    try:
        await ConsolidationContent(llm, prompt_loader=AsyncMock(return_value="业务规则")).from_messages(
            make_ctx(scene="workflow"), [("用户", "我在华东区"), ("系统", "好的")]
        )
    finally:
        logger.remove(sink)
    line = next(text for text in lines if "user_messages=" in text)
    assert "user_messages=1 system_messages=1 candidates=2 ops=1 custom_prompt=True" in line
    assert not any(word in line for word in ("华东区", "业务规则", "好的"))
