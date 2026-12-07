from unittest.mock import AsyncMock

import pytest
from redis.exceptions import ConnectionError
from sqlmodel import select

from bisheng.kunlian_integration.domain.models.redis_v1 import IntegrationInbox, IntegrationOutbox
from bisheng.kunlian_integration.domain.repositories.redis_v1 import RedisIntegrationRepository
from bisheng.kunlian_integration.domain.services.adapter import BusinessOutcome, RedisV1Adapter
from test.kunlian_integration.test_protocol import event, raw


async def ingest(store, value, sid="1-0"):
    return await store.ingest(sid, {b"event": raw(value)}, tenants={"demo-tenant"}, control_tenant="demo-tenant")


async def rows(store, model):
    async with store.sessions() as session:
        return list((await session.exec(select(model))).all())


async def test_restarted_repository_deduplicates_exact_bytes(store):
    v = event()
    assert await ingest(store, v) == "INGESTED"
    restarted = RedisIntegrationRepository(store.connection_key, sessions=store.sessions, clock=store.clock)
    assert await ingest(restarted, v, "2-0") == "INGESTED"
    assert len(await rows(store, IntegrationInbox)) == 1


@pytest.mark.parametrize("conflict", ["id", "sequence"])
async def test_conflicts_are_isolated_and_block_admission(store, conflict):
    original = event()
    await ingest(store, original)
    changed = {**original, "sequence": "2"} if conflict == "id" else event()
    assert await ingest(store, changed, "2-0") == "ISOLATED"
    assert (await store.state()).received == 1
    assert (await store.state()).conflicted


async def test_gap_is_durable_and_only_contiguous_watermark_advances(store):
    await ingest(store, event(2))
    assert (await store.state()).received == 0
    assert await store.claim() is None
    await ingest(store, event(1), "2-0")
    assert (await store.state()).received == 2


async def test_malformed_and_wrong_tenant_do_not_advance_watermark(store):
    await store.ingest("1-0", {b"event": b"bad"}, tenants={"demo-tenant"}, control_tenant="demo-tenant")
    await ingest(store, {**event(), "tenant_id": "foreign"}, "2-0")
    assert (await store.state()).received == 0
    assert all(r.status == "ISOLATED" for r in await rows(store, IntegrationInbox))


async def test_ack_only_after_durable_commit(store, registration):
    transport = AsyncMock()
    committed = []

    async def ack(_):
        committed.extend(await rows(store, IntegrationInbox))

    transport.ack.side_effect = ack
    adapter = RedisV1Adapter(registration, store, transport, AsyncMock())
    await adapter.ingest_entries([(b"1-0", {b"event": raw(event())})])
    assert len(committed) == 1
    store.ingest = AsyncMock(side_effect=OSError("SQL unavailable"))
    with pytest.raises(OSError):
        await adapter.ingest_entries([(b"2-0", {b"event": raw(event(2))})])
    assert transport.ack.await_count == 1


async def test_publication_retries_original_bytes_and_does_not_skip_a_hole(store, registration):
    async with store.transaction() as (session, state):
        store.enqueue(session, state, "demo-tenant", "sync.checkpoint", {"received_through": "0"})
        store.enqueue(session, state, "demo-tenant", "sync.checkpoint", {"received_through": "0"})
    transport = AsyncMock()
    transport.publish.side_effect = [ConnectionError(), "1-0", "2-0"]
    adapter = RedisV1Adapter(registration, store, transport, AsyncMock())
    assert await adapter.publish_one()
    assert not await adapter.publish_one()
    store.now[0] += 5
    await adapter.publish_one()
    await adapter.publish_one()
    assert transport.publish.call_args_list[0] == transport.publish.call_args_list[1]
    assert transport.publish.call_args_list[1] != transport.publish.call_args_list[2]
    assert all(r.status == "PUBLISHED" for r in await rows(store, IntegrationOutbox))


async def test_shadow_never_reports_applied_for_business_event(store, registration):
    business = AsyncMock()
    business.prepare.return_value = {"mode": "shadow"}
    business.apply.return_value = BusinessOutcome("RECEIVED")
    adapter = RedisV1Adapter(registration, store, AsyncMock(), business)
    await ingest(store, event())
    assert await adapter.process_one()
    messages = await rows(store, IntegrationOutbox)
    assert len(messages) == 1
    assert '"status":"RECEIVED"' in messages[0].raw
    assert not await adapter.process_one()


async def test_semantically_equal_object_revision_is_not_a_conflict(store, registration):
    business = AsyncMock()
    business.prepare.return_value = {"mode": "shadow"}
    business.apply.return_value = BusinessOutcome("RECEIVED")
    adapter = RedisV1Adapter(registration, store, AsyncMock(), business)
    original = event()
    await ingest(store, original)
    await adapter.process_one()
    reordered = event(2, payload=dict(reversed(list(original["payload"].items()))))
    await ingest(store, reordered, "2-0")
    await adapter.process_one()
    assert not (await store.state()).conflicted
    assert any(r.status == "SUPERSEDED" for r in await rows(store, IntegrationInbox))


async def test_call_id_is_unique_across_subjects_and_restarts(store):
    cid, _, _ = await store.reserve_call("demo-tenant", "call-1", {"actor": "alice", "target": "a", "scope": "none"})
    second = RedisIntegrationRepository(store.connection_key, sessions=store.sessions, clock=store.clock)
    assert (await second.reserve_call("demo-tenant", "call-1", {"actor": "alice", "target": "a", "scope": "none"}))[
        0
    ] == cid
    from bisheng.kunlian_integration.domain.schemas.protocol import ProtocolError

    with pytest.raises(ProtocolError, match="EVENT_CONFLICT"):
        await second.reserve_call("demo-tenant", "call-1", {"actor": "bob", "target": "a", "scope": "none"})
