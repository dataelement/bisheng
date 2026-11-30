from __future__ import annotations

import hashlib
import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from bisheng.sensitive_word.domain.models.sensitive_word_policy import (
    SensitiveWordPolicy,
    SensitiveWordPolicyDao,
)
from bisheng.sensitive_word.domain.schemas import (
    SensitiveWordBusinessType,
    SensitiveWordCheckResult,
    SensitiveWordHit,
    SensitiveWordPolicyPayload,
    SensitiveWordPolicyResp,
    SensitiveWordScopeType,
)
from bisheng.sensitive_word.domain.services.ac_automaton import ACAutomaton

if TYPE_CHECKING:
    from jieba.posseg import POSTokenizer

    from bisheng.common.dependencies.user_deps import UserPayload

DEFAULT_AUTO_REPLY = "上传内容命中敏感词，已被系统拒绝。"
BUILTIN_WORDS_TYPE = "builtin"
CUSTOM_WORDS_TYPE = "custom"
WORD_SEPARATOR_RE = re.compile(r"[\r\n,，;；|]+")


_pos_lock = Lock()
_place_tokenizer: POSTokenizer | None = None


def _pos_tokenizer() -> POSTokenizer:
    global _place_tokenizer
    if _place_tokenizer is None:
        with _pos_lock:
            if _place_tokenizer is None:
                import jieba
                from jieba.posseg import POSTokenizer

                _place_tokenizer = POSTokenizer(jieba.Tokenizer())
    return _place_tokenizer


