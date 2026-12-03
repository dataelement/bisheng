from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.sensitive_word.domain.models.sensitive_word_policy import SensitiveWordPolicyDao
from bisheng.sensitive_word.domain.schemas import (
    SensitiveWordBusinessType,
    SensitiveWordPolicyPayload,
)
from bisheng.sensitive_word.domain.services.ac_automaton import ACAutomaton
from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService

SPACE = SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE
CHANNEL = SensitiveWordBusinessType.CHANNEL_ARTICLE


@pytest.fixture
def scan(monkeypatch):
    def run(texts, *, custom=(), builtin=(), space=True, business=SPACE, **extra):
        words_types = []
        if builtin:
            words_types.append("builtin")
        if custom:
            words_types.append("custom")
        policy = SimpleNamespace(
            enabled=True,
            words_types=words_types,
            custom_words="\n".join(custom),
            extra_config=extra,
            auto_reply="blocked",
        )
        monkeypatch.setattr(SensitiveWordPolicyDao, "get_policy", lambda **_: policy)
        monkeypatch.setattr(
            SensitiveWordPolicyService,
            "load_builtin_words",
            classmethod(lambda cls: tuple(builtin)),
        )
        results = SensitiveWordPolicyService.check_texts(1, business, texts, space_word_boundaries=space)
        return [{hit.word: hit.count for hit in result.hits} for result in results]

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


def test_custom_word_counts_only_as_one_token(scan):
    assert scan(
        ["南京市长江大桥", "市长视察南京市长江大桥", "南京市长在会上发言", "İ\n南京市长江大桥", "市\n长"],
        custom=["市长"],
    ) == [{}, {"市长": 1}, {}, {}, {}]


def test_shipped_builtin_word_stays_substring_inside_longer_token(monkeypatch):
    assert "gfw" in SensitiveWordPolicyService.load_builtin_words()
    policy = SimpleNamespace(
        enabled=True,
        words_types=["builtin", "custom"],
        custom_words="GFW",
        extra_config={"word_match_modes": {"gfw": "zh_boundary"}},
        auto_reply="blocked",
    )
    monkeypatch.setattr(SensitiveWordPolicyDao, "get_policy", lambda **_: policy)
    overlapped = SensitiveWordPolicyService.check_texts(1, SPACE, ["xgfw"], space_word_boundaries=True)
    assert {hit.word: hit.count for hit in overlapped[0].hits}["gfw"] == 1

    custom_only = SimpleNamespace(
        enabled=True,
        words_types=["custom"],
        custom_words="GFW",
        extra_config={},
        auto_reply="blocked",
    )
    monkeypatch.setattr(SensitiveWordPolicyDao, "get_policy", lambda **_: custom_only)
    released = SensitiveWordPolicyService.check_texts(1, SPACE, ["xgfw"], space_word_boundaries=True)
    assert released[0].hits == []


def test_builtin_word_stays_substring_match(scan):
    assert scan(
        ["南京市长江大桥", "南京市长在会上发言", "xgfw"],
        builtin=["市长", "gfw"],
    ) == [{"市长": 1}, {"市长": 1}, {"gfw": 1}]


def test_custom_word_overlapping_builtin_stays_strict(scan):
    assert scan(["南京市长江大桥", "xgfw"], custom=["市长", "GFW"], builtin=["市长", "gfw"]) == [
        {"市长": 1},
        {"gfw": 1},
    ]
    assert scan(["xgfw", "gfw"], custom=["GFW"]) == [{}, {"GFW": 1}]


def test_segment_once_per_line_with_custom_candidates(scan, monkeypatch):
    original = SensitiveWordPolicyService._token_spans
    calls = []

    def track(text, offset):
        calls.append(text)
        return original(text, offset)

    monkeypatch.setattr(SensitiveWordPolicyService, "_token_spans", staticmethod(track))
    scan(
        ["不含目标词\n市长视察南京市长江大桥\n南京市长江大桥\n桥梁养护说明"],
        custom=["市长"],
        builtin=["养护"],
    )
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
    assert scan(["南京市长江大桥养护"], custom=["市长", "养护"], max_hits=1) == [{"养护": 1}]


