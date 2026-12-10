"""Keep knowledge-search tool builds free of Redis / DB config reads (F002)."""

import pytest

from bisheng.core.config.settings import AgentKnowledgeSearchConf


@pytest.fixture(autouse=True)
def _agent_search_defaults(monkeypatch):
    from bisheng.workstation.domain.services import chat_service

    async def conf():
        return AgentKnowledgeSearchConf()

    async def no_tags(knowledge_bases_info, limit):
        return {}

    monkeypatch.setattr(chat_service, "_agent_search_conf", conf)
    monkeypatch.setattr(chat_service, "_knowledge_tags", no_tags)
