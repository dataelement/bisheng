"""F002 T008: every agent prompt teaches the same knowledge search strategy, IFF the tool is bound.

覆盖 AC: AC-24, AC-25
"""

from bisheng.linsight.domain.services.agent_factory import (
    _KB_TOOL_NAME,
    _build_direct_system_prompt,
    _build_linsight_system_prompt,
    _build_researcher_prompt,
    _kb_search_strategy_lines,
)

STRATEGY_MARKS = ("先用概括性的查询", "按标签限定", "retrieval_summary", "top_k")


def _has_strategy(prompt: str) -> bool:
    return all(mark in prompt for mark in STRATEGY_MARKS)


def test_strategy_in_direct_planned_researcher():
    prompts = (
        _build_direct_system_prompt({_KB_TOOL_NAME, "task", "write_file", "read_file"}),
        _build_linsight_system_prompt(True),
        _build_researcher_prompt(True),
    )
    for prompt in prompts:
        assert _has_strategy(prompt)
        assert _KB_TOOL_NAME in prompt
        assert "__KB_" not in prompt and "__SEARCH_" not in prompt  # no unresolved template marker


def test_no_kb_no_strategy():
    prompts = (
        _build_direct_system_prompt({"task", "write_file", "read_file"}),
        _build_linsight_system_prompt(False),
        _build_researcher_prompt(False),
    )
    for prompt in prompts:
        assert not any(mark in prompt for mark in STRATEGY_MARKS)
        assert _KB_TOOL_NAME not in prompt


def test_no_knowledge_id_delegate_rule():
    for prompt in (
        _build_direct_system_prompt({_KB_TOOL_NAME, "task"}),
        _build_linsight_system_prompt(True),
    ):
        assert "knowledge_id" not in prompt


def test_strategy_has_no_fixed_counts():
    # Feedback rule: no fixed-number examples for how many times to search.
    text = _kb_search_strategy_lines(_KB_TOOL_NAME)
    assert not any(ch.isdigit() for ch in text)


DISCOVERY = "list_knowledge_bases"


def _discovery_prompts() -> tuple[str, str]:
    return (
        _build_direct_system_prompt({_KB_TOOL_NAME, DISCOVERY, "task", "write_file", "read_file"}),
        _build_linsight_system_prompt(True, kb_discovery=True),
    )


def test_discovery_rules_only_with_the_list_tool():
    """F021 AC-05, AC-06, AC-07, AC-16, AC-18."""
    for prompt in _discovery_prompts():
        assert _has_strategy(prompt)
        for mark in (DISCOVERY, "<user_selection>", "不查找也不检索知识库", "所选范围之外", "子代理看不到"):
            assert mark in prompt
        assert "用户选定的知识库/知识空间" not in prompt and "工具描述里列出" not in prompt
    assert DISCOVERY in _build_researcher_prompt(True, kb_discovery=True)
    for prompt in (
        _build_direct_system_prompt({_KB_TOOL_NAME, "task"}, skills_present=True, unattended=True),
        _build_linsight_system_prompt(True, skills_present=True, unattended=True),
        _build_researcher_prompt(True),
    ):
        assert DISCOVERY not in prompt and "user_selection" not in prompt


def test_html_only_run_does_not_need_markdown_just_because_the_tools_are_bound():
    always = "（始终）"
    assert always not in _build_linsight_system_prompt(True, kb_discovery=True)
    assert always in _build_linsight_system_prompt(True, kb_discovery=True, has_web_search=True)
    assert always in _build_linsight_system_prompt(True)
