from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.server import SystemConfigInvalidError
from bisheng.sensitive_word.domain.models.sensitive_word_policy import SensitiveWordPolicyDao
from bisheng.sensitive_word.domain.schemas import SensitiveWordBusinessType, SensitiveWordPolicyPayload
from bisheng.sensitive_word.domain.services.ac_automaton import ACAutomaton
from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService

SPACE = SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE


@pytest.fixture
def scan(monkeypatch):
    def run(texts, words, modes, *, space=True, **extra):
        policy = SimpleNamespace(
            enabled=True,
            words_types=["custom"],
            custom_words="\n".join(words),
            extra_config={"word_match_modes": modes, **extra},
            auto_reply="blocked",
        )
        monkeypatch.setattr(SensitiveWordPolicyDao, "get_policy", lambda **_: policy)
        results = SensitiveWordPolicyService.check_texts(1, SPACE, texts, space_word_boundaries=space)
        return [{hit.word: hit.count for hit in r.hits} for r in results]

    return run


def test_position_iterator_preserves_overlap_and_suffixes():
    matcher = ACAutomaton(["哈", "哈哈"])
    assert list(matcher.iter_matches("哈哈哈")) == [
        ("哈", 0, 1),
        ("哈哈", 0, 2),
        ("哈", 1, 2),
        ("哈哈", 1, 3),
        ("哈", 2, 3),
    ]
    assert matcher.find_all("哈哈哈") == {"哈哈": 2, "哈": 3}


def test_chinese_boundaries_are_per_occurrence(scan):
    assert scan(
        ["南京市长江大桥", "市长视察南京市长江大桥", "南京市长在会上发言", "İ\n南京市长江大桥", "市\n长"],
        ["市长"],
        {"市长": "zh_boundary"},
    ) == [
        {},
        {"市长": 1},
        {"市长": 1},
        {},
        {},
    ]


def test_segment_once_per_line_with_candidates(scan, monkeypatch):
    original = SensitiveWordPolicyService._place_boundaries
    calls = []

    def track(text, offset):
        calls.append(text)
        return original(text, offset)

    monkeypatch.setattr(SensitiveWordPolicyService, "_place_boundaries", staticmethod(track))
    scan(["不含目标词\n市长视察南京市长江大桥\n南京市长江大桥"], ["市长"], {"市长": "zh_boundary"})
    assert calls == ["市长视察南京市长江大桥", "南京市长江大桥"]


def test_concurrent_first_use_only_constructs_one_tokenizer(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from time import sleep
    from unittest.mock import Mock

    import jieba.posseg

    from bisheng.sensitive_word.domain.services import sensitive_word_policy_service as service

    def slow_constructor(_):
        sleep(0.02)  # Let all threads enter the cold path during initialization.
        return object()

    constructor = Mock(side_effect=slow_constructor)
    monkeypatch.setattr(jieba.posseg, "POSTokenizer", constructor)
    monkeypatch.setattr(service, "_place_tokenizer", None)
    barrier = Barrier(4, timeout=5)

    def first_use(_):
        barrier.wait()
        return service._pos_tokenizer()

    with ThreadPoolExecutor(max_workers=4) as pool:
        tokens = list(pool.map(first_use, range(4)))
    assert all(token is tokens[0] for token in tokens)
    constructor.assert_called_once()


def test_limit_applies_after_filtering(scan):
    assert scan(["南京市长江大桥养护"], ["市长", "养护"], {"市长": "zh_boundary"}, max_hits=1) == [{"养护": 1}]


def test_english_token_edges_and_unicode_offsets(scan):
    assert scan(
        ["CAT 项目", "CAT-01", "CAT_01", "catalog", "xCAT", "CAT2", "说明cat。", "İxCAT", "İ CAT", "1 CAT cat"],
        ["CAT"],
        {"CAT": "en_token"},
    ) == [
        {"CAT": 1},
        {"CAT": 1},
        {},
        {},
        {},
        {},
        {"CAT": 1},
        {},
        {"CAT": 1},
        {"CAT": 2},
    ]
    assert scan(["xİ"], ["i"], {"i": "en_token"}) == [{"i": 1}]
    assert scan(["cat CAT"], ["CAT"], {"CAT": "en_token"}, case_sensitive=True) == [{"CAT": 1}]


@pytest.mark.parametrize("modes", [None, [], {"CAT": "invalid"}, {"CAT": "en_token", "cat": "zh_boundary"}])
def test_malformed_historical_modes_are_strict(scan, modes, monkeypatch):
    monkeypatch.setattr(SensitiveWordPolicyService, "_boundary_counts", lambda *a: pytest.fail("Expected fast path"))
    assert scan(["catalog"], ["CAT"], modes) == [{"CAT": 1}]


def test_inactive_term_or_nonspace_does_not_change_behavior(scan):
    assert scan(["catalog 市长"], ["CAT"], {"市长": "zh_boundary"}) == [{"CAT": 1}]
    assert scan(["catalog"], ["CAT"], {"CAT": "en_token"}, space=False) == [{"CAT": 1}]


@pytest.mark.parametrize("modes", [[], {"CAT": "unknown"}, {"CAT": "en_token", "cat": "zh_boundary"}])
async def test_invalid_config_refused_before_policy_write(monkeypatch, modes):
    monkeypatch.setattr(SensitiveWordPolicyService, "_current_tenant_id", staticmethod(lambda _: 1))
    write = AsyncMock()
    monkeypatch.setattr(SensitiveWordPolicyDao, "aupsert_policy", write)
    with pytest.raises(SystemConfigInvalidError):
        await SensitiveWordPolicyService.aupsert_policy(
            SimpleNamespace(user_id=1),
            SPACE,
            SensitiveWordPolicyPayload(extra_config={"word_match_modes": modes}),
        )
    write.assert_not_called()
