"""Dedicated Redis ledger; no ordinary cache, TTL, reservation, or automatic replay."""

import asyncio
import hashlib
import json
from datetime import UTC
from pathlib import Path
from time import monotonic

from loguru import logger
from redis.asyncio import ConnectionPool, Redis
from redis.exceptions import RedisError

from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.dsh.domain.schemas.usage import ToolUsageEvent, UsageEvent
from bisheng.dsh.infrastructure.quota_topology import QuotaTopology
from bisheng.dsh.infrastructure.usage_work import with_usage_schedule


class QuotaRejected(RuntimeError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class QuotaRedis:
    def __init__(
        self,
        redis: Redis,
        topology: QuotaTopology,
        *,
        prefix: str = "dsh_quota",
        memory_budget_bytes: int = 536870912,
        memory_headroom_bytes: int = 67108864,
        backlog_high_watermark: int = 10000,
        backlog_stop_seconds: int = 30,
    ):
        if any(c in prefix for c in "{}"):
            raise ValueError("Prefix may not override the user hash tag")
        if (
            not 0 <= memory_headroom_bytes < memory_budget_bytes
            or min(backlog_high_watermark, backlog_stop_seconds) < 1
        ):
            raise ValueError("Quota storage requires finite positive capacity and backlog bounds")
        self.redis, self.topology, self.prefix = redis, topology, prefix
        self.recovery = None
        self.memory_budget_bytes, self.memory_headroom_bytes = memory_budget_bytes, memory_headroom_bytes
        self.backlog_high_watermark, self.backlog_stop_seconds = backlog_high_watermark, backlog_stop_seconds

    async def prepare(self, tenant_id, user_id, month=None, *, receipt_head=None):
        if self.recovery is None:
            return
        deadline = monotonic() + 1
        while True:
            try:
                await self.recovery.ensure(tenant_id, user_id, month, receipt_head=receipt_head)
                return
            except QuotaRejected as error:
                remaining = deadline - monotonic()
                if error.reason != "recovery_in_progress" or remaining <= 0:
                    raise
                await asyncio.sleep(min(0.05, remaining))

    async def ledger_epoch(self, tenant_id, user_id):
        if not getattr(self.topology, "automatic", False):
            return self.topology.epoch
        epoch = await self.redis.hget(f"{self.prefix}:{{{tenant_id}:{user_id}}}:gate", "epoch")
        if epoch is None:
            raise QuotaRejected("missing_user_ledger")
        return int(epoch)

    def pressure_args(self):
        return list(
            map(
                str,
                (
                    0 if getattr(self.topology, "shared", False) is True else self.memory_budget_bytes,
                    self.memory_headroom_bytes,
                    self.backlog_high_watermark,
                    self.backlog_stop_seconds * 1000,
                ),
            )
        )

    def script(self, name):
        folder = Path(__file__).parent / "lua"
        common = (folder / "pressure.lua").read_text() if name in {"admit.lua", "read_usage.lua"} else ""
        return common + (folder / name).read_text()

    def keys(self, event: UsageEvent):
        base = f"{self.prefix}:{{{event.tenant_id}:{event.user_id}}}"
        return [
            f"{base}:gate",
            f"{base}:month:{event.usage_month}",
            f"{base}:models:{event.usage_month}",
            f"{base}:blocks",
            f"{base}:request:{event.request_id}",
            f"{base}:events",
        ]

    async def _execute(self, script: str, event: UsageEvent, args: list[str]):
        async with self.topology.lock:
            try:
                await self.topology.check()
                if (
                    script == "admit.lua"
                    and not getattr(self.topology, "automatic", False)
                    and event.quota_epoch != self.topology.epoch
                ):
                    raise QuotaRejected("event_epoch_mismatch")
                source = self.script(script)
                keys = self.keys(event)
                base = keys[0].removesuffix(":gate")
                keys.append(base + ":running")
                keys.append(base + ":unknown_usage")
                if script == "admit.lua":
                    keys.append(f"{base}:tools:{event.usage_month}")
                keys.append(self.prefix + ":projection_work")
                source = with_usage_schedule(source, stream_key=6, request_key=5)
                result = await self.redis.eval(source, len(keys), *keys, *args)
            except QuotaRejected:
                raise
            except (RedisError, RuntimeError) as exc:
                self.topology.close()
                raise QuotaRejected("quota_unavailable") from exc
        if result[0] == "DENY":
            if script == "admit.lua" and result[1] in {
                "capacity_backpressure",
                "capacity_unknown",
                "projection_backpressure",
            }:
                logger.bind(
                    event="dsh_quota_backpressure", reason=result[1], tenant_id=event.tenant_id, user_id=event.user_id
                ).warning("DSH quota admission paused")
            raise QuotaRejected(result[1])
        if script == "admit.lua" and result[0] == "EXISTS":
            raise QuotaRejected("request_already_started")
        return UsageEvent.model_validate_json(result[1])

    async def check_and_start(
        self,
        event: UsageEvent,
        *,
        monthly_token_limit: int | None = None,
        mode: str = "",
        receipt_head: int | None = None,
    ) -> UsageEvent:
        """Admit one model request.

        ``mode``: ``""`` checks and writes; ``"probe"`` runs every check but writes
        nothing (task-mode round start); ``"unmetered"`` writes but skips the
        monthly-limit comparison (calls inside an already-checked round).
        """
        if mode not in {"", "probe", "unmetered"}:
            raise ValueError("Unknown admission mode")
        event = UsageEvent.model_validate(event.model_dump())
        if event.status != "RUNNING" or event.event_version != 1:
            raise ValueError("Admission requires a new server-owned running event")
        if monthly_token_limit is not None and (
            type(monthly_token_limit) is not int or not 0 <= monthly_token_limit <= 9223372036854775807
        ):
            raise ValueError("Effective monthly token limit must be a nonnegative int64")
        await self.prepare(event.tenant_id, event.user_id, event.usage_month, receipt_head=receipt_head)
        if monthly_token_limit is not None and getattr(self.topology, "automatic", False):
            event = event.model_copy(update={"quota_epoch": await self.ledger_epoch(event.tenant_id, event.user_id)})
        return await self._execute(
            "admit.lua",
            event,
            [
                str(event.quota_epoch),
                str(event.policy_version),
                str(event.model_id),
                event.model_dump_json(),
                event.usage_month,
                self._identity(event),
                *self.pressure_args(),
                event.request_id,
                str(int(event.started_at.replace(tzinfo=UTC).timestamp() * 1000)),
                "" if monthly_token_limit is None else str(monthly_token_limit),
                mode,
                str(receipt_head or 0),
            ],
        )

    async def get_request(self, event: UsageEvent) -> UsageEvent | None:
        async with self.topology.lock:
            await self.topology.check()
            value = await self.redis.hget(self.keys(event)[4], "event")
            return UsageEvent.model_validate_json(value) if value else None

    async def record_usage(self, event: UsageEvent, expected_version: int) -> UsageEvent:
        event = UsageEvent.model_validate(event.model_dump())
        await self.prepare(event.tenant_id, event.user_id, event.usage_month, receipt_head=0)
        if event.event_version != expected_version + 1 or event.status == "RUNNING":
            raise ValueError("Settlement requires the next event version and a terminal or unknown state")
        try:
            return await self._execute(
                "settle.lua",
                event,
                [
                    str(await self.ledger_epoch(event.tenant_id, event.user_id)),
                    str(expected_version),
                    str(event.event_version),
                    str(event.model_id),
                    event.usage_month,
                    event.status,
                    "" if event.total_tokens is None else str(event.quota_tokens),
                    event.request_id,
                    event.model_dump_json(),
                    event.operation_id or "",
                    event.payload_hash or "",
                    str(event.quota_epoch),
                    self._identity(event),
                    str(event.operation_generation or 0),
                ],
            )
        except QuotaRejected as error:
            # Definite validation/CAS denials did not write; only uncertain storage needs quarantine.
            if error.reason not in {"quota_unavailable", "ledger_write_incomplete"}:
                raise
            try:
                if await self.quarantine_uncertain(event) == "CONFIRMED":
                    return event
            except Exception:
                logger.error("DSH settlement quarantine unavailable request={}", event.request_id)
            raise

    async def quarantine_uncertain(self, terminal: UsageEvent) -> str:
        """A separate connection can only confirm this primary's exact event or close admission."""
        unknown = terminal.model_copy(
            update={
                "status": "USAGE_UNKNOWN",
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
                "usage_source": None,
                "settled_at": None,
                "error_code": "settlement_unconfirmed",
            }
        )
        pool = ConnectionPool(
            connection_class=self.redis.connection_pool.connection_class, **self.redis.connection_pool.connection_kwargs
        )
        control = Redis(connection_pool=pool, single_connection_client=True)
        keys = self.keys(terminal)
        try:
            result = await control.eval(
                with_usage_schedule((Path(__file__).parent / "lua" / "quarantine.lua").read_text(), stream_key=4),
                6,
                keys[0],
                keys[3],
                keys[4],
                keys[5],
                keys[0].removesuffix(":gate") + ":running",
                self.prefix + ":projection_work",
                self.topology.run_id or "",
                terminal.model_dump_json(),
                self._identity(terminal),
                terminal.request_id,
                unknown.model_dump_json(),
                str(terminal.event_version - 1),
                str(terminal.event_version),
            )
            return result[0]
        finally:
            await control.aclose()
            await pool.disconnect()

    @staticmethod
    def _reconciliation_arguments(operation_id: str, generation: int, epoch: int, version: int):
        if (
            not operation_id
            or len(operation_id) > 36
            or any(type(n) is not int for n in [generation, epoch, version])
            or generation < 1
            or epoch < 1
            or version < 0
        ):
            raise ValueError("Invalid reconciliation ownership arguments")

    @staticmethod
    def _identity(event: UsageEvent | ToolUsageEvent) -> str:
        if isinstance(event, ToolUsageEvent):
            data = {
                "event_kind": "tool",
                "request_id": event.request_id,
                "tenant_id": event.tenant_id,
                "user_id": event.user_id,
                "tool_id": event.tool_id,
                "tool_key": event.tool_key,
                "usage_month": event.usage_month,
                "billing_timezone": event.billing_timezone,
                "quota_epoch": event.quota_epoch,
                "billed_tokens": event.billed_tokens,
            }
            started = event.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=UTC)
            data["started_at"] = started.astimezone(UTC).isoformat()
            if event.counts_toward_allowance is not None:
                data["counts_toward_allowance"] = event.counts_toward_allowance
            return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        fields = (
            "request_id",
            "tenant_id",
            "user_id",
            "seat_id",
            "session_id",
            "grant_version",
            "model_id",
            "usage_month",
            "billing_timezone",
            "policy_version",
            "quota_epoch",
            "started_at",
        )
        data = event.model_dump(mode="json", include=set(fields))
        # Preserve hashes of historical 1x events while fencing nondefault rates.
        if event.credit_rate != 100:
            data["credit_rate"] = event.credit_rate
        # F016: fence the frozen prices; absent on historical events, so their hashes are unchanged.
        if event.pricing is not None:
            data["pricing"] = event.pricing.model_dump(mode="json")
        started = event.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        data["started_at"] = started.astimezone(UTC).isoformat()
        if event.counts_toward_allowance is not None:
            data["counts_toward_allowance"] = event.counts_toward_allowance
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    async def claim_reconciliation(self, event: UsageEvent, *, operation_id: str, payload_hash: str, generation: int):
        self._reconciliation_arguments(operation_id, generation, self.topology.epoch, event.event_version)
        if len(payload_hash) != 64:
            raise ValueError("Invalid reconciliation payload digest")
        async with self.topology.lock:
            await self.topology.check()
            keys = self.keys(event)
            result = await self.redis.eval(
                (Path(__file__).parent / "lua" / "claim_reconcile.lua").read_text(),
                2,
                keys[4],
                keys[0],
                operation_id,
                payload_hash,
                str(generation),
                str(self.topology.epoch),
            )
            if result[0] != "OK":
                raise QuotaRejected(result[1])

    async def check_tool_quota(
        self,
        *,
        tenant_id: int,
        user_id: int,
        usage_month: str,
        monthly_token_limit: int | None = None,
        mode: str = "",
        receipt_head: int | None = None,
    ) -> tuple[int, int]:
        import re

        if min(tenant_id, user_id) < 1 or re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", usage_month) is None:
            raise ValueError("Invalid usage dimension")
        await self.prepare(tenant_id, user_id, usage_month, receipt_head=receipt_head)
        base = f"{self.prefix}:{{{tenant_id}:{user_id}}}"
        async with self.topology.lock:
            try:
                await self.topology.check()
                epoch = await self.ledger_epoch(tenant_id, user_id)
                result = await self.redis.eval(
                    self.script("check_tool_quota.lua"),
                    3,
                    base + ":gate",
                    base + ":month:" + usage_month,
                    base + ":blocks",
                    str(epoch),
                    mode,
                    "" if monthly_token_limit is None else str(monthly_token_limit),
                    str(receipt_head or 0),
                )
            except QuotaRejected:
                raise
            except (RedisError, RuntimeError) as exc:
                self.topology.close()
                raise QuotaRejected("quota_unavailable") from exc
        if result[0] != "OK":
            raise QuotaRejected(result[1])
        return int(result[1]), int(result[2])

    async def stage_tool_usage(self, event: ToolUsageEvent) -> None:
        if event.tenant_id != get_current_tenant_id():
            raise ValueError("Tool settlement requires a matching tenant scope")
        base = f"{self.prefix}:{{{event.tenant_id}:{event.user_id}}}"
        async with self.topology.lock:
            await self.topology.check()
            result = await self.redis.eval(
                with_usage_schedule(self.script("stage_tool_usage.lua"), stream_key=2),
                3,
                base + ":tool_settlements",
                base + ":events",
                self.prefix + ":projection_work",
                event.request_id,
                event.model_dump_json(),
            )
        if result[0] != "OK":
            raise QuotaRejected(result[1])

    async def replay_tool_settlements(self, tenant_id: int, user_id: int) -> None:
        if tenant_id != get_current_tenant_id() or user_id < 1:
            raise ValueError("Tool settlement replay requires a matching tenant scope")
        pending = f"{self.prefix}:{{{tenant_id}:{user_id}}}:tool_settlements"
        async with self.topology.lock:
            await self.topology.check()
            # 读取一个有界批次后释放锁。结算时重新检查账本状态。
            batch = []
            async for request_id, payload in self.redis.hscan_iter(pending, count=100):
                batch.append((request_id, payload))
                if len(batch) == 100:
                    break
        for request_id, payload in batch:
            event = ToolUsageEvent.model_validate_json(payload)
            if (event.tenant_id, event.user_id, event.request_id) != (tenant_id, user_id, request_id):
                raise ValueError("Tool settlement does not belong to its queue partition")
            await self.record_tool_usage(event)

    async def record_tool_usage(self, event: ToolUsageEvent) -> ToolUsageEvent:
        await self.prepare(event.tenant_id, event.user_id, event.usage_month, receipt_head=0)
        base = f"{self.prefix}:{{{event.tenant_id}:{event.user_id}}}"
        async with self.topology.lock:
            try:
                await self.topology.check()
                epoch = await self.ledger_epoch(event.tenant_id, event.user_id)
                effective = event if event.quota_epoch == epoch else event.model_copy(update={"quota_epoch": epoch})
                source = with_usage_schedule(self.script("record_tool_usage.lua"), stream_key=5, request_key=4)
                keys = [
                    base + ":gate",
                    base + ":month:" + effective.usage_month,
                    base + ":tools:" + effective.usage_month,
                    base + ":request:" + effective.request_id,
                    base + ":events",
                    base + ":tool_settlements",
                    self.prefix + ":projection_work",
                ]
                # 沿用原计费代次判断幂等。额度策略变更后仍可重放。
                recorded_epoch = await self.redis.hget(keys[3], "epoch")
                identity_event = (
                    effective
                    if recorded_epoch is None
                    else effective.model_copy(update={"quota_epoch": int(recorded_epoch)})
                )
                if recorded_epoch is None and self.recovery is not None and self.recovery.background:
                    try:
                        proof = await asyncio.to_thread(self.recovery.tool_settlement_proof, effective)
                    except ValueError as error:
                        raise QuotaRejected("settlement_conflict") from error
                    if proof is not None:
                        applied = int(await self.redis.hget(keys[0], "applied_sql_seq") or 0)
                        if applied < proof:
                            raise QuotaRejected("quota_receipts_pending")
                        await self.redis.hdel(keys[5], effective.request_id)
                        return effective
                    # A tracked request without a snapshot may have been charged before projection.
                    if await self.redis.hexists(base + ":recovery_inventory", "request:" + effective.request_id):
                        raise QuotaRejected("recovery_request_evidence_missing")
                args = [
                    str(epoch),
                    str(effective.tool_id),
                    str(effective.quota_tokens),
                    effective.model_dump_json(),
                    effective.usage_month,
                    self._identity(identity_event),
                    effective.request_id,
                ]
                result = await self.redis.eval(source, len(keys), *keys, *args)
            except QuotaRejected:
                raise
            except (RedisError, RuntimeError) as exc:
                self.topology.close()
                raise QuotaRejected("quota_unavailable") from exc
        if result[0] != "OK":
            raise QuotaRejected(result[1])
        return effective

    async def read_usage(self, tenant_id: int, user_id: int, usage_month: str) -> dict:
        import re
        from datetime import UTC, datetime

        if min(tenant_id, user_id) < 1 or re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", usage_month) is None:
            raise ValueError("Invalid usage dimension")
        await self.prepare(tenant_id, user_id, usage_month)
        base = f"{self.prefix}:{{{tenant_id}:{user_id}}}"
        async with self.topology.lock:
            try:
                await self.topology.check()
                result = await self.redis.eval(
                    self.script("read_usage.lua"),
                    8,
                    base + ":gate",
                    base + ":month:" + usage_month,
                    base + ":models:" + usage_month,
                    base + ":blocks",
                    base + ":events",
                    base + ":running",
                    base + ":unknown_usage",
                    base + ":tools:" + usage_month,
                    str(await self.ledger_epoch(tenant_id, user_id)),
                    *self.pressure_args(),
                )
            except (RedisError, RuntimeError) as exc:
                self.topology.close()
                raise QuotaRejected("quota_unavailable") from exc
        if result[0] != "OK":
            raise QuotaRejected(result[1])
        used, limit = int(result[1]), int(result[2])
        model_values = result[6]
        models = {
            model_values[i]: int(model_values[i + 1])
            for i in range(0, len(model_values), 2)
            if model_values[i] != "_initialized"
        }
        limit_values = result[8]
        model_limits = {limit_values[i]: int(limit_values[i + 1]) for i in range(0, len(limit_values), 2)}
        return {
            "used": used,
            "limit": limit,
            "remaining": (
                limit - used
                if result[9] == "shared"
                else sum(max(allowed - models.get(model, 0), 0) for model, allowed in model_limits.items())
            ),
            "model_limits": model_limits,
            "source": "live",
            "as_of": datetime.fromtimestamp(int(result[4]) + int(result[5]) / 1000000, UTC),
            "quota_state": result[3],
            "unknown_pending": int(result[7]),
            "models": {
                model_values[i]: int(model_values[i + 1])
                for i in range(0, len(model_values), 2)
                if model_values[i] != "_initialized"
            },
        }
