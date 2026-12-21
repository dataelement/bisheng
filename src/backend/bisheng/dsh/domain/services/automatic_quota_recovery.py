"""Rebuild missing Redis ledgers from committed SQL and surviving request snapshots."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from loguru import logger

from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.dsh.domain.schemas.unified_policy import MAX_TOKEN_LIMIT
from bisheng.dsh.domain.schemas.usage import (
    ToolUsageEvent,
    UsageEvent,
    parse_stream_usage_event,
    parse_usage_event_json,
)
from bisheng.dsh.infrastructure.quota_redis import QuotaRejected
from bisheng.dsh.infrastructure.usage_work import with_usage_schedule


def _valid_counter(value: str | None) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 19
        and value.isascii()
        and value.isdecimal()
        and (value == "0" or value[0] != "0")
        and int(value) <= MAX_TOKEN_LIMIT
    )


class AutomaticQuotaRecovery:
    def __init__(self, quota, repository_scope, *, billing_timezone: str):
        self.quota, self.repository_scope = quota, repository_scope
        self.billing_timezone = billing_timezone
        self.script = (Path(__file__).parents[2] / "infrastructure/lua/automatic_recovery.lua").read_text()

    async def healthy(self, base: str, month: str | None) -> bool:
        redis = self.quota.redis
        gate = await redis.hgetall(base + ":gate")
        if gate and "redis_generation" not in gate:
            await redis.hsetnx(base + ":gate", "redis_generation", self.quota.topology.run_id)
        if gate.get("redis_generation", self.quota.topology.run_id) != self.quota.topology.run_id:
            return False
        if (
            gate.get("state") != "READY"
            or gate.get("policy_revision_schema") != "2"
            or gate.get("quota_limit_schema") != "shared"
            or not _valid_counter(gate.get("limit"))
            or gate.get("write_in_progress") == "1"
            or gate.get("running_index") != "1"
            or int(gate.get("running_count", -1)) != await redis.zcard(base + ":running")
        ):
            return False
        if any(gate.get("limit:" + key[6:]) != gate["limit"] for key in gate if key.startswith("model:")):
            return False
        if any(value.startswith("STORAGE_UNCERTAIN:") for value in await redis.smembers(base + ":blocks")):
            return False
        months = {key[6:] for key in gate if key.startswith("month:")}
        if month:
            months.add(month)
        for value in months:
            # Avoid acquiring three pool connections for one user's health check.
            totals = await redis.hgetall(base + ":month:" + value)
            models = await redis.hgetall(base + ":models:" + value)
            tools = await redis.hgetall(base + ":tools:" + value)
            if not totals or not models or totals.get("epoch") != gate.get("epoch"):
                return False
            if (
                not _valid_counter(totals.get("used"))
                or any(not _valid_counter(val) for key, val in models.items() if key != "_initialized")
                or any(not _valid_counter(val) for key, val in tools.items() if key != "_initialized")
            ):
                return False
            model_sum = sum(int(v) for k, v in models.items() if k != "_initialized")
            tool_sum = sum(int(v) for k, v in tools.items() if k != "_initialized")
            if model_sum + tool_sum != int(totals.get("used", -1)):
                return False
            if any(key[6:] not in models for key in gate if key.startswith("model:")):
                return False
        return True

    async def ensure(self, tenant_id: int, user_id: int, month: str | None = None):
        if tenant_id != get_current_tenant_id() or min(tenant_id, user_id) < 1:
            raise ValueError("Recovery requires the trusted tenant/user scope")
        redis = self.quota.redis
        base = f"{self.quota.prefix}:{{{tenant_id}:{user_id}}}"
        async with self.quota.topology.lock:
            await self.quota.topology.check()
        if await self.healthy(base, month):
            return
        owner = uuid4().hex
        lease = base + ":automatic_recovery"
        if not await redis.set(lease, owner, nx=True, px=30000):
            raise QuotaRejected("recovery_in_progress")

        async def apply(command, keys=(), arguments=()):
            script = self.script
            if command == "events":
                script = with_usage_schedule(script, stream_key=3)
                keys = (*keys, self.quota.prefix + ":projection_work")
            result = await redis.eval(script, len(keys) + 2, lease, base + ":gate", *keys, owner, command, *arguments)
            if result[0] != "OK":
                raise QuotaRejected(result[1])

        try:
            # Another process may have completed recovery before this lease was acquired.
            if await self.healthy(base, month):
                return
            await apply("begin")
            snapshot = await asyncio.to_thread(self._snapshot, user_id)
            await apply("renew")
            events, policy, operations = snapshot
            inventory = {event.request_id: event for event in events}
            sql_only = set(inventory)
            surviving = set()

            def merge(raw, event_kind: str | None = None):
                event = parse_usage_event_json(raw, event_kind=event_kind)
                if (event.tenant_id, event.user_id) != (tenant_id, user_id):
                    raise ValueError("Foreign request in Redis recovery partition")
                surviving.add(event.request_id)
                previous = inventory.get(event.request_id)
                if previous is not None:
                    if isinstance(previous, ToolUsageEvent) or isinstance(event, ToolUsageEvent):
                        if type(previous) is not type(event):
                            raise ValueError("Conflicting event kind during recovery")
                        if event.request_id in sql_only:
                            previous = self.restore_sql_timestamp(previous, event)
                            # SQL 工具明细没有保存 Redis 账本代次。
                            previous = previous.model_copy(update={"quota_epoch": event.quota_epoch})
                            inventory[event.request_id] = previous
                            sql_only.remove(event.request_id)
                        if self.quota._identity(previous) != self.quota._identity(event):
                            raise ValueError("Conflicting request identity during recovery")
                        if previous.event_version > event.event_version:
                            return
                        inventory[event.request_id] = event
                        return
                    if event.request_id in sql_only:
                        previous = self.restore_sql_timestamp(previous, event)
                        inventory[event.request_id] = previous
                        sql_only.remove(event.request_id)
                    if self.quota._identity(previous) != self.quota._identity(event):
                        raise ValueError("Conflicting request identity during recovery")
                    if previous.event_version > event.event_version:
                        return
                    if previous.event_version == event.event_version:
                        fields = (
                            "status",
                            "input_tokens",
                            "output_tokens",
                            "total_tokens",
                            "cache_read_tokens",
                            "cache_creation_tokens",
                        )
                        if any(getattr(previous, field) != getattr(event, field) for field in fields):
                            raise ValueError("Conflicting request version during recovery")
                inventory[event.request_id] = event

            cursor = "-"
            while True:
                page = await redis.xrange(base + ":events", min=cursor, max="+", count=500)
                if not page:
                    break
                for _, fields in page:
                    merge(fields["event"], fields.get("event_kind"))
                cursor = "(" + page[-1][0]
                await apply("renew")
            cursor = 0
            while True:
                cursor, keys = await redis.scan(cursor, match=base + ":request:*", count=100)
                for key in keys:
                    raw = await redis.hget(key, "event")
                    if raw:
                        merge(raw)
                await apply("renew")
                if not cursor:
                    break
            # A SQL-only RUNNING row lost its live request. Preserve its identity, never invent usage.
            for request_id, event in list(inventory.items()):
                if not isinstance(event, ToolUsageEvent) and event.status == "RUNNING" and request_id not in surviving:
                    inventory[request_id] = event.model_copy(
                        update={
                            "status": "USAGE_UNKNOWN",
                            "event_version": event.event_version + 1,
                            "error_code": "redis_ledger_lost",
                        }
                    )
            current_month = month or datetime.now(UTC).astimezone(ZoneInfo(self.billing_timezone)).strftime("%Y-%m")
            months = {current_month: {}}
            tool_months = {}
            for event in inventory.values():
                if isinstance(event, ToolUsageEvent):
                    t_totals = tool_months.setdefault(event.usage_month, {})
                    t_key = str(event.tool_id)
                    t_totals[t_key] = t_totals.get(t_key, 0) + event.billed_tokens
                else:
                    totals = months.setdefault(event.usage_month, {})
                    key = str(event.model_id)
                    totals[key] = totals.get(key, 0) + (event.billed_tokens or 0)
            # Keep intact counters even if their individual Redis request has already been removed.
            cursor = 0
            while True:
                cursor, keys = await redis.scan(cursor, match=base + ":models:*", count=100)
                for key in keys:
                    totals = months.setdefault(key.rsplit(":", 1)[1], {})
                    for model, value in (await redis.hgetall(key)).items():
                        if model != "_initialized":
                            totals[model] = max(totals.get(model, 0), int(value))
                await apply("renew")
                if not cursor:
                    break
            cursor = 0
            while True:
                cursor, keys = await redis.scan(cursor, match=base + ":tools:*", count=100)
                for key in keys:
                    t_totals = tool_months.setdefault(key.rsplit(":", 1)[1], {})
                    for tool_key, value in (await redis.hgetall(key)).items():
                        if tool_key != "_initialized":
                            t_totals[tool_key] = max(t_totals.get(tool_key, 0), int(value))
                await apply("renew")
                if not cursor:
                    break
            epoch = policy["quota_epoch"]
            gate = {
                "policy_revision_schema": "2",
                "quota_limit_schema": "shared",
                "redis_generation": self.quota.topology.run_id,
                "epoch": str(epoch),
                "version": str(policy["version"]),
                "limit": str(policy["shared_token_limit"]),
                "running_index": "1",
                "running_count": "0",
            }
            blocks = []
            for row in policy["rows"]:
                model = str(row["model_id"])
                gate["version:" + model] = str(row["version"])
                direct_version = row.get("direct_version")
                gate["direct_version:" + model] = str(row["version"] if direct_version is None else direct_version)
                if row["enabled"]:
                    gate["model:" + model] = "1"
                    # All visible models spend the same personal allowance.
                    gate["limit:" + model] = gate["limit"]
                operation_id = row.get("pending_operation_id")
                if operation_id:
                    operation = operations[operation_id]
                    gate["operation_id:" + model] = operation_id
                    gate["generation:" + model] = str(operation["lease_generation"])
                    after = operation.get("after_values")
                    if operation.get("committed_at") and after:
                        gate["installed_version:" + model] = str(after["version"])
                        gate["policy_payload:" + model] = json.dumps(
                            [
                                after["version"],
                                {"model_id": row["model_id"], "monthly_token_limit": after["monthly_token_limit"]},
                                bool(after["enabled"]),
                            ],
                            separators=(",", ":"),
                        )
                    blocks.append("POLICY_SYNC:" + model + ":" + operation_id)
            await apply(
                "reset",
                [base + ":running", base + ":unknown_usage", base + ":blocks"],
                [json.dumps(gate), json.dumps(blocks)],
            )
            for value in sorted(set(months) | set(tool_months)):
                totals = months.get(value, {})
                t_totals = tool_months.get(value, {})
                for row in policy["rows"]:
                    totals.setdefault(str(row["model_id"]), 0)
                total = sum(totals.values()) + sum(t_totals.values())
                if (
                    total > 9223372036854775807
                    or any(used < 0 for used in totals.values())
                    or any(used < 0 for used in t_totals.values())
                ):
                    raise ValueError("Invalid recovered token counter")
                await apply(
                    "month",
                    [base + ":month:" + value, base + ":models:" + value, base + ":tools:" + value],
                    [
                        value,
                        str(epoch),
                        str(total),
                        json.dumps({k: str(v) for k, v in totals.items()}),
                        json.dumps({k: str(v) for k, v in t_totals.items()}),
                    ],
                )
            items = list(inventory.values())
            for offset in range(0, len(items), 100):
                batch = items[offset : offset + 100]
                await apply(
                    "events",
                    [
                        base + ":events",
                        base + ":running",
                        base + ":unknown_usage",
                        *[base + ":request:" + event.request_id for event in batch],
                    ],
                    [
                        json.dumps(
                            [
                                {
                                    "id": event.request_id,
                                    "event": event.model_dump_json(),
                                    "event_kind": "tool" if isinstance(event, ToolUsageEvent) else "model",
                                    **(
                                        {"billed_tokens": str(event.billed_tokens)}
                                        if isinstance(event, ToolUsageEvent)
                                        else {}
                                    ),
                                    "version": str(event.event_version),
                                    "status": event.status,
                                    "month": event.usage_month,
                                    "model": str(
                                        event.tool_id if isinstance(event, ToolUsageEvent) else event.model_id
                                    ),
                                    "epoch": str(event.quota_epoch),
                                    "identity": self.quota._identity(event),
                                    "started": str(int(event.started_at.timestamp() * 1000)),
                                }
                                for event in batch
                            ]
                        )
                    ],
                )
            counts, cursor = {}, "-"
            while True:
                page = await redis.xrange(base + ":events", min=cursor, max="+", count=500)
                if not page:
                    break
                for _, fields in page:
                    event = parse_stream_usage_event(fields)
                    counts[event.request_id] = counts.get(event.request_id, 0) + 1
                cursor = "(" + page[-1][0]
                await apply("renew")
            values = list(counts.items())
            for offset in range(0, len(values), 100):
                batch = values[offset : offset + 100]
                await apply(
                    "counts", [base + ":request:" + key for key, _ in batch], [str(count) for _, count in batch]
                )
            await asyncio.to_thread(self._complete, user_id, policy, epoch)
            await apply("finish")
            logger.bind(tenant_id=tenant_id, user_id=user_id, recovered_requests=len(items)).warning(
                "DSH Redis ledger recovered from SQL and surviving Redis records; unpersisted lost usage cannot be reconstructed"
            )
        finally:
            await redis.eval(
                "if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0",
                1,
                lease,
                owner,
            )

    @staticmethod
    def restore_sql_timestamp(saved: UsageEvent, surviving: UsageEvent) -> UsageEvent:
        """Recover subsecond precision lost by SQL DATETIME(0), once per SQL row.

        MySQL rounds fractional seconds by default; truncation mode drops them.
        Redis-to-Redis identity checks retain full precision. All other identity
        fields are checked by the caller after restoring this one timestamp.
        """
        start = surviving.started_at
        truncated = start.replace(microsecond=0)
        rounded = truncated + timedelta(seconds=int(start.microsecond >= 500000))
        if saved.started_at in (truncated, rounded):
            return saved.model_copy(update={"started_at": start})
        return saved

    def _snapshot(self, user_id):
        with self.repository_scope() as repository:
            return repository.automatic_recovery_snapshot(user_id, billing_timezone=self.billing_timezone)

    def _complete(self, user_id, policy, epoch):
        with self.repository_scope() as repository:
            repository.complete_recovery(user_id, expected_policy=policy, epoch=epoch)
