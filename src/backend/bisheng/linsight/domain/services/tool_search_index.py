"""In-process BM25 ranking of the searchable pool behind ``search_tools`` (F006 decision 21).

Pure functions only: no database, no network. A run builds one index over its
searchable pool (at most about 1000 rows) and ranks every ``search_tools`` query
against it.

Fields and weights: tool display name x3, group name x2, ``tool_key`` x2 (preset
tools only: MCP and API keys carry a random suffix or a hash), tool description
x1, group description x1. Chinese text is cut with jieba ``cut_for_search`` plus
CJK bigrams; ASCII is lowercased and split on ``[_\\W]+``.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

import jieba

jieba.setLogLevel(logging.WARNING)

MAX_RESULTS = 5

_K1 = 1.2
_B = 0.75
_CJK_RUN = re.compile(r"[一-鿿]+")
_ASCII_SPLIT = re.compile(r"[_\W]+")
_HAS_CJK = re.compile(r"[一-鿿]")


@dataclass(frozen=True)
class PoolEntry:
    """One tool of the searchable pool or the skill-dependency pool, as read from the DB rows."""

    tool_id: int
    tool_key: str
    name: str = ""
    desc: str = ""
    group_name: str = ""
    group_desc: str = ""
    mode: str = "optional"
    is_preset: int = 0


def tokens(text: str | None) -> list[str]:
    """Search terms of ``text``: jieba words, CJK bigrams and lowercased ASCII parts."""
    if not text:
        return []
    out: list[str] = []
    for word in jieba.cut_for_search(text):
        word = word.strip().lower()
        if not word:
            continue
        if _HAS_CJK.search(word):
            if len(word) >= 2:
                out.append(word)
        else:
            out.extend(part for part in _ASCII_SPLIT.split(word) if part)
    for run in _CJK_RUN.findall(text):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i : i + 2] for i in range(len(run) - 1))
    return out


def _fields(entry: PoolEntry) -> list[tuple[str | None, int]]:
    fields = [(entry.name, 3), (entry.group_name, 2), (entry.desc, 1), (entry.group_desc, 1)]
    if entry.is_preset == 1:
        fields.append((entry.tool_key, 2))
    return fields


class ToolSearchIndex:
    """BM25 over weighted fields. Build once per run, query many times."""

    def __init__(self, entries: Sequence[PoolEntry]):
        self._entries = list(entries)
        self._tf: list[Counter] = []
        for entry in self._entries:
            tf: Counter = Counter()
            for text, weight in _fields(entry):
                for term in tokens(text):
                    tf[term] += weight
            self._tf.append(tf)
        self._lengths = [sum(tf.values()) for tf in self._tf]
        self._avg_length = (sum(self._lengths) / len(self._lengths)) if self._lengths else 0.0
        df: Counter = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        total = len(self._entries)
        self._idf = {term: math.log(1 + (total - n + 0.5) / (n + 0.5)) for term, n in df.items()}

    def _score(self, index: int, terms: list[str]) -> float:
        tf, length = self._tf[index], self._lengths[index]
        norm = _K1 * (1 - _B + _B * (length / self._avg_length if self._avg_length else 0))
        score = 0.0
        for term in terms:
            freq = tf.get(term)
            if freq:
                score += self._idf[term] * freq * (_K1 + 1) / (freq + norm)
        return score

    @staticmethod
    def _exact(entry: PoolEntry, query: str) -> bool:
        if entry.name and entry.name.strip().lower() == query:
            return True
        return entry.is_preset == 1 and entry.tool_key.lower() == query

    def search(self, query: str, top_k: int = MAX_RESULTS) -> list[PoolEntry]:
        """At most ``top_k`` (clamped to 1..5) entries; a zero score is never returned.

        An exact match of the display name (or a preset ``tool_key``) ranks first;
        equal scores keep ``tool_id`` order.
        """
        try:
            limit = int(top_k)
        except (TypeError, ValueError):
            limit = MAX_RESULTS
        limit = min(max(limit, 1), MAX_RESULTS)
        normalized = (query or "").strip().lower()
        if not normalized or not self._entries:
            return []
        terms = list(dict.fromkeys(tokens(query)))
        scored = []
        for index, entry in enumerate(self._entries):
            score = math.inf if self._exact(entry, normalized) else self._score(index, terms)
            if score > 0:
                scored.append((-score, entry.tool_id, entry))
        scored.sort(key=lambda row: (row[0], row[1]))
        return [entry for _, _, entry in scored[:limit]]
