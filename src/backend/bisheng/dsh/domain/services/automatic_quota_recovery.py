"""Rebuild missing Redis ledgers from committed SQL and surviving request snapshots."""

import asyncio
import json
import re
from concurrent.futures import TimeoutError
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from loguru import logger
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.dsh.domain.schemas.usage import (
    ToolUsageEvent,
    UsageEvent,
    parse_stream_usage_event,
    parse_usage_event_json,
)
from bisheng.dsh.domain.services.profile import profile_scope
from bisheng.dsh.infrastructure.quota_redis import QuotaRejected
from bisheng.dsh.infrastructure.recovery_index import INVENTORY_SCRIPT, read_recovery_inventory
from bisheng.dsh.infrastructure.usage_work import with_usage_schedule


class AutomaticQuotaRecovery:
    def __init__(self, quota, repository_scope, *, billing_timezone: str, background: bool = False):
        self.quota, self.repository_scope = quota, repository_scope
        self.billing_timezone = billing_timezone
        scripts = Path(__file__).parents[2] / "infrastructure/lua"
        self.script = INVENTORY_SCRIPT + (scripts / "automatic_recovery.lua").read_text()
        self.check_script = INVENTORY_SCRIPT + (scripts / "quota_health.lua").read_text()
        self.claim_script = (scripts / "claim_quota_recovery.lua").read_text()
        self.background = background
        self.work = quota.prefix + ":recovery_work"
        self.jobs = quota.prefix + ":recovery_jobs"
        self.partitions = quota.prefix + ":recovery_partitions"

    async def _check(self, base: str, month: str | None, owner: str = "", head: int = 0):
        return await self.quota.redis.eval(
            self.check_script,
            5,
            base + ":gate",
            base + ":automatic_recovery",
            self.work,
            self.jobs,
            self.partitions,
            base,
            month or "",
            self.quota.topology.run_id or "",
            owner,
            "background" if self.background else "sync",
            str(head),
        )

    async def healthy(self, base: str, month: str | None) -> bool:
        return (await self._check(base, month))[0] == "READY"

    async def ensure(self, tenant_id: int, user_id: int, month: str | None = None, *, receipt_head: int | None = None):
        if tenant_id != get_current_tenant_id() or min(tenant_id, user_id) < 1:
            raise ValueError("Recovery requires the trusted tenant/user scope")
        if month is not None and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month) is None:
            raise ValueError("Invalid recovery month")
        base = f"{self.quota.prefix}:{{{tenant_id}:{user_id}}}"
        owner = uuid4().hex
        try:
            if receipt_head is None:
                receipt_head = await asyncio.to_thread(self._head, user_id) if self.background else 0
        except SQLAlchemyError as error:
            raise QuotaRejected("quota_receipts_unavailable") from error
        try:
            async with self.quota.topology.lock:
                await self.quota.topology.check()
                state = await self._check(base, month, owner, receipt_head)
        except (RedisError, RuntimeError) as error:
            self.quota.topology.close()
            raise QuotaRejected("quota_unavailable") from error
        if state[0] == "READY":
            return
        if state[0] in {"RECOVER", "QUEUED"}:
            logger.bind(tenant_id=tenant_id, user_id=user_id, recovery_reason=state[1]).debug(
                "DSH quota ledger needs recovery"
            )
        if state[0] == "QUEUED":
            raise QuotaRejected("recovery_in_progress")
        if state[0] != "RECOVER":
            raise QuotaRejected(state[1])
        await self._recover(tenant_id, user_id, [month] if month else [], owner)

    async def dispatch(self, *, max_users=4) -> int:
        redis = self.quota.redis
        recovered = 0
        for _ in range(max_users):
            owner = uuid4().hex
            async with self.quota.topology.lock:
                await self.quota.topology.check()
                claim = await redis.eval(self.claim_script, 2, self.work, self.jobs, owner)
            if not claim:
                break
            base, job, requested_months = claim
            partition = re.fullmatch(re.escape(self.quota.prefix) + r":\{([1-9][0-9]*):([1-9][0-9]*)\}", base)
            if partition is None:
                raise ValueError("Invalid recovery job partition")
            tenant_id, user_id = map(int, partition.groups())
            with profile_scope(tenant_id):
                try:
                    await self._recover(tenant_id, user_id, requested_months, owner, job=job)
                    recovered += 1
                except Exception as error:
                    logger.exception("DSH quota recovery failed tenant={} user={}", tenant_id, user_id)
                    if isinstance(error, QuotaRejected) and error.reason == "quota_receipts_pending":
                        await redis.eval(
                            "if redis.call('HGET',KEYS[1],ARGV[1])==ARGV[2] then "
                            "local t=redis.call('TIME'); "
                            "return redis.call('ZADD',KEYS[2],tonumber(t[1])*1000+250,ARGV[1]) end return 0",
                            2,
                            self.jobs,
                            self.work,
                            base,
                            job,
                        )
        return recovered

    async def _recover(self, tenant_id: int, user_id: int, requested_months: list[str], owner: str, *, job=""):
        redis = self.quota.redis
        base = f"{self.quota.prefix}:{{{tenant_id}:{user_id}}}"
        lease = base + ":automatic_recovery"

        async def apply(command, keys=(), arguments=()):
            script = self.script
            if command == "events":
                script = with_usage_schedule(script, stream_key=3)
                keys = (*keys, self.quota.prefix + ":projection_work")
            result = await redis.eval(script, len(keys) + 2, lease, base + ":gate", *keys, owner, command, *arguments)
            if result[0] != "OK":
                raise QuotaRejected(result[1])

        try:
            snapshot = await asyncio.to_thread(self._snapshot, user_id)
            await apply("renew")
            events, policy, operations, head = snapshot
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
            request_ids, retained_months = await read_recovery_inventory(
                redis, self.quota.prefix, base, lambda: apply("renew")
            )
            ids = sorted(request_ids)
            for offset in range(0, len(ids), 200):
                batch = ids[offset : offset + 200]
                async with asyncio.timeout(2), redis.pipeline(transaction=False) as pipe:
                    for request_id in batch:
                        pipe.hget(base + ":request:" + request_id, "event")
                    snapshots = await pipe.execute()
                for request_id, raw in zip(batch, snapshots, strict=True):
                    if raw:
                        merge(raw)
                    elif request_id not in inventory:
                        raise QuotaRejected("recovery_request_evidence_missing")
                await apply("renew")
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
            current_month = datetime.now(UTC).astimezone(ZoneInfo(self.billing_timezone)).strftime("%Y-%m")
            months = {value: {} for value in requested_months or [current_month]}
            tool_months = {}
            for event in inventory.values():
                if isinstance(event, ToolUsageEvent):
                    t_totals = tool_months.setdefault(event.usage_month, {})
                    t_key = str(event.tool_id)
                    t_totals[t_key] = t_totals.get(t_key, 0) + event.quota_tokens
                else:
                    totals = months.setdefault(event.usage_month, {})
                    key = str(event.model_id)
                    totals[key] = totals.get(key, 0) + (event.quota_tokens or 0)
            for value in sorted(retained_months):
                for kind, destination in (("models", months), ("tools", tool_months)):
                    totals = destination.setdefault(value, {})
                    for key, count in (await redis.hgetall(f"{base}:{kind}:{value}")).items():
                        if key != "_initialized":
                            totals[key] = max(totals.get(key, 0), int(count))
                previous_total = await redis.hget(f"{base}:month:{value}", "used")
                reconstructed = sum(months[value].values()) + sum(tool_months[value].values())
                if previous_total is not None and int(previous_total) > reconstructed:
                    raise QuotaRejected("recovery_month_evidence_missing")
                await apply("renew")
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
                                        {"billed_tokens": str(event.quota_tokens)}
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
            if self.background:
                loop = asyncio.get_running_loop()
                await asyncio.to_thread(
                    self._publish,
                    user_id,
                    policy,
                    epoch,
                    head,
                    loop,
                    lambda: apply("finish", [self.partitions, self.work, self.jobs], [job, str(head)]),
                )
            else:
                await asyncio.to_thread(self._complete, user_id, policy, epoch)
                await apply("finish", [self.partitions, self.work, self.jobs], [job, str(head)])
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
            head = repository.quota_receipt_head(user_id) if self.background else 0
            return (*repository.automatic_recovery_snapshot(user_id, billing_timezone=self.billing_timezone), head)

    def tool_settlement_proof(self, event: ToolUsageEvent):
        with self.repository_scope() as repository:
            return repository.tool_settlement_proof(event)

    def _head(self, user_id):
        with self.repository_scope() as repository:
            return repository.quota_receipt_head(user_id)

    def _publish(self, user_id, policy, epoch, head, loop, publish):
        with self.repository_scope() as repository:
            repository.complete_recovery(user_id, expected_policy=policy, epoch=epoch)
            if repository.quota_receipt_head(user_id, lock=True) != head:
                raise QuotaRejected("quota_receipts_pending")
            pending = asyncio.run_coroutine_threadsafe(publish(), loop)
            try:
                pending.result(timeout=1)
            except TimeoutError as error:
                pending.cancel()
                raise QuotaRejected("recovery_publish_unconfirmed") from error

    def _complete(self, user_id, policy, epoch):
        with self.repository_scope() as repository:
            repository.complete_recovery(user_id, expected_policy=policy, epoch=epoch)