class SensitiveWordPolicyService:
    _automaton_cache: dict[tuple, tuple[ACAutomaton, dict[str, str]]] = {}

    @staticmethod
    def _current_tenant_id(login_user: UserPayload) -> int:
        from bisheng.core.context.tenant import get_current_tenant_id

        return get_current_tenant_id() or login_user.tenant_id

    @classmethod
    def normalize_words(cls, text: str) -> list[str]:
        words: list[str] = []
        seen = set()
        for item in WORD_SEPARATOR_RE.split(text or ""):
            word = item.strip()
            if not word or word in seen:
                continue
            seen.add(word)
            words.append(word)
        return words

    @classmethod
    def normalize_words_types(cls, words_types: Iterable[str]) -> list[str]:
        allowed = {BUILTIN_WORDS_TYPE, CUSTOM_WORDS_TYPE}
        result: list[str] = []
        for item in words_types or []:
            if item in allowed and item not in result:
                result.append(item)
        return result

    @classmethod
    @lru_cache(maxsize=1)
    def load_builtin_words(cls) -> tuple[str, ...]:
        words_file = Path(__file__).resolve().parents[1] / "data" / "words.txt"
        if not words_file.exists():
            return ()
        return tuple(cls.normalize_words(words_file.read_text(encoding="utf-8")))

    @classmethod
    def clear_cache(cls) -> None:
        cls._automaton_cache.clear()
        cls.load_builtin_words.cache_clear()

    @classmethod
    def default_response(cls, tenant_id: int, business_type: str) -> SensitiveWordPolicyResp:
        return SensitiveWordPolicyResp(
            tenant_id=tenant_id,
            business_type=SensitiveWordBusinessType(business_type),
            scope_type=SensitiveWordScopeType.TENANT,
            scope_id=str(tenant_id),
            enabled=False,
            words_types=[],
            custom_words="",
            auto_reply=DEFAULT_AUTO_REPLY,
            extra_config={},
        )

    @classmethod
    def to_response(
        cls, policy: SensitiveWordPolicy | None, tenant_id: int, business_type: str
    ) -> SensitiveWordPolicyResp:
        if policy is None:
            return cls.default_response(tenant_id, business_type)
        return SensitiveWordPolicyResp(
            tenant_id=policy.tenant_id,
            business_type=SensitiveWordBusinessType(policy.business_type),
            scope_type=SensitiveWordScopeType(policy.scope_type),
            scope_id=policy.scope_id,
            enabled=bool(policy.enabled),
            words_types=cls.normalize_words_types(policy.words_types),
            custom_words=policy.custom_words or "",
            auto_reply=policy.auto_reply or DEFAULT_AUTO_REPLY,
            extra_config=policy.extra_config or {},
        )

    @classmethod
    async def aget_policy(
        cls, login_user: UserPayload, business_type: SensitiveWordBusinessType
    ) -> SensitiveWordPolicyResp:
        tenant_id = cls._current_tenant_id(login_user)
        policy = await SensitiveWordPolicyDao.aget_policy(
            tenant_id=tenant_id,
            business_type=business_type.value,
            scope_type=SensitiveWordScopeType.TENANT.value,
            scope_id=str(tenant_id),
        )
        return cls.to_response(policy, tenant_id, business_type.value)

    @classmethod
    async def aupsert_policy(
        cls,
        login_user: UserPayload,
        business_type: SensitiveWordBusinessType,
        payload: SensitiveWordPolicyPayload,
    ) -> SensitiveWordPolicyResp:
        tenant_id = cls._current_tenant_id(login_user)
        extra_config = dict(payload.extra_config or {})
        if business_type == SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE:
            extra_config.pop("word_match_modes", None)
        policy = await SensitiveWordPolicyDao.aupsert_policy(
            tenant_id=tenant_id,
            business_type=business_type.value,
            enabled=payload.enabled,
            words_types=cls.normalize_words_types(payload.words_types),
            custom_words=payload.custom_words or "",
            auto_reply=(payload.auto_reply or DEFAULT_AUTO_REPLY)[:500],
            extra_config=extra_config,
            operator_id=login_user.user_id,
            scope_type=SensitiveWordScopeType.TENANT.value,
            scope_id=str(tenant_id),
        )
        cls.clear_cache()
        return cls.to_response(policy, tenant_id, business_type.value)

    @classmethod
    def _active_word_lists(cls, policy: SensitiveWordPolicy | None) -> tuple[list[str], list[str]]:
        if policy is None or not policy.enabled:
            return [], []
        words_types = cls.normalize_words_types(policy.words_types)
        builtin = list(cls.load_builtin_words()) if BUILTIN_WORDS_TYPE in words_types else []
        custom = cls.normalize_words(policy.custom_words or "") if CUSTOM_WORDS_TYPE in words_types else []
        return builtin, custom

    @staticmethod
    def _dedupe(words: Iterable[str]) -> list[str]:
        deduped: list[str] = []
        seen = set()
        for word in words:
            if word in seen:
                continue
            seen.add(word)
            deduped.append(word)
        return deduped

    @classmethod
    def _resolve_words(cls, policy: SensitiveWordPolicy | None) -> list[str]:
        builtin, custom = cls._active_word_lists(policy)
        return cls._dedupe([*builtin, *custom])

    @staticmethod
    def _custom_whole_token_keys(builtin: list[str], custom: list[str], case_sensitive: bool) -> set[str]:
        """Custom terms that must align to one token. A term shared with the builtin list stays strict."""

        def key(word: str) -> str:
            return word if case_sensitive else word.lower()

        builtin_keys = {key(word) for word in builtin}
        builtin_keys.discard("")
        return {normalized for word in custom if (normalized := key(word)) and normalized not in builtin_keys}

    @classmethod
    def is_effective(
        cls,
        tenant_id: int,
        business_type: SensitiveWordBusinessType,
        scope_type: SensitiveWordScopeType = SensitiveWordScopeType.TENANT,
        scope_id: str | None = None,
    ) -> bool:
        policy = SensitiveWordPolicyDao.get_policy(
            tenant_id=tenant_id,
            business_type=business_type.value,
            scope_type=scope_type.value,
            scope_id=scope_id or str(tenant_id),
        )
        return bool(cls._resolve_words(policy))

    @classmethod
    def _build_cache_key(
        cls,
        tenant_id: int,
        business_type: str,
        scope_type: str,
        scope_id: str,
        policy: SensitiveWordPolicy,
        words: list[str],
        case_sensitive: bool,
    ) -> tuple:
        words_digest = hashlib.sha256("\n".join(words).encode("utf-8")).hexdigest()
        return (
            tenant_id,
            business_type,
            scope_type,
            scope_id,
            bool(policy.enabled),
            tuple(cls.normalize_words_types(policy.words_types)),
            case_sensitive,
            words_digest,
        )

    @classmethod
    def _get_automaton(
        cls,
        tenant_id: int,
        business_type: str,
        scope_type: str,
        scope_id: str,
        policy: SensitiveWordPolicy,
        words: list[str],
        case_sensitive: bool,
    ) -> tuple[ACAutomaton, dict[str, str]]:
        normalized_map: dict[str, str] = {}
        normalized_words: list[str] = []
        for word in words:
            normalized = word if case_sensitive else word.lower()
            if not normalized or normalized in normalized_map:
                continue
            normalized_map[normalized] = word
            normalized_words.append(normalized)

        key = cls._build_cache_key(
            tenant_id,
            business_type,
            scope_type,
            scope_id,
            policy,
            normalized_words,
            case_sensitive,
        )
        cached = cls._automaton_cache.get(key)
        if cached:
            return cached
        automaton = ACAutomaton(normalized_words)
        cls._automaton_cache[key] = (automaton, normalized_map)
        return automaton, normalized_map

    @staticmethod
    def _token_spans(text: str, offset: int) -> set[tuple[int, int]] | None:
        """Map one line to jieba token spans. None means the tokens cannot be aligned to the line."""
        spans: set[tuple[int, int]] = set()
        base = offset
        for word, _flag in _pos_tokenizer().cut(text, HMM=False):
            if not word or not text.startswith(word, offset - base):
                return None
            end = offset + len(word)
            spans.add((offset, end))
            offset = end
        return spans

    @classmethod
    def _whole_token_counts(
        cls, automaton: ACAutomaton, text: str, scan_text: str, whole_tokens: set[str]
    ) -> Counter[str]:
        """Count substring hits. A custom term counts only when its span is exactly one token on that line."""
        counts: Counter[str] = Counter()
        # Store only the extra code points emitted by lower(), not one offset per character.
        partial_offsets: list[int] = []
        if len(text) != len(scan_text):
            for raw_start, char in enumerate(text):
                size = len(char.lower())
                if size > 1:
                    start = raw_start + len(partial_offsets)
                    partial_offsets.extend(range(start + 1, start + size))

        def raw_offset(index: int) -> int:
            shift = bisect_left(partial_offsets, index)
            if shift < len(partial_offsets) and partial_offsets[shift] == index:
                return -1  # The match starts/ends inside a single source character.
            return index - shift

        line_start = line_end = -1
        spans: set[tuple[int, int]] | None = None
        for word, start, end in automaton.iter_matches(scan_text):
            if partial_offsets:
                start = raw_offset(start)
                end = raw_offset(end)
            if word in whole_tokens and start >= 0 and end >= 0:
                if not line_start <= start < end <= line_end:
                    line_start = text.rfind("\n", 0, start) + 1
                    line_end = text.find("\n", start)
                    if line_end == -1:
                        line_end = len(text)
                    spans = cls._token_spans(text[line_start:line_end], line_start)
                # Unaligned tokenizer output stays a hit. A span that is not one whole token does not.
                if spans is not None and (start, end) not in spans:
                    continue
            counts[word] += 1
        return counts

    @classmethod
    def check_text(
        cls,
        tenant_id: int,
        business_type: SensitiveWordBusinessType,
        text: str,
        scope_type: SensitiveWordScopeType = SensitiveWordScopeType.TENANT,
        scope_id: str | None = None,
        *,
        space_word_boundaries: bool = False,
    ) -> SensitiveWordCheckResult:
        return cls.check_texts(
            tenant_id=tenant_id,
            business_type=business_type,
            texts=[text],
            scope_type=scope_type,
            scope_id=scope_id,
            space_word_boundaries=space_word_boundaries,
        )[0]

    @classmethod
    def check_texts(
        cls,
        tenant_id: int,
        business_type: SensitiveWordBusinessType,
        texts: list[str],
        scope_type: SensitiveWordScopeType = SensitiveWordScopeType.TENANT,
        scope_id: str | None = None,
        *,
        space_word_boundaries: bool = False,
    ) -> list[SensitiveWordCheckResult]:
        final_scope_id = scope_id or str(tenant_id)
        policy = SensitiveWordPolicyDao.get_policy(
            tenant_id=tenant_id,
            business_type=business_type.value,
            scope_type=scope_type.value,
            scope_id=final_scope_id,
        )
        builtin_words, custom_words = cls._active_word_lists(policy)
        words = cls._dedupe([*builtin_words, *custom_words])
        if policy is None or not words:
            return [SensitiveWordCheckResult(enabled=False, hits=[], auto_reply=DEFAULT_AUTO_REPLY) for _ in texts]

        extra_config = policy.extra_config or {}
        case_sensitive = bool(extra_config.get("case_sensitive", False))
        max_hits = extra_config.get("max_hits")
        automaton, normalized_map = cls._get_automaton(
            tenant_id,
            business_type.value,
            scope_type.value,
            final_scope_id,
            policy,
            words,
            case_sensitive,
        )

        whole_tokens: set[str] = set()
        if space_word_boundaries and business_type == SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE:
            whole_tokens = cls._custom_whole_token_keys(builtin_words, custom_words, case_sensitive)
        results: list[SensitiveWordCheckResult] = []
        for text in texts:
            original = "" if text is None else str(text)
            scan_text = original if case_sensitive else original.lower()
            counter = (
                cls._whole_token_counts(automaton, original, scan_text, whole_tokens)
                if whole_tokens
                else automaton.find_all(scan_text)
            )
            hits: list[SensitiveWordHit] = [
                SensitiveWordHit(word=normalized_map.get(word, word), count=count) for word, count in counter.items()
            ]
            if isinstance(max_hits, int) and max_hits > 0:
                hits = hits[:max_hits]
            results.append(
                SensitiveWordCheckResult(
                    enabled=True,
                    hits=hits,
                    auto_reply=policy.auto_reply or DEFAULT_AUTO_REPLY,
                )
            )
        return results