def test_custom_english_uses_the_same_whole_token_rule(scan):
    assert scan(
        ["CAT 项目", "CAT-01", "CAT_01", "catalog", "xCAT", "CAT2", "说明cat。"],
        custom=["CAT"],
    ) == [{"CAT": 1}, {"CAT": 1}, {"CAT": 1}, {}, {}, {}, {"CAT": 1}]
    assert scan(["xİ"], custom=["i"]) == [{"i": 1}]
    assert scan(["cat CAT"], custom=["CAT"], case_sensitive=True) == [{"CAT": 1}]


def test_stored_match_modes_are_ignored(scan, monkeypatch):
    monkeypatch.setattr(SensitiveWordPolicyService, "_whole_token_counts", lambda *args: pytest.fail("fast path"))
    assert scan(["南京市长江大桥"], builtin=["市长"], word_match_modes={"市长": "zh_boundary"}) == [{"市长": 1}]
    monkeypatch.undo()
    assert scan(
        ["南京市长在会上发言"],
        custom=["市长"],
        word_match_modes={"市长": "zh_boundary"},
    ) == [{}]


def test_non_space_checks_stay_strict(scan, monkeypatch):
    monkeypatch.setattr(SensitiveWordPolicyService, "_whole_token_counts", lambda *args: pytest.fail("fast path"))
    assert scan(["南京市长江大桥"], custom=["市长"], space=False) == [{"市长": 1}]
    assert scan(["catalog"], custom=["CAT"], space=False) == [{"CAT": 1}]
    assert scan(["南京市长江大桥"], custom=["市长"], business=CHANNEL) == [{"市长": 1}]


async def test_save_drops_match_modes_and_keeps_other_config(monkeypatch):
    monkeypatch.setattr(SensitiveWordPolicyService, "_current_tenant_id", staticmethod(lambda _: 1))
    captured = {}

    async def write(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            tenant_id=1,
            business_type=SPACE.value,
            scope_type="tenant",
            scope_id="1",
            enabled=True,
            words_types=["custom"],
            custom_words="市长",
            auto_reply="blocked",
            extra_config=kwargs["extra_config"],
        )

    monkeypatch.setattr(SensitiveWordPolicyDao, "aupsert_policy", write)
    original = {
        "case_sensitive": True,
        "max_hits": 1,
        "reserved": "keep",
        "word_match_modes": {"CAT": "en_token"},
    }
    response = await SensitiveWordPolicyService.aupsert_policy(
        SimpleNamespace(user_id=1),
        SPACE,
        SensitiveWordPolicyPayload(
            enabled=True, words_types=["custom"], custom_words="市长", extra_config=dict(original)
        ),
    )
    assert captured["extra_config"] == {"case_sensitive": True, "max_hits": 1, "reserved": "keep"}
    assert original["word_match_modes"] == {"CAT": "en_token"}
    assert response.extra_config == captured["extra_config"]


async def test_channel_save_keeps_its_extra_config(monkeypatch):
    monkeypatch.setattr(SensitiveWordPolicyService, "_current_tenant_id", staticmethod(lambda _: 1))
    write = AsyncMock(
        return_value=SimpleNamespace(
            tenant_id=1,
            business_type=CHANNEL.value,
            scope_type="tenant",
            scope_id="1",
            enabled=False,
            words_types=[],
            custom_words="",
            auto_reply="",
            extra_config={"word_match_modes": {"CAT": "en_token"}},
        )
    )
    monkeypatch.setattr(SensitiveWordPolicyDao, "aupsert_policy", write)
    await SensitiveWordPolicyService.aupsert_policy(
        SimpleNamespace(user_id=1),
        CHANNEL,
        SensitiveWordPolicyPayload(extra_config={"word_match_modes": {"CAT": "en_token"}}),
    )
    assert write.await_args.kwargs["extra_config"] == {"word_match_modes": {"CAT": "en_token"}}
