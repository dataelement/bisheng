"""Think markers are stripped without eating neighbouring tags or leaking reasoning."""

import pytest

from bisheng.common.utils.think_tags import (
    ThinkBlockStreamFilter,
    strip_reasoning_tags,
    strip_think_block,
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("<think>reasoning</think>Answer", "Answer"),
        ("<think type='cot'>reasoning</think>Answer", "Answer"),
        # Cut off while reasoning: nothing after the marker is an answer.
        ("<think>reasoning with no close", ""),
        ("Partial answer<think>reasoning with no close", "Partial answer"),
        # A different tag that merely starts with the same letters stays.
        ("Use the <thinking> element", "Use the <thinking> element"),
    ],
)
def test_strip_think_block(text, expected):
    assert strip_think_block(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("<think>reasoning</think>", "reasoning"),
        ("<think type='cot'>reasoning</think>", "reasoning"),
        ("reasoning<think", "reasoning"),
        ("Use the <thinking> element", "Use the <thinking> element"),
    ],
)
def test_strip_reasoning_tags(text, expected):
    assert strip_reasoning_tags(text) == expected


def test_stream_filter_handles_attributes_nesting_and_split_tags():
    stream = ThinkBlockStreamFilter()
    chunks = [
        "Hello <think type='cot'>secret ",
        "<think>nested</think> still secret</thi",
        "nk> world <thinking>kept</thinking>",
    ]
    assert "".join(stream.feed(chunk) for chunk in chunks) + stream.flush() == (
        "Hello  world <thinking>kept</thinking>"
    )
