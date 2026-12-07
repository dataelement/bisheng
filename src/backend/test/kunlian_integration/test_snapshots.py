from unittest.mock import AsyncMock
from uuid import uuid4

from bisheng.kunlian_integration.domain.models.redis_v1 import IntegrationInbox, IntegrationObject, IntegrationSnapshot
from bisheng.kunlian_integration.domain.services.adapter import BusinessOutcome, RedisV1Adapter
from test.kunlian_integration.test_delivery import ingest, rows
from test.kunlian_integration.test_protocol import event


def adapter_for(registration, store):
    registration = registration.model_copy(update={"mode": "managed", "legacy_identity_writes_frozen": True})
    business = AsyncMock()
    business.prepare.return_value = {"mode": "identity"}
    business.apply.return_value = BusinessOutcome(references={"external_tenant_id": "2"})
    business.validate_snapshot.return_value = BusinessOutcome()
    return RedisV1Adapter(registration, store, AsyncMock(), business)


async def process(adapter):
    while await adapter.process_one():
        pass


def snapshot_events(start=1, baseline="0", records=None, *, page_count=1, record_count=None):
    common = {"snapshot_id": str(uuid4()), "domain": "IDENTITY"}
    records = records or [{"event_type": "identity.tenant.changed", "payload": event()["payload"]}]
    return [
        event(start, "sync.snapshot.started", {**common, "baseline_sequence": baseline}),
        event(start + 1, "sync.snapshot.page", {**common, "page_number": 1, "records": records}),
        event(
            start + 2,
            "sync.snapshot.completed",
            {
                **common,
                "page_count": page_count,
                "record_count": len(records) if record_count is None else record_count,
            },
        ),
    ]


async def test_snapshot_is_invisible_until_complete(store, registration):
    adapter = adapter_for(registration, store)
    start, page, complete = snapshot_events()
    await ingest(store, start)
    await ingest(store, page, "2-0")
    await process(adapter)
    assert await rows(store, IntegrationObject) == []
    await ingest(store, complete, "3-0")
    await process(adapter)
    assert (await rows(store, IntegrationObject))[0].status == "APPLIED"
    assert (await rows(store, IntegrationSnapshot))[0].status == "APPLIED"


async def test_missing_pages_and_duplicate_objects_do_not_replace_previous_snapshot(store, registration):
    adapter = adapter_for(registration, store)
    original = event()
    await ingest(store, original)
    await process(adapter)
    records = [
        {
            "event_type": "identity.tenant.changed",
            "payload": {**original["payload"], "revision": "2", "display_name": "must not commit"},
        }
    ]
    for index, value in enumerate(snapshot_events(2, "1", records, page_count=2), 2):
        await ingest(store, value, f"{index}-0")
    await process(adapter)
    obj = (await rows(store, IntegrationObject))[0]
    assert obj.revision == 1 and obj.payload["display_name"] == original["payload"]["display_name"]
    assert any(r.status == "REJECTED" and r.code == "SNAPSHOT_INVALID" for r in await rows(store, IntegrationInbox))


async def test_increment_newer_than_snapshot_baseline_survives(store, registration):
    adapter = adapter_for(registration, store)
    await ingest(store, event())
    await process(adapter)
    records = [{"event_type": "identity.tenant.changed", "payload": {**event()["payload"], "revision": "2"}}]
    start, page, complete = snapshot_events(2, "1", records)
    increment = event(3, payload={**event()["payload"], "revision": "3", "status": "DELETED"})
    page["sequence"], complete["sequence"] = "4", "5"
    for index, value in enumerate([start, increment, page, complete], 2):
        await ingest(store, value, f"{index}-0")
    await process(adapter)
    obj = (await rows(store, IntegrationObject))[0]
    assert obj.revision == 3 and obj.payload["status"] == "DELETED"


async def test_missing_mapping_keeps_completion_recoverable(store, registration):
    adapter = adapter_for(registration, store)
    adapter.business.validate_snapshot.return_value = BusinessOutcome("WAITING_MAPPING", "USER_MAPPING_REQUIRED")
    for index, value in enumerate(snapshot_events(), 1):
        await ingest(store, value, f"{index}-0")
    await process(adapter)
    assert await rows(store, IntegrationObject) == []
    assert any(r.status == "WAITING_MAPPING" for r in await rows(store, IntegrationInbox))
    adapter.business.validate_snapshot.return_value = BusinessOutcome()
    store.now[0] += 31
    await process(adapter)
    assert (await rows(store, IntegrationObject))[0].status == "APPLIED"
