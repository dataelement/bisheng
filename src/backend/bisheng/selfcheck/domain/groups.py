"""Detect whether an optional check group is in use (F001 design decision 13, AC-48).

TODO(T021): one read-only detector per group key. Each returns ``state`` "on", "off" or
"needs_judgement" and a one-sentence ``basis`` an administrator can read. Until then every
group reports "unknown", which the page treats as "not selected by default".
"""

UNKNOWN = {"state": "unknown", "basis": None}


def detect(group_key: str) -> dict:
    return dict(UNKNOWN)
