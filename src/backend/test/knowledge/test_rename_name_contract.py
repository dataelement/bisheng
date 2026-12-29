"""GUI-compatible new-name boundaries; isolated surrogates never leave this process."""

import json

import pytest
from pydantic import ValidationError

from bisheng.knowledge.domain.schemas.knowledge_space_rename_schema import KnowledgeSpaceRenameInput


def command(name, **changes):
    return KnowledgeSpaceRenameInput.model_validate(
        {
            "knowledge_id": 7,
            "resource_id": 11,
            "resource_type": "folder",
            "name": name,
            "expected_name": "original",
            "expected_parent_id": None,
            **changes,
        }
    )


@pytest.mark.parametrize(
    "name",
    [
        "a" * 101,
        "中" * 51,
        "😀" * 26,
        "a" * 97 + ".pdf",
        "中" * 49 + ".pdf",
        "😀" * 25 + ".pdf",
        "中" * 50 + "a",
        "\ud800" * 51,
        "\udfff" * 51,
        "\ud83d\ude00" * 26,
    ],
    ids=[
        "ascii101",
        "cjk51",
        "emoji26",
        "ascii-suffix",
        "cjk-suffix",
        "emoji-suffix",
        "mixed",
        "high-surrogate51",
        "low-surrogate51",
        "surrogate-pair26",
    ],
)
def test_new_name_above_gui_weight_limit_is_rejected(name):
    with pytest.raises(ValidationError):
        command(name)


@pytest.mark.parametrize(
    "name",
    [
        "a" * 100,
        "中" * 50,
        "😀" * 25,
        "a" * 96 + ".pdf",
        "中" * 48 + ".pdf",
        "😀" * 24 + ".pdf",
        "中" * 49 + "ab",
    ],
    ids=["ascii100", "cjk50", "emoji25", "ascii-suffix", "cjk-suffix", "emoji-suffix", "mixed"],
)
def test_new_name_at_gui_weight_limit_is_preserved(name):
    assert command(name).name == name


JS_TRIM_CODEPOINTS = [
    0x0009,
    0x000A,
    0x000B,
    0x000C,
    0x000D,
    0x0020,
    0x00A0,
    0x1680,
    0x2000,
    0x2001,
    0x2002,
    0x2003,
    0x2004,
    0x2005,
    0x2006,
    0x2007,
    0x2008,
    0x2009,
    0x200A,
    0x2028,
    0x2029,
    0x202F,
    0x205F,
    0x3000,
    0xFEFF,
]


@pytest.mark.parametrize("codepoint", JS_TRIM_CODEPOINTS, ids=lambda value: f"U+{value:04X}")
def test_js_trim_characters_are_removed_before_length_check(codepoint):
    whitespace = chr(codepoint)
    assert command(whitespace * 300 + "a" * 100 + whitespace * 300).name == "a" * 100
    with pytest.raises(ValidationError):
        command(whitespace * 2)


@pytest.mark.parametrize("codepoint", [0x001C, 0x001D, 0x001E, 0x001F, 0x0085, 0x180E, 0x200B])
def test_non_js_trim_characters_remain_part_of_name(codepoint):
    character = chr(codepoint)
    assert command(character + "x" + character).name == character + "x" + character
    with pytest.raises(ValidationError):
        command(character + "a" * 100)


def test_only_edges_are_trimmed_and_complete_suffix_is_preserved():
    assert command(" \ufeff  new \t file.tar.gz\u3000").name == "new \t file.tar.gz"


@pytest.mark.parametrize("old_name", ["a" * 500, "a" * 501, "中" * 100, " \ufeff old.pdf \u0085"])
def test_expected_name_keeps_existing_unbounded_exact_snapshot(old_name):
    result = command("short.pdf", resource_type="file", expected_name=old_name)
    assert result.expected_name == old_name


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_both_resource_types_share_new_name_validation(kind):
    assert command("a" * 100, resource_type=kind).name == "a" * 100
    with pytest.raises(ValidationError):
        command("a" * 101, resource_type=kind)


@pytest.mark.parametrize("name", ["", " \t\r\n", None, 123])
def test_empty_and_non_string_names_are_still_rejected(name):
    with pytest.raises(ValidationError):
        command(name)


def test_length_change_does_not_introduce_character_whitelist():
    name = 'a/b\\c:*?"<>|\n\x00.txt'
    assert command(name).name == name


@pytest.mark.parametrize(
    "value,weight2",
    [("\ud800", 2), ("\udfff", 2), ("\ud83d\ude00", 4), ("😀", 4), ("\ud800" * 50, 100)],
    ids=["high-surrogate", "low-surrogate", "explicit-pair", "non-bmp", "surrogate-boundary"],
)
def test_utf16_weight_including_isolated_surrogates_is_computed_locally(value, weight2):
    from bisheng.knowledge.domain.schemas.knowledge_space_rename_schema import _gui_name_weight2

    assert _gui_name_weight2(value) == weight2


@pytest.mark.parametrize("value", ["\ud800", "\udfff", "\ud83d\ude00"], ids=["high", "low", "explicit-pair"])
def test_existing_pydantic_unicode_rejection_is_preserved(value):
    with pytest.raises(ValidationError) as caught:
        command(value)
    assert caught.value.errors()[0]["type"] == "string_unicode"


@pytest.mark.parametrize("container", [bytes, bytearray], ids=["bytes", "bytearray"])
@pytest.mark.parametrize("value", [b"short.pdf", b"   ", b"a" * 101], ids=["short", "blank", "ascii101"])
def test_in_process_binary_names_cannot_bypass_string_validation(container, value):
    with pytest.raises(ValidationError) as caught:
        command(container(value))
    assert caught.value.errors()[0]["type"] == "string_type"


@pytest.mark.parametrize(
    "name,expected",
    [
        ("short.pdf", "short.pdf"),
        ("\ufeff" + "a" * 100 + " ", "a" * 100),
        ("a" * 101, None),
        ("   ", None),
        ("😀" * 25, "😀" * 25),
    ],
    ids=["short", "trim-at-limit", "above-limit", "blank", "non-bmp"],
)
def test_json_string_validation_keeps_trim_and_weight_boundaries(name, expected):
    payload = command("valid").model_dump()
    payload["name"] = name
    encoded = json.dumps(payload)
    if expected is None:
        with pytest.raises(ValidationError):
            KnowledgeSpaceRenameInput.model_validate_json(encoded)
    else:
        assert KnowledgeSpaceRenameInput.model_validate_json(encoded).name == expected
