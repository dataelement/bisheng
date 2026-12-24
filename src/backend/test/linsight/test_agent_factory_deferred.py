"""F006 T306: where the two new middlewares sit and what the prompt says (decisions 18, 22).

AC-36 / AC-38 / AC-40 / AC-43 / AC-45; pitfalls #29, #30, #53.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool, tool

from bisheng.linsight.domain.services import agent_factory
from bisheng.linsight.domain.services.deferred_tools_middleware import (
    SEARCH_TOOLS_NAME,
    DeferredToolPool,
    DeferredToolsMiddleware,
)
from bisheng.linsight.domain.services.resilience_middleware import LinsightModelResilienceMiddleware
from bisheng.linsight.domain.services.skills_prompt import LinsightSkillsMiddleware
from bisheng.linsight.domain.services.tool_error_middleware import ToolErrorToMessageMiddleware
from bisheng.linsight.domain.services.tool_search_index import PoolEntry

WEATHER = PoolEntry(tool_id=31, tool_key="weather", name="天气查询", is_preset=1)
CRM = PoolEntry(tool_id=41, tool_key="crm_ab12", name="crm", is_preset=2)


async def _init(entry):
    return StructuredTool.from_function(func=lambda x="": f"{entry.tool_key}:{x}", name=entry.tool_key, description="t")


def _pool(searchable=(WEATHER,), dependency=()):
    return DeferredToolPool(
        searchable=list(searchable),
        dependency=list(dependency),
        tool_aliases={"crm": "crm_ab12"} if dependency else {},
        snapshot={"pinned": []},
        init_tool=_init,
    )


@pytest.fixture
def factory_env(monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}

    def fake_create_deep_agent(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(name="agent")

    from bisheng.core.config.settings import LinsightConf

    monkeypatch.setattr("deepagents.create_deep_agent", fake_create_deep_agent)
    monkeypatch.setattr(agent_factory, "_resolve_model", AsyncMock(return_value=(SimpleNamespace(), False)))
    monkeypatch.setattr(agent_factory, "settings", SimpleNamespace(get_linsight_conf=lambda: LinsightConf()))
    return captured


def _session(**extra):
    return SimpleNamespace(id="sv-1", session_id="chat-1", tenant_id=1, user_id=1, question="q", api_meta=None, **extra)


def _types(middleware):
    return [type(m) for m in middleware]


def _researcher(env):
    return next(s for s in env["subagents"] if s["name"] == "general-purpose")


@pytest.mark.parametrize("profile", ["planned", "direct"])
async def test_deferred_sits_outside_resilience_and_errors_are_innermost(factory_env, profile):
    await agent_factory.create_linsight_agent(_session(), [], deferred=_pool(), profile=profile)
    main = _types(factory_env["middleware"])
    assert main.index(DeferredToolsMiddleware) < main.index(LinsightModelResilienceMiddleware)
    assert main[-1] is ToolErrorToMessageMiddleware

    sub = _types(_researcher(factory_env)["middleware"])
    assert sub.index(DeferredToolsMiddleware) < sub.index(LinsightModelResilienceMiddleware)
    # Right before invalid-call repair, which stays last for its after_model hook.
    assert sub[-2] is ToolErrorToMessageMiddleware
    main_mw = next(m for m in factory_env["middleware"] if isinstance(m, DeferredToolsMiddleware))
    sub_mw = next(m for m in _researcher(factory_env)["middleware"] if isinstance(m, DeferredToolsMiddleware))
    assert main_mw is not sub_mw  # each agent loads on its own (AC-43)


@pytest.mark.parametrize("profile", ["planned", "direct"])
async def test_search_tools_is_advertised_only_with_a_searchable_pool(factory_env, profile):
    await agent_factory.create_linsight_agent(_session(), [], deferred=_pool(), profile=profile)
    assert SEARCH_TOOLS_NAME in factory_env["system_prompt"]
    assert SEARCH_TOOLS_NAME in _researcher(factory_env)["system_prompt"]

    factory_env.clear()
    await agent_factory.create_linsight_agent(
        _session(), [], deferred=_pool(searchable=(), dependency=(CRM,)), profile=profile
    )
    assert SEARCH_TOOLS_NAME not in factory_env["system_prompt"]
    deferred = next(m for m in factory_env["middleware"] if isinstance(m, DeferredToolsMiddleware))
    assert deferred.tools == []  # mounted for the skill dependencies, no search_tools (AC-38)


async def test_without_a_pool_no_deferred_but_errors_still_convert(factory_env):
    await agent_factory.create_linsight_agent(_session(), [])
    assert DeferredToolsMiddleware not in _types(factory_env["middleware"])
    assert ToolErrorToMessageMiddleware in _types(factory_env["middleware"])
    assert ToolErrorToMessageMiddleware in _types(_researcher(factory_env)["middleware"])
    assert SEARCH_TOOLS_NAME not in factory_env["system_prompt"]


async def test_skill_selection_counts_pool_tools_and_aliases_as_available(factory_env, tmp_path):
    await agent_factory.create_linsight_agent(
        _session(skills=[]),
        [],
        deferred=_pool(dependency=(CRM,)),
        file_dir=str(tmp_path),
        skills_present=True,
    )
    selection = next(m for m in factory_env["middleware"] if isinstance(m, agent_factory.SkillSelectionMiddleware))
    assert {"weather", "crm_ab12", "crm"} <= selection._available
    skills = next(m for m in factory_env["middleware"] if isinstance(m, LinsightSkillsMiddleware))
    assert skills._tool_aliases == {"crm": "crm_ab12"}


def test_skill_rows_show_the_callable_name():
    middleware = LinsightSkillsMiddleware(
        backend=SimpleNamespace(), sources=[("/skills/", "Skills")], tool_aliases={"crm": "crm_ab12"}
    )
    text = middleware._format_skills_list(
        [{"name": "s", "description": "d", "allowed_tools": ["crm", "Bash(git:*)"], "path": "/skills/s/SKILL.md"}]
    )
    assert "需要的工具：crm_ab12, Bash(git:*)" in text


class _Fake(GenericFakeChatModel):
    seen: list = []

    def bind_tools(self, tools, **kwargs):
        _Fake.seen.append(sorted(t.name for t in tools))
        return self


@tool
def read_file(file_path: str) -> str:
    """Reads a file."""
    return "x"


@tool
def write_file(file_path: str, content: str) -> str:
    """Writes a file."""
    return "ok"


async def test_turn_budget_stages_remove_pool_tools_and_search_tools():
    """Pitfall 53: with Deferred outside resilience, stage 2 / 3 narrowing wins."""
    _Fake.seen = []
    resilience = LinsightModelResilienceMiddleware(turn_limit=4, soft_landing_turns=1, initial_delay=0, jitter=False)
    agent = create_agent(
        _Fake(
            messages=iter(
                [
                    AIMessage(
                        content="", tool_calls=[{"name": SEARCH_TOOLS_NAME, "args": {"query": "天气"}, "id": "a"}]
                    ),
                    AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"file_path": "x"}, "id": "b"}]),
                    AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"file_path": "y"}, "id": "c"}]),
                    AIMessage(content="final"),
                ]
            )
        ),
        tools=[read_file, write_file],
        middleware=[DeferredToolsMiddleware(_pool()), resilience],
    )
    await agent.ainvoke({"messages": [("user", "hi")]})
    # Turn 2 is a normal turn: the loaded tool is bound.
    assert "weather" in _Fake.seen[1] and SEARCH_TOOLS_NAME in _Fake.seen[1]
    # Turn 3 is stage 2 (deliverable writers only); turn 4 (stage 3) binds nothing at all.
    assert _Fake.seen[2] == ["write_file"]
    assert len(_Fake.seen) == 3


async def test_create_assistant_agent_is_unchanged():
    import inspect

    params = inspect.signature(agent_factory.create_assistant_agent).parameters
    assert "deferred" not in params
