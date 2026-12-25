"""Unit tests for FileEncodingTransformer pure logic."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import bisheng.knowledge.rag.pipeline.transformer.file_encoding as _enc_mod
from bisheng.knowledge.rag.pipeline.transformer.file_encoding import (
    FALLBACK,
    VALID_PATTERN,
    FileEncodingTransformer,
)


def test_valid_pattern_accepts_known_combinations():
    assert VALID_PATTERN.match("POL-SC")
    assert VALID_PATTERN.match("STD-XX")
    assert VALID_PATTERN.match("REP-AQ")
    assert VALID_PATTERN.match("NEW-NY")


def test_valid_pattern_rejects_invalid():
    assert not VALID_PATTERN.match("STD-OT")
    assert not VALID_PATTERN.match("OT-SC")
    assert not VALID_PATTERN.match("std-sc")
    assert not VALID_PATTERN.match("STD - SC")
    assert not VALID_PATTERN.match("STD-SC-extra")
    assert not VALID_PATTERN.match("```STD-SC```")
    assert not VALID_PATTERN.match("")


def test_fallback_value():
    assert FALLBACK == "STD-SC"


def test_compose_encoding_pads_seq():
    kf = SimpleNamespace(
        id=1,
        file_encoding=None,
        file_name="x.pdf",
        abstract="some abstract",
        knowledge_id=10,
        create_time=datetime(2026, 4, 15, 10, 0, 0),
    )
    t = FileEncodingTransformer(invoke_user_id=42, knowledge_file=kf)
    assert t._compose_encoding("GF", "STD-SC", datetime(2026, 4, 1), 7) == "GF-STD-SC-20260400000007"
    assert t._compose_encoding("GF", "NEW-XX", datetime(2026, 12, 31), 99999999) == "GF-NEW-XX-20261299999999"
    assert t._compose_encoding("GF", "STD-SC", datetime(2026, 1, 5), 1) == "GF-STD-SC-20260100000001"


def test_seq_capped_at_99999999():
    kf = SimpleNamespace(
        id=1,
        file_encoding=None,
        file_name="x.pdf",
        abstract="x",
        knowledge_id=10,
        create_time=datetime(2026, 4, 15),
    )
    t = FileEncodingTransformer(invoke_user_id=42, knowledge_file=kf)
    assert t._cap_seq(0) == 1
    assert t._cap_seq(1) == 1
    assert t._cap_seq(99999999) == 99999999
    assert t._cap_seq(100000000) == 99999999
    assert t._cap_seq(500000000) == 99999999


def test_month_window():
    kf = SimpleNamespace(
        id=1,
        file_encoding=None,
        file_name="x",
        abstract="x",
        knowledge_id=10,
        create_time=datetime(2026, 4, 15, 10, 30, 0),
    )
    t = FileEncodingTransformer(invoke_user_id=42, knowledge_file=kf)
    start, end = t._month_window()
    assert start == datetime(2026, 4, 1, 0, 0, 0, 0)
    assert end == datetime(2026, 5, 1, 0, 0, 0, 0)


def test_month_window_december_rolls_over():
    kf = SimpleNamespace(
        id=1,
        file_encoding=None,
        file_name="x",
        abstract="x",
        knowledge_id=10,
        create_time=datetime(2026, 12, 31, 23, 59, 59),
    )
    t = FileEncodingTransformer(invoke_user_id=42, knowledge_file=kf)
    start, end = t._month_window()
    assert start == datetime(2026, 12, 1)
    assert end == datetime(2027, 1, 1)


@pytest.mark.asyncio
async def test_do_work_skips_when_shougang_disabled():
    kf = SimpleNamespace(
        id=1,
        file_encoding=None,
        file_name="x",
        abstract="x",
        knowledge_id=10,
        create_time=datetime(2026, 4, 15),
    )
    t = FileEncodingTransformer(invoke_user_id=42, knowledge_file=kf)
    fake_conf = SimpleNamespace(enabled=False, prefix=None)
    with patch.object(type(_enc_mod.bisheng_settings), "aget_shougang_conf", AsyncMock(return_value=fake_conf)):
        await t._do_work()
    assert kf.file_encoding is None


@pytest.mark.asyncio
async def test_do_work_skips_when_encoding_already_present():
    kf = SimpleNamespace(
        id=1,
        file_encoding="GF-STD-SC-20260300000001",
        file_name="x",
        abstract="x",
        knowledge_id=10,
        create_time=datetime(2026, 4, 15),
    )
    t = FileEncodingTransformer(invoke_user_id=42, knowledge_file=kf)
    fake_conf = SimpleNamespace(enabled=True, prefix="GF")
    with patch.object(type(_enc_mod.bisheng_settings), "aget_shougang_conf", AsyncMock(return_value=fake_conf)):
        await t._do_work()
    assert kf.file_encoding == "GF-STD-SC-20260300000001"


@pytest.mark.asyncio
async def test_encoding_uses_registered_worker_loop_and_native_async_loop(monkeypatch):
    import asyncio

    from bisheng.utils import async_utils

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(async_utils, "_preferred_loop", loop)
    transformer = FileEncodingTransformer(invoke_user_id=42, knowledge_file=SimpleNamespace(id=7))
    seen = []

    async def record_loop():
        seen.append(asyncio.get_running_loop())

    monkeypatch.setattr(transformer, "_do_work", record_loop)
    assert await asyncio.to_thread(transformer.transform_documents, []) == []
    assert await transformer.atransform_documents([]) == []
    assert seen == [loop, loop]


def test_transform_documents_runs_on_registered_bridge_loop():
    """The Celery worker's bridge loop owns the process-wide DB / Redis clients.
    The transformer must use that loop, not a private one: a private loop drove
    those clients from a second loop on test env H ("attached to a different loop")."""
    import asyncio
    import threading

    from bisheng.utils.async_utils import set_preferred_bridge_loop

    worker_loop = asyncio.new_event_loop()
    threading.Thread(target=worker_loop.run_forever, daemon=True).start()
    set_preferred_bridge_loop(worker_loop)
    seen = {}

    async def fake_conf(self):
        seen["loop"] = asyncio.get_running_loop()
        return SimpleNamespace(enabled=False, prefix=None)

    kf = SimpleNamespace(id=1, file_encoding=None, knowledge_id=10, create_time=datetime(2026, 4, 15))
    try:
        with patch.object(type(_enc_mod.bisheng_settings), "aget_shougang_conf", fake_conf):
            FileEncodingTransformer(invoke_user_id=42, knowledge_file=kf).transform_documents([])
        assert seen["loop"] is worker_loop
    finally:
        set_preferred_bridge_loop(None)
        worker_loop.call_soon_threadsafe(worker_loop.stop)
