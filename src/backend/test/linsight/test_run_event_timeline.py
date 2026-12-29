"""A ``resync`` gives back every tool step of a long run, in order."""

from __future__ import annotations

import fakeredis.aioredis
import pytest

from bisheng.linsight.domain.schemas import run_events
from bisheng.linsight.domain.services import run_event_stream as res
from bisheng.linsight.domain.services.run_event_stream import RunEventStream
from bisheng.linsight.domain.services.run_event_timeline import build_timeline, timeline_key

CID = "conv-timeline"
RUN = "run-timeline"


def _ev(event_type: str, **data) -> dict:
    return run_events.make_event(event_type, data, run_id=RUN)


async def _resync_of(events: list[dict], maxlen: int = 2, redis=None) -> dict:
    stream = RunEventStream(redis or fakeredis.aioredis.FakeRedis(), maxlen=maxlen)
    first = await stream.append(CID, _ev("run_started"))
    for event in events:
        await stream.append(CID, event)
    data = (await anext(stream.read(CID, first)))["data"]
    run_events.ResyncData.model_validate(data)
    return data


async def test_tool_steps_survive_the_trimmed_stream():
    events = []
    for i in range(40):
        events += [
            _ev("thinking", text=f"think {i}. ", call_id=f"t{i}"),
            _ev("tool_call", call_id=f"c{i}", name="search", status="start", params={"q": i}),
            _ev("tool_call", call_id=f"c{i}", name="search", status="end", output=f"out {i}"),
        ]
    data = await _resync_of(events, maxlen=5)

    assert data["timeline"] == [{"type": e["type"], "data": e["data"]} for e in events]


async def test_text_around_a_tool_is_cut_at_the_tool():
    """Offsets are bytes: Chinese and emoji must come back whole."""
    data = await _resync_of(
        [
            _ev("text", text="先查资料"),
            _ev("text", text="🙂。"),
            _ev("tool_call", call_id="c", name="search", status="start"),
            _ev("text", text="结论可行"),
        ]
    )

    assert [(e["type"], e["data"].get("text")) for e in data["timeline"]] == [
        ("text", "先查资料🙂。"),
        ("tool_call", None),
        ("text", "结论可行"),
    ]
    assert data["text"] == "先查资料🙂。结论可行"


async def test_interleaved_thinking_segments_keep_their_ids():
    data = await _resync_of(
        [
            _ev("thinking", text="a1", call_id="a", namespace="sub1"),
            _ev("thinking", text="b1", call_id="b", namespace="sub2"),
            _ev("thinking", text="a2", call_id="a", namespace="sub1"),
        ]
    )

    assert [(e["data"]["namespace"], e["data"]["text"]) for e in data["timeline"]] == [
        ("sub1", "a1"),
        ("sub2", "b1"),
        ("sub1", "a2"),
    ]


async def test_a_new_run_drops_the_marks_of_the_previous_one():
    redis = fakeredis.aioredis.FakeRedis()
    await _resync_of([_ev("tool_call", call_id="old", name="x", status="start")] * 3, redis=redis)
    data = await _resync_of([_ev("tool_call", call_id="new", name="x", status="start")] * 3, redis=redis)

    assert {e["data"]["call_id"] for e in data["timeline"]} == {"new"}


@pytest.mark.parametrize("ended", [False, True])
async def test_timeline_expires_with_the_snapshot(ended):
    redis = fakeredis.aioredis.FakeRedis()
    stream = RunEventStream(redis)
    await stream.append(CID, _ev("tool_call", call_id="c", name="x", status="start"))
    if ended:
        await stream.append(CID, _ev("run_finished"))

    ttl = await redis.ttl(timeline_key(CID))
    assert ttl > 0
    assert ttl == await redis.ttl(res.snapshot_key(CID))


async def test_snapshot_written_without_marks_has_no_timeline():
    redis = fakeredis.aioredis.FakeRedis()
    stream = RunEventStream(redis, maxlen=2)
    first = await stream.append(CID, _ev("run_started"))
    for piece in ("a", "b", "c"):
        await stream.append(CID, _ev("text", text=piece))
    await redis.delete(timeline_key(CID))

    data = (await anext(stream.read(CID, first)))["data"]

    assert "timeline" not in data
    assert data["text"] == "abc"


def test_text_before_the_first_mark_is_not_lost():
    """A node that records marks may take over a run another node started."""
    marks = [b'3 2 tool_call {"call_id": "c"}', b"broken"]

    assert [(e["type"], e["data"].get("text")) for e in build_timeline("abcde", "xy", marks)] == [
        ("thinking", "xy"),
        ("text", "abc"),
        ("tool_call", None),
        ("text", "de"),
    ]
