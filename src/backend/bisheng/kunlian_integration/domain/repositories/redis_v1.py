"""SQL is the durable source for delivery, dedupe and business projection.

No Redis calls occur here. Callers that mutate a resource may use enqueue_in()
inside their owning transaction, so resource revision + sequence + Outbox commit
together. A single stream-row lock serializes sequence allocation/claims.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.kunlian_integration.domain.models.redis_v1 import (
    IntegrationCall,
    IntegrationInbox,
    IntegrationObject,
    IntegrationOutbox,
    IntegrationPeerResult,
    IntegrationSnapshot,
    IntegrationSnapshotPage,
    IntegrationStream,
)
from bisheng.kunlian_integration.domain.schemas.protocol import (
    MAX_BYTES,
    MAX_REVISION,
    RECEIPT_TYPES,
    Event,
    ProtocolError,
    encode_event,
    object_key,
    parse_event,
)

BACKOFF = (2, 5, 15, 30, 60, 300)


def key(*parts) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def digest(payload) -> str:
    return key(payload)


def timestamp(now: int) -> str:
    return datetime.fromtimestamp(now, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def retry_delay(attempt: int) -> int:
    delay = BACKOFF[min(max(0, attempt - 1), len(BACKOFF) - 1)]
    return max(1, int(delay * (1 + random.random() * 0.2)))


class RedisIntegrationRepository:
    def __init__(self, connection_key, *, sessions=None, clock=time.time):
        self.connection_key = connection_key
        self.sessions = sessions or get_async_db_session
        self.clock = clock

    async def initialize(self):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                if await session.get(IntegrationStream, self.connection_key) is None:
                    session.add(IntegrationStream(connection_key=self.connection_key))
                    try:
                        await session.commit()
                    except IntegrityError:
                        await session.rollback()
                        # A concurrent initializer must have created exactly our row.
                        if await session.get(IntegrationStream, self.connection_key) is None:
                            raise

    async def record_reclaim(self, cursor, deleted):
        async with self.transaction() as (session, current):
            current.reclaim_cursor, current.reclaim_at = cursor, int(self.clock())
            for stream_id in deleted:
                sid = stream_id.decode() if isinstance(stream_id, bytes) else str(stream_id)
                await self._isolate(session, current, sid, b"", "SEQUENCE_GAP")
            session.add(current)

    async def reject(self, iid, fence, event, code):
        async with self.transaction() as (session, state):
            row = await session.get(IntegrationInbox, iid)
            if row.fence == fence:
                await self.record_result(session, state, row, event, "REJECTED", code)
                if code == "EVENT_CONFLICT":
                    state.conflicted = True
                    session.add(state)
                session.add(row)

    async def control_waiting(self, iid, fence, event, status, code):
        async with self.transaction() as (session, state):
            row = await session.get(IntegrationInbox, iid)
            if row.fence == fence:
                await self.record_result(session, state, row, event, status, code)
                row.retry_at = int(self.clock()) + 30
                session.add(row)

    async def ensure_bootstrap(self, registration_digest, tenants, *, managed):
        from types import SimpleNamespace

        async with self.transaction() as (session, state):
            if state.bootstrap_digest == registration_digest:
                return
            for tenant in tenants:
                identity_id, catalog_id = str(uuid4()), str(uuid4())
                self.enqueue(
                    session,
                    state,
                    tenant,
                    "sync.snapshot.requested",
                    {"snapshot_id": identity_id, "domain": "IDENTITY"},
                )
                if managed:
                    source = SimpleNamespace(
                        tenant_id=tenant, payload={"snapshot_id": catalog_id}, correlation_id=catalog_id, event_id=None
                    )
                    await self.emit_catalog_snapshot(session, state, source)
            state.bootstrap_digest = registration_digest
            session.add(state)

    @asynccontextmanager
    async def transaction(self):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                try:
                    state = (
                        await session.exec(
                            select(IntegrationStream)
                            .where(IntegrationStream.connection_key == self.connection_key)
                            .with_for_update()
                        )
                    ).one()
                    yield session, state
                    await session.commit()
                except BaseException:
                    await session.rollback()
                    raise

    @staticmethod
    def enqueue_in(session, state, *, tenant_id, event_type, payload, now, correlation_id=None, causation_id=None):
        if state.allocated >= MAX_REVISION:
            raise ProtocolError("INTERNAL_ERROR")
        sequence = state.allocated + 1
        event_id = str(uuid4())
        event = Event.model_validate(
            {
                "schema_version": "1.0",
                "event_id": event_id,
                "event_type": event_type,
                "integration_id": "bisheng-workflow",
                "producer": "bisheng-workflow",
                "recipient": "kunlian",
                "tenant_id": tenant_id,
                "sequence": str(sequence),
                "occurred_at": timestamp(now),
                "correlation_id": correlation_id or event_id,
                "causation_id": causation_id,
                "payload": payload,
            }
        )
        raw = encode_event(event).decode()
        state.allocated = sequence
        session.add(state)
        session.add(
            IntegrationOutbox(event_id=event_id, connection_key=state.connection_key, sequence=sequence, raw=raw)
        )
        return event_id

    def enqueue(self, session, state, tenant, event_type, payload, source=None):
        return self.enqueue_in(
            session,
            state,
            tenant_id=tenant,
            event_type=event_type,
            payload=payload,
            now=int(self.clock()),
            correlation_id=source.correlation_id if source else None,
            causation_id=source.event_id if source else None,
        )

    def object_id(self, tenant, event_type, payload):
        return key(self.connection_key, tenant, object_key(event_type, payload))

    async def _isolate(self, session, state, stream_id, raw, code):
        sha = hashlib.sha256(raw).hexdigest()
        iid = key(self.connection_key, "isolated", stream_id, sha)
        if await session.get(IntegrationInbox, iid) is None:
            session.add(
                IntegrationInbox(
                    id=iid,
                    connection_key=self.connection_key,
                    stream_id=stream_id,
                    digest=sha,
                    raw=base64.b64encode(raw[:MAX_BYTES]).decode(),
                    status="ISOLATED",
                    code=code,
                )
            )
        # The affected scope of an invalid event is unknown. A later checkpoint
        # cannot clear this fence; reconciliation must explicitly resolve it.
        state.conflicted = True
        session.add(state)

    async def ingest(self, stream_id: str, fields: dict, *, tenants: set[str], control_tenant: str):
        raw = fields.get(b"event", fields.get("event"))
        if isinstance(raw, str):
            raw = raw.encode()
        # Preserve all field names/values in the digest when the entry shape is invalid.
        valid_shape = len(fields) == 1 and isinstance(raw, bytes)
        if not valid_shape:
            raw = repr(sorted(fields.items(), key=lambda kv: repr(kv[0]))).encode()
        try:
            if not valid_shape:
                raise ProtocolError("INVALID_EVENT")
            event = parse_event(raw, inbound=True, tenants=tenants)
            if event.event_type == "sync.checkpoint" and event.tenant_id != control_tenant:
                raise ProtocolError("TENANT_NOT_ALLOWED")
        except ProtocolError as exc:
            async with self.transaction() as (session, state):
                await self._isolate(session, state, stream_id, raw, str(exc))
            return "ISOLATED"
        sha = hashlib.sha256(raw).hexdigest()
        iid = key(self.connection_key, event.producer, event.event_id)
        sequence_key = key(self.connection_key, event.sequence)
        async with self.transaction() as (session, state):
            previous = await session.get(IntegrationInbox, iid)
            occupied = (
                await session.exec(select(IntegrationInbox).where(IntegrationInbox.sequence_key == sequence_key))
            ).first()
            if previous is not None or occupied is not None:
                if previous and previous.digest == sha and occupied and occupied.id == iid:
                    return previous.status
                await self._isolate(session, state, stream_id, raw, "EVENT_CONFLICT")
                return "ISOLATED"
            oid = None
            if event.event_type in RECEIPT_TYPES - {"sync.snapshot.requested", "sync.snapshot.completed"}:
                oid = self.object_id(event.tenant_id, event.event_type, event.payload)
            row = IntegrationInbox(
                id=iid,
                connection_key=self.connection_key,
                sequence_key=sequence_key,
                sequence=int(event.sequence),
                event_id=event.event_id,
                external_tenant_id=event.tenant_id,
                event_type=event.event_type,
                object_id=oid,
                raw=raw.decode(),
                digest=sha,
                stream_id=stream_id,
            )
            session.add(row)
            await session.flush()
            state.highest_received = max(state.highest_received, int(event.sequence))
            # Bounded catch-up. A later tick continues from this durable cursor.
            await self._advance_received(session, state)
            session.add(state)
        return "INGESTED"

    async def _advance_received(self, session, state):
        for _ in range(1000):
            row = (
                await session.exec(
                    select(IntegrationInbox.id).where(
                        IntegrationInbox.sequence_key == key(self.connection_key, str(state.received + 1))
                    )
                )
            ).first()
            if row is None:
                break
            state.received += 1

    async def claim(self):
        now = int(self.clock())
        async with self.transaction() as (session, state):
            await self._advance_received(session, state)
            active = (
                await session.exec(
                    select(IntegrationInbox.id)
                    .where(
                        IntegrationInbox.connection_key == self.connection_key,
                        IntegrationInbox.status == "PROCESSING",
                        IntegrationInbox.lease_until > now,
                    )
                    .limit(1)
                )
            ).first()
            if active:
                return None
            row = (
                await session.exec(
                    select(IntegrationInbox)
                    .where(
                        IntegrationInbox.connection_key == self.connection_key,
                        IntegrationInbox.status.in_(("INGESTED", "WAITING_MAPPING", "RETRYING", "PROCESSING")),
                        IntegrationInbox.retry_at <= now,
                        IntegrationInbox.lease_until <= now,
                        IntegrationInbox.sequence <= state.received,
                    )
                    .order_by(IntegrationInbox.sequence)
                    .limit(1)
                )
            ).first()
            if row is None:
                return None
            row.status, row.lease_until, row.fence = "PROCESSING", now + 60, row.fence + 1
            session.add(row)
            await session.flush()
            # Plain immutable values survive session closure.
            return row.id, row.fence, row.raw, row.plan

    async def record_result(self, session, state, row, event, status, code="OK", references=None):
        row.status, row.code, row.lease_until = status, code, 0
        if event.event_type not in RECEIPT_TYPES:
            return
        refs = references or {}
        signature = digest([status, code, refs])
        if row.result_signature == signature:
            return
        row.result_revision += 1
        row.result_signature = signature
        self.enqueue(
            session,
            state,
            event.tenant_id,
            "processing.result",
            {
                "request_event_id": event.event_id,
                "result_revision": str(row.result_revision),
                "status": status,
                "code": code,
                "references": refs,
            },
            event,
        )

    async def freeze_plan(self, iid, fence, plan):
        async with self.transaction() as (session, _):
            row = await session.get(IntegrationInbox, iid)
            if row.fence != fence or row.status != "PROCESSING":
                return False
            if row.plan is not None and row.plan != plan:
                raise ProtocolError("EVENT_CONFLICT")
            row.plan = plan
            session.add(row)
        return True

    async def prepare_object(self, iid, fence, event):
        async with self.transaction() as (session, state):
            row = await session.get(IntegrationInbox, iid)
            if row.fence != fence or row.status != "PROCESSING":
                return None, False
            oid = self.object_id(event.tenant_id, event.event_type, event.payload)
            obj = await session.get(IntegrationObject, oid)
            revision, body_digest = int(event.payload["revision"]), digest(event.payload)
            if obj and (
                obj.revision > revision
                or (
                    obj.revision == revision
                    and obj.digest == body_digest
                    and (obj.status in {"APPLIED", "REMOVED"} or obj.sequence != int(event.sequence))
                )
            ):
                await self.record_result(session, state, row, event, "SUPERSEDED")
                session.add(row)
                return None, False
            if obj and obj.revision == revision and obj.digest != body_digest:
                state.conflicted = True
                await self.record_result(session, state, row, event, "REJECTED", "REVISION_CONFLICT")
                session.add(row)
                return None, False
            previous = obj.previous_payload if obj and obj.revision == revision else obj.payload if obj else None
            if obj is None:
                obj = IntegrationObject(
                    id=oid,
                    connection_key=self.connection_key,
                    external_tenant_id=event.tenant_id,
                    domain="GRANT" if event.event_type == "access.grant.changed" else "IDENTITY",
                    event_type=event.event_type,
                    revision=revision,
                    sequence=int(event.sequence),
                    payload=event.payload,
                    digest=body_digest,
                )
            else:
                obj.previous_payload = previous
                obj.revision, obj.sequence, obj.payload, obj.digest = (
                    revision,
                    int(event.sequence),
                    event.payload,
                    body_digest,
                )
                obj.status = "PENDING"
            session.add(obj)
            return previous, True

    async def finish_object(self, iid, fence, event, *, status, code="OK", references=None):
        async with self.transaction() as (session, state):
            row = await session.get(IntegrationInbox, iid)
            if row.fence != fence or row.status != "PROCESSING":
                return False
            obj = await session.get(IntegrationObject, row.object_id)
            if obj and obj.revision == int(event.payload["revision"]):
                obj.status, obj.code = status, code
                session.add(obj)
                if event.event_type == "access.grant.changed" and status == "APPLIED":
                    obj.effective_revision += 1
                    obj.effective_status = "REVOKED" if event.payload["operation"] == "REVOKE" else "APPLIED"
                    self.enqueue(
                        session,
                        state,
                        event.tenant_id,
                        "access.grant.effective.changed",
                        {
                            "grant_id": event.payload["grant_id"],
                            "revision": event.payload["revision"],
                            "effective_revision": str(obj.effective_revision),
                            "status": "REVOKED" if event.payload["operation"] == "REVOKE" else "APPLIED",
                            "reason_code": code,
                        },
                        event,
                    )
                elif event.event_type in {"identity.tenant.changed", "identity.user.changed"} and status == "APPLIED":
                    obj.effective_revision += 1
                    refs = references or {}
                    obj.mapped_tenant_id = refs["external_tenant_id"]
                    obj.mapped_user_id = refs.get("external_user_id")
                    user_mapping = event.event_type == "identity.user.changed"
                    self.enqueue(
                        session,
                        state,
                        event.tenant_id,
                        "identity.mapping.changed",
                        {
                            "mapping_type": "USER" if user_mapping else "TENANT",
                            "revision": str(obj.effective_revision),
                            "external_tenant_id": refs["external_tenant_id"],
                            "user": event.payload["user"] if user_mapping else None,
                            "external_user_id": refs.get("external_user_id") if user_mapping else None,
                            "status": "ACTIVE" if event.payload["status"] == "ACTIVE" else "REMOVED",
                        },
                        event,
                    )
            await self.record_result(session, state, row, event, status, code, references)
            if status == "WAITING_MAPPING":
                row.retry_at = int(self.clock()) + 30
                if row.plan and row.plan.get("mode") == "waiting":
                    row.plan = None
            session.add(row)
            # A new identity/resource mapping wakes durable waiting tasks.
            if status == "APPLIED" and event.event_type.startswith("identity."):
                for waiting in (
                    await session.exec(
                        select(IntegrationInbox)
                        .where(
                            IntegrationInbox.connection_key == self.connection_key,
                            IntegrationInbox.status == "WAITING_MAPPING",
                        )
                        .limit(100)
                    )
                ).all():
                    waiting.retry_at = 0
                    session.add(waiting)
        return True

    async def fail_attempt(self, iid, fence, event, code="DEPENDENCY_UNAVAILABLE"):
        async with self.transaction() as (session, _state):
            row = await session.get(IntegrationInbox, iid)
            if row.fence != fence or row.status != "PROCESSING":
                return
            row.attempts += 1
            row.lease_until = 0
            row.code = code
            if row.attempts > len(BACKOFF):
                # Transport failure is not a terminal business rejection.
                row.status = "FAILED"
            else:
                row.status, row.retry_at = "RETRYING", int(self.clock()) + retry_delay(row.attempts)
            session.add(row)

    async def get_object(self, tenant, event_type, payload):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                return await session.get(IntegrationObject, self.object_id(tenant, event_type, payload))

    async def list_objects(self, tenant, domain=None):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                stmt = select(IntegrationObject).where(
                    IntegrationObject.connection_key == self.connection_key,
                    IntegrationObject.external_tenant_id == tenant,
                )
                if domain:
                    stmt = stmt.where(IntegrationObject.domain == domain)
                return list((await session.exec(stmt.order_by(IntegrationObject.id))).all())

    async def checkpoint(self, control_tenant):
        now = int(self.clock())
        async with self.transaction() as (session, state):
            if now - state.checkpoint_sent_at >= 60:
                self.enqueue(
                    session, state, control_tenant, "sync.checkpoint", {"received_through": str(state.received)}
                )
                state.checkpoint_sent_at = now
                session.add(state)

    @asynccontextmanager
    async def publication(self):
        """Hold the SQL stream lock across ONE bounded XADD; no stale lease sender.

        Connection loss aborts this transaction. A retry sends identical bytes.
        A peer-confirmed event may be replayed even when its local publish mark
        was lost. NEVER skip a FAILED hole to publish a later sequence.
        """
        now = int(self.clock())
        async with self.transaction() as (session, _state):
            row = (
                await session.exec(
                    select(IntegrationOutbox)
                    .where(
                        IntegrationOutbox.connection_key == self.connection_key,
                        IntegrationOutbox.status != "PUBLISHED",
                    )
                    .order_by(IntegrationOutbox.sequence)
                    .limit(1)
                )
            ).first()
            if row is not None and (row.status == "FAILED" or row.retry_at > now):
                yield None
                return
            if row is None:
                yield None
                return
            yield row
            session.add(row)

    async def replay_candidates(self):
        now = int(self.clock())
        async with self.transaction() as (session, state):
            if now - state.peer_checkpoint_at < 120 or now - state.replay_at < 60:
                return []
            start = max(state.peer_received, state.replay_cursor)
            rows = (
                await session.exec(
                    select(IntegrationOutbox)
                    .where(
                        IntegrationOutbox.connection_key == self.connection_key,
                        IntegrationOutbox.sequence > start,
                        IntegrationOutbox.status == "PUBLISHED",
                    )
                    .order_by(IntegrationOutbox.sequence)
                    .limit(100)
                )
            ).all()
            # Requeue a bounded ordered range; it goes through the SAME stream lock.
            for row in rows:
                row.status, row.retry_at, row.attempts = "QUEUED", 0, 0
                session.add(row)
            state.replay_cursor = rows[-1].sequence if len(rows) == 100 else state.peer_received
            state.replay_at = now
            session.add(state)
            return [r.event_id for r in rows]

    async def state(self):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                return await session.get(IntegrationStream, self.connection_key)

    async def reserve_call(self, tenant, call_id, intent):
        cid, intent_digest = key(self.connection_key, tenant, call_id), digest(intent)
        async with self.transaction() as (session, _):
            row = await session.get(IntegrationCall, cid)
            if row and row.digest != intent_digest:
                raise ProtocolError("EVENT_CONFLICT")
            if row is None:
                row = IntegrationCall(
                    id=cid,
                    connection_key=self.connection_key,
                    external_tenant_id=tenant,
                    call_id=call_id,
                    digest=intent_digest,
                    intent=intent,
                    created_at=int(self.clock()),
                )
                session.add(row)
                await session.flush()
            return row.id, row.session_id, row.result

    async def get_call(self, tenant, call_id):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                return await session.get(IntegrationCall, key(self.connection_key, tenant, call_id))

    async def complete_call(self, cid, session_id, result=None):
        async with self.transaction() as (session, _):
            row = await session.get(IntegrationCall, cid)
            if row.session_id and row.session_id != session_id:
                raise ProtocolError("EVENT_CONFLICT")
            row.session_id = session_id
            if result is not None:
                row.result = result
            session.add(row)

    async def pending_for_object(self, oid, revision):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                obj = await session.get(IntegrationObject, oid)
                covered_through = obj.sequence if obj and obj.status == "APPLIED" else -1
                rows = (
                    await session.exec(
                        select(IntegrationInbox).where(
                            IntegrationInbox.connection_key == self.connection_key,
                            IntegrationInbox.object_id == oid,
                            IntegrationInbox.sequence > covered_through,
                            IntegrationInbox.status.notin_(("APPLIED", "SUPERSEDED")),
                        )
                    )
                ).all()
                return any(int(json.loads(r.raw)["payload"]["revision"]) >= revision for r in rows)

    async def baselines_ready(self, tenant):
        with tenant_execution_scope(1):
            async with self.sessions() as session:
                snapshots = (
                    await session.exec(
                        select(IntegrationSnapshot).where(
                            IntegrationSnapshot.connection_key == self.connection_key,
                            IntegrationSnapshot.external_tenant_id == tenant,
                        )
                    )
                ).all()
                for domain in ("IDENTITY", "CATALOG"):
                    candidates = [s for s in snapshots if s.domain == domain and s.status != "SUPERSEDED"]
                    if (
                        not candidates
                        or max(candidates, key=lambda s: (s.baseline, s.started_sequence)).status != "APPLIED"
                    ):
                        return False
                return True

    async def retry_failed(self, direction, event_id):
        """Explicit operations recovery; never clear protocol isolation fences."""
        async with self.transaction() as (session, _):
            if direction == "outbound":
                row = await session.get(IntegrationOutbox, event_id)
            elif direction == "inbound":
                row = await session.get(IntegrationInbox, key(self.connection_key, "kunlian", event_id))
            else:
                raise ValueError("Unknown integration direction")
            if row is None or row.connection_key != self.connection_key or row.status != "FAILED":
                return False
            row.status, row.attempts, row.retry_at = "QUEUED" if direction == "outbound" else "INGESTED", 0, 0
            if direction == "inbound":
                row.lease_until = 0
                row.fence += 1
            session.add(row)
            return True

    async def grant_source(self, tenant, grant_id):
        obj = await self.get_object(tenant, "access.grant.changed", {"grant_id": grant_id})
        return obj.owned_assignee_id if obj else None

    async def save_grant_source(self, tenant, grant_id, assignee):
        async with self.transaction() as (session, _):
            obj = await session.get(
                IntegrationObject, self.object_id(tenant, "access.grant.changed", {"grant_id": grant_id})
            )
            obj.owned_assignee_id = assignee
            session.add(obj)

    async def effective_status(self, oid, revision, status, code):
        async with self.transaction() as (session, state):
            obj = await session.get(IntegrationObject, oid)
            if obj is None or obj.revision != revision or obj.status != "APPLIED" or obj.payload["operation"] != "SET":
                return
            if obj.effective_status == status and obj.code == code:
                return
            obj.effective_status, obj.code = status, code
            obj.effective_revision += 1
            session.add(obj)
            self.enqueue(
                session,
                state,
                obj.external_tenant_id,
                "access.grant.effective.changed",
                {
                    "grant_id": obj.payload["grant_id"],
                    "revision": str(obj.revision),
                    "effective_revision": str(obj.effective_revision),
                    "status": status,
                    "reason_code": code,
                },
            )

    def snapshot_key(self, event):
        return key(self.connection_key, event.tenant_id, event.payload["snapshot_id"])

    async def start_snapshot(self, session, event):
        p, sid = event.payload, self.snapshot_key(event)
        if int(p["baseline_sequence"]) >= int(event.sequence):
            raise ProtocolError("SNAPSHOT_INVALID")
        old = await session.get(IntegrationSnapshot, sid)
        if old:
            if (old.domain, old.baseline) != (p["domain"], int(p["baseline_sequence"])):
                raise ProtocolError("SNAPSHOT_INVALID")
            return
        session.add(
            IntegrationSnapshot(
                id=sid,
                connection_key=self.connection_key,
                external_tenant_id=event.tenant_id,
                snapshot_id=p["snapshot_id"],
                domain=p["domain"],
                baseline=int(p["baseline_sequence"]),
                started_sequence=int(event.sequence),
            )
        )

    async def stage_snapshot_page(self, session, event):
        sid, p = self.snapshot_key(event), event.payload
        snapshot = await session.get(IntegrationSnapshot, sid)
        if (
            snapshot is None
            or snapshot.domain != p["domain"]
            or snapshot.status != "STAGING"
            or int(event.sequence) <= snapshot.started_sequence
        ):
            raise ProtocolError("SNAPSHOT_INVALID")
        pid = key(sid, p["page_number"])
        old = await session.get(IntegrationSnapshotPage, pid)
        body_digest = digest(p["records"])
        if old and old.digest != body_digest:
            raise ProtocolError("SNAPSHOT_INVALID")
        if old is None:
            session.add(
                IntegrationSnapshotPage(
                    id=pid, snapshot_key=sid, number=p["page_number"], records=p["records"], digest=body_digest
                )
            )

    async def _snapshot_records(self, session, event):
        p, sid = event.payload, self.snapshot_key(event)
        snapshot = await session.get(IntegrationSnapshot, sid)
        if snapshot is None or snapshot.domain != p["domain"]:
            raise ProtocolError("SNAPSHOT_INVALID")
        pages = (
            await session.exec(
                select(IntegrationSnapshotPage)
                .where(IntegrationSnapshotPage.snapshot_key == sid)
                .order_by(IntegrationSnapshotPage.number)
            )
        ).all()
        records = [r for page in pages for r in page.records]
        if (
            len(pages) != p["page_count"]
            or [page.number for page in pages] != list(range(1, p["page_count"] + 1))
            or len(records) != p["record_count"]
        ):
            raise ProtocolError("SNAPSHOT_INVALID")
        keys = [object_key(r["event_type"], r["payload"]) for r in records]
        if len(set(keys)) != len(keys) or any(
            (r["event_type"].startswith("identity.")) != (p["domain"] == "IDENTITY") for r in records
        ):
            raise ProtocolError("SNAPSHOT_INVALID")
        return snapshot, records

    async def snapshot_records(self, event):
        async with self.transaction() as (session, _):
            _, records = await self._snapshot_records(session, event)
            return records

    def emit_snapshot_mapping(self, session, state, obj, source, *, removed=False):
        if obj.event_type not in {"identity.tenant.changed", "identity.user.changed"} or not obj.mapped_tenant_id:
            return
        user_mapping = obj.event_type == "identity.user.changed"
        obj.effective_revision += 1
        self.enqueue(
            session,
            state,
            obj.external_tenant_id,
            "identity.mapping.changed",
            {
                "mapping_type": "USER" if user_mapping else "TENANT",
                "revision": str(obj.effective_revision),
                "external_tenant_id": obj.mapped_tenant_id,
                "user": obj.payload["user"] if user_mapping else None,
                "external_user_id": obj.mapped_user_id if user_mapping else None,
                "status": "REMOVED" if removed or obj.payload["status"] != "ACTIVE" else "ACTIVE",
            },
            source,
        )

    async def finish_snapshot(self, session, state, event, *, managed, mapping_references):
        snapshot, records = await self._snapshot_records(session, event)
        if snapshot.status == "APPLIED":
            return
        active = (
            await session.exec(
                select(IntegrationSnapshot).where(
                    IntegrationSnapshot.connection_key == self.connection_key,
                    IntegrationSnapshot.external_tenant_id == event.tenant_id,
                    IntegrationSnapshot.domain == snapshot.domain,
                    IntegrationSnapshot.status == "APPLIED",
                )
            )
        ).all()
        if any(s.baseline > snapshot.baseline for s in active):
            raise ProtocolError("STALE_REVISION")
        domain = snapshot.domain
        existing = (
            await session.exec(
                select(IntegrationObject).where(
                    IntegrationObject.connection_key == self.connection_key,
                    IntegrationObject.external_tenant_id == event.tenant_id,
                    IntegrationObject.domain == domain,
                )
            )
        ).all()
        incoming = {self.object_id(event.tenant_id, r["event_type"], r["payload"]): r for r in records}
        for obj in existing:
            if obj.sequence <= snapshot.baseline and obj.id not in incoming:
                obj.status = "REMOVED"  # permanent omission tombstone; no forged source revision
                obj.sequence = snapshot.baseline
                if managed:
                    self.emit_snapshot_mapping(session, state, obj, event, removed=True)
                session.add(obj)
        for oid, record in incoming.items():
            p = record["payload"]
            obj = await session.get(IntegrationObject, oid)
            if obj and obj.sequence > snapshot.baseline:
                continue
            if obj and obj.revision > int(p["revision"]):
                raise ProtocolError("SNAPSHOT_INVALID")
            if obj and obj.revision == int(p["revision"]) and obj.digest != digest(p):
                raise ProtocolError("REVISION_CONFLICT")
            if obj is None:
                obj = IntegrationObject(
                    id=oid,
                    connection_key=self.connection_key,
                    external_tenant_id=event.tenant_id,
                    domain=domain,
                    event_type=record["event_type"],
                    revision=int(p["revision"]),
                    sequence=snapshot.baseline,
                    payload=p,
                    digest=digest(p),
                )
            else:
                obj.payload, obj.revision, obj.sequence, obj.digest = (
                    p,
                    int(p["revision"]),
                    snapshot.baseline,
                    digest(p),
                )
            obj.status = "APPLIED" if managed else "SHADOWED"
            if managed:
                refs = mapping_references.get(oid, {})
                if "external_tenant_id" in refs:
                    obj.mapped_tenant_id, obj.mapped_user_id = refs["external_tenant_id"], refs.get("external_user_id")
                self.emit_snapshot_mapping(session, state, obj, event)
            session.add(obj)
        for old in active:
            old.status = "SUPERSEDED"
            session.add(old)
        snapshot.status = "APPLIED" if managed else "SHADOWED"
        session.add(snapshot)

    async def emit_catalog_snapshot(self, session, state, event):
        # Catalog projection + baseline are frozen under the SAME stream lock.
        objects = (
            await session.exec(
                select(IntegrationObject)
                .where(
                    IntegrationObject.connection_key == self.connection_key,
                    IntegrationObject.external_tenant_id == event.tenant_id,
                    IntegrationObject.domain == "CATALOG",
                )
                .order_by(IntegrationObject.id)
            )
        ).all()
        records = [{"event_type": "catalog.resource.changed", "payload": o.payload} for o in objects]
        common = {"snapshot_id": event.payload["snapshot_id"], "domain": "CATALOG"}
        baseline = state.allocated
        sid = key(self.connection_key, event.tenant_id, event.payload["snapshot_id"])
        if await session.get(IntegrationSnapshot, sid) is not None:
            raise ProtocolError("SNAPSHOT_INVALID")
        session.add(
            IntegrationSnapshot(
                id=sid,
                connection_key=self.connection_key,
                external_tenant_id=event.tenant_id,
                snapshot_id=event.payload["snapshot_id"],
                domain="CATALOG",
                baseline=baseline,
                started_sequence=baseline + 1,
                status="SENT",
            )
        )
        self.enqueue(
            session,
            state,
            event.tenant_id,
            "sync.snapshot.started",
            {**common, "baseline_sequence": str(baseline)},
            event,
        )
        pages, current = [], []
        for record in records:
            # Limit both record count and the FINAL serialized envelope, allowing
            # a conservative envelope budget before actual enqueue validation.
            candidate = [*current, record]
            if len(candidate) > 100 or len(json.dumps(candidate, ensure_ascii=False).encode()) > 60 * 1024:
                if not current:
                    raise ProtocolError("INVALID_EVENT")
                pages.append(current)
                current = [record]
            else:
                current = candidate
        if current:
            pages.append(current)
        for number, page in enumerate(pages, 1):
            self.enqueue(
                session,
                state,
                event.tenant_id,
                "sync.snapshot.page",
                {**common, "page_number": number, "records": page},
                event,
            )
        self.enqueue(
            session,
            state,
            event.tenant_id,
            "sync.snapshot.completed",
            {**common, "page_count": len(pages), "record_count": len(records)},
            event,
        )

    async def process_control(self, iid, fence, event, *, managed, mapping_references=None):
        async with self.transaction() as (session, state):
            row = await session.get(IntegrationInbox, iid)
            if row.fence != fence or row.status != "PROCESSING":
                return
            kind, p = event.event_type, event.payload
            outcome = "APPLIED"
            if kind == "sync.checkpoint":
                value = int(p["received_through"])
                occurred = int(
                    datetime.strptime(event.occurred_at, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC).timestamp()
                )
                if value < state.peer_received or value > state.allocated or occurred > int(self.clock()) + 5:
                    raise ProtocolError("INVALID_EVENT")
                # Timestamp freshness is measured from the sender's occurred_at,
                # not local replay time. An old replay cannot extend admission.
                state.peer_received, state.peer_checkpoint_at = value, max(state.peer_checkpoint_at, occurred)
                session.add(state)
            elif kind == "processing.result":
                original = await session.get(IntegrationOutbox, p["request_event_id"])
                if original is None or original.connection_key != self.connection_key:
                    raise ProtocolError("INVALID_EVENT")
                source = Event.model_validate_json(original.raw)
                if source.tenant_id != event.tenant_id:
                    raise ProtocolError("TENANT_NOT_ALLOWED")
                previous = await session.get(IntegrationPeerResult, p["request_event_id"])
                revision = int(p["result_revision"])
                if previous and previous.revision == revision and previous.digest != digest(p):
                    raise ProtocolError("EVENT_CONFLICT")
                latest = previous is None or previous.revision < revision
                if latest:
                    if previous is None:
                        previous = IntegrationPeerResult(
                            event_id=p["request_event_id"],
                            connection_key=self.connection_key,
                            revision=revision,
                            digest=digest(p),
                            payload=p,
                        )
                    else:
                        previous.revision, previous.digest, previous.payload = revision, digest(p), p
                    session.add(previous)
                if latest and source.event_type == "sync.snapshot.completed" and source.payload["domain"] == "CATALOG":
                    sid = key(self.connection_key, source.tenant_id, source.payload["snapshot_id"])
                    snapshot = await session.get(IntegrationSnapshot, sid)
                    if snapshot:
                        snapshot.status = (
                            "APPLIED"
                            if p["status"] == "APPLIED"
                            else "REJECTED"
                            if p["status"] == "REJECTED"
                            else "SENT"
                        )
                        session.add(snapshot)
                # The full receipt remains in the Inbox; no reply is generated.
            elif kind == "sync.snapshot.requested":
                if p["domain"] != "CATALOG":
                    raise ProtocolError("SNAPSHOT_INVALID")
                if managed:
                    await self.emit_catalog_snapshot(session, state, event)
            elif kind == "sync.snapshot.started":
                await self.start_snapshot(session, event)
            elif kind == "sync.snapshot.page":
                await self.stage_snapshot_page(session, event)
            elif kind == "sync.snapshot.completed":
                await self.finish_snapshot(
                    session, state, event, managed=managed, mapping_references=mapping_references or {}
                )
            else:
                raise ProtocolError("INVALID_EVENT")
            if not managed and kind in {"sync.snapshot.requested", "sync.snapshot.completed"}:
                outcome = "RECEIVED"
            await self.record_result(session, state, row, event, outcome)
            # RECEIVED is terminal for the shadow copy, not an endless task loop.
            row.status = "SHADOWED" if outcome == "RECEIVED" else "APPLIED"
            session.add(row)
