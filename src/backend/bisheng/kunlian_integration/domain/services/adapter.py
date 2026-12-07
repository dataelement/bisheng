"""Recoverable transport and business state machine for one registered stream."""

import time

from loguru import logger
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.permission import (
    PermissionCheckFailedError,
    PermissionProjectionFailedError,
    PermissionPublishNotReadyError,
    PermissionServiceUnavailableError,
)
from bisheng.kunlian_integration.domain.repositories.redis_v1 import BACKOFF, retry_delay
from bisheng.kunlian_integration.domain.schemas.protocol import Event, ProtocolError


class BusinessOutcome:
    def __init__(self, status="APPLIED", code="OK", references=None, mapping_references=None):
        self.status, self.code, self.references = status, code, references or {}
        self.mapping_references = mapping_references or {}


class RedisV1Adapter:
    def __init__(self, config, repository, transport, business):
        self.config, self.repository, self.transport, self.business = config, repository, transport, business

    async def ingest_entries(self, entries):
        for stream_id, fields in entries:
            stream_id = stream_id.decode() if isinstance(stream_id, bytes) else stream_id
            # Never put XACK in a finally: SQL failure must keep this pending.
            await self.repository.ingest(
                stream_id,
                fields,
                tenants=set(self.config.tenant_bindings),
                control_tenant=self.config.control_tenant_id,
            )
            await self.transport.ack(stream_id)

    async def recover_pending(self):
        now = int(self.repository.clock())
        state = await self.repository.state()
        if state.reclaim_cursor == "0-0" and now - state.reclaim_at < 30:
            return
        cursor, entries, deleted = await self.transport.recover(state.reclaim_cursor)
        await self.ingest_entries(entries)
        await self.repository.record_reclaim(cursor, deleted)
        if deleted:
            logger.error("Kunlian Redis pending payloads missing count={}", len(deleted))

    async def publish_one(self):
        async with self.repository.publication() as row:
            if row is None:
                return False
            try:
                row.stream_id = await self.transport.publish(row.raw)
            except (RedisError, TimeoutError, OSError) as exc:
                row.attempts += 1
                row.code = "DEPENDENCY_UNAVAILABLE"
                row.status = "FAILED" if row.attempts > len(BACKOFF) else "QUEUED"
                row.retry_at = int(self.repository.clock()) + retry_delay(row.attempts)
                logger.warning("Kunlian Redis publish failed event={} error_type={}", row.event_id, type(exc).__name__)
            else:
                row.status, row.code = "PUBLISHED", "OK"
                row.published_at = int(self.repository.clock())
        return True

    async def process_one(self):
        claimed = await self.repository.claim()
        if claimed is None:
            return False
        iid, fence, raw, plan = claimed
        event = Event.model_validate_json(raw)
        try:
            if event.event_type in {
                "identity.tenant.changed",
                "identity.user.changed",
                "identity.role.changed",
                "identity.member.changed",
                "access.grant.changed",
            }:
                previous, proceed = await self.repository.prepare_object(iid, fence, event)
                if not proceed:
                    return True
                if plan is None:
                    plan = await self.business.prepare(event, previous)
                    if not await self.repository.freeze_plan(iid, fence, plan):
                        return True
                result = await self.business.apply(event, plan)
                await self.repository.finish_object(
                    iid, fence, event, status=result.status, code=result.code, references=result.references
                )
            else:
                await self.process_control(iid, fence, event)
        except ProtocolError as exc:
            if str(exc) in {"DEPENDENCY_UNAVAILABLE", "SEQUENCE_GAP"}:
                await self.repository.fail_attempt(iid, fence, event)
            else:
                await self.repository.reject(iid, fence, event, str(exc))
        except BaseErrorCode as exc:
            if isinstance(
                exc,
                (
                    PermissionCheckFailedError,
                    PermissionProjectionFailedError,
                    PermissionPublishNotReadyError,
                    PermissionServiceUnavailableError,
                ),
            ):
                await self.repository.fail_attempt(iid, fence, event)
            else:
                await self.repository.reject(iid, fence, event, "PERMISSION_DENIED")
        except (SQLAlchemyError, TimeoutError, OSError) as exc:
            logger.warning("Kunlian Redis business retry event={} error_type={}", event.event_id, type(exc).__name__)
            await self.repository.fail_attempt(iid, fence, event)
        except Exception as exc:
            await self.repository.fail_attempt(iid, fence, event, "INTERNAL_ERROR")
            logger.error("Kunlian Redis business failed event={} error_type={}", event.event_id, type(exc).__name__)
            raise ProtocolError("INTERNAL_ERROR") from None
        return True

    async def process_control(self, iid, fence, event):
        managed = self.config.mode == "managed"
        mappings = {}
        if event.event_type == "sync.snapshot.completed" and managed:
            records = await self.repository.snapshot_records(event)
            outcome = await self.business.validate_snapshot(event.tenant_id, records)
            if outcome.status != "APPLIED":
                await self.repository.control_waiting(iid, fence, event, outcome.status, outcome.code)
                return
            mappings = outcome.mapping_references
        await self.repository.process_control(iid, fence, event, managed=managed, mapping_references=mappings)

    async def tick(self):
        await self.repository.initialize()
        await self.recover_pending()
        await self.ingest_entries(await self.transport.read())
        await self.repository.checkpoint(self.config.control_tenant_id)
        await self.repository.replay_candidates()
        started = time.monotonic()
        for _ in range(100):
            if time.monotonic() - started > 10:
                break
            if not await self.publish_one():
                break
        # Slow projection cannot starve transport/checkpoint publication.
        for _ in range(50):
            if time.monotonic() - started > 20 or not await self.process_one():
                break
