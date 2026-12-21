"""Admin-facing checklist copy (F001 T022, AC-33, AC-46).

The selection, progress and report pages show ``title``, ``fix_hint`` and the group ``name``/``intro``.
They must read as plain Chinese for an admin: no check-method words and no code identifiers in titles.
"""

import re

import pytest

from bisheng.selfcheck.domain import checklist

# AC-46: the pages never say how an item is checked.
FORBIDDEN = re.compile(r"探针|冒烟|层|probe|smoke", re.IGNORECASE)
# snake_case keys, URL paths, dotted config keys, function calls.
CODE_IDENTIFIER = re.compile(r"[A-Za-z0-9]_[A-Za-z0-9]|/[a-z]|[a-z]\.[a-z]|\w\(")
MAX_TITLE_CHARS = 24

ITEMS = list(checklist.items().values())


@pytest.mark.parametrize("item", ITEMS, ids=[i["id"] for i in ITEMS])
def test_every_item_has_a_short_plain_title(item):
    title = item.get("title", "")
    assert title.strip(), "add a title to the item"
    assert len(title) <= MAX_TITLE_CHARS, title
    assert not FORBIDDEN.search(title), title
    assert not CODE_IDENTIFIER.search(title), title
    assert title != item["feature"], "the title is for admins; keep the technical text in feature"


def test_titles_are_unique():
    titles = [item["title"] for item in ITEMS]
    assert sorted({t for t in titles if titles.count(t) > 1}) == []


def test_admin_facing_text_has_no_check_method_words():
    texts = [item["fix_hint"] for item in ITEMS]
    texts += [group[key] for group in checklist.groups() for key in ("name", "intro")]
    assert [text for text in texts if FORBIDDEN.search(text)] == []
