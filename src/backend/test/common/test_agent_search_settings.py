import pytest
from pydantic import ValidationError

from bisheng.core.config.settings import AgentKnowledgeSearchConf, KnowledgeConf


def test_defaults():
    conf = KnowledgeConf().agent_search
    assert (conf.default_top_k, conf.max_top_k, conf.rerank_candidate_size, conf.tag_list_limit) == (10, 50, 50, 100)


def test_default_above_max_rejected():
    with pytest.raises(ValidationError):
        AgentKnowledgeSearchConf(default_top_k=60, max_top_k=50)


def test_yaml_section_overrides_default():
    conf = KnowledgeConf.model_validate({"agent_search": {"default_top_k": 5}})
    assert conf.agent_search.default_top_k == 5
    assert conf.agent_search.max_top_k == 50
