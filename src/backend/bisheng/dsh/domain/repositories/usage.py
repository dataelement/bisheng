"""Transactional, versioned projection of complete DSH request events."""

import json
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlmodel import Session

from bisheng.core.context.tenant import get_current_tenant_id, strict_tenant_filter
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.dsh.domain.models.model_call import DshModelCall
from bisheng.dsh.domain.models.monthly_usage import DshMonthlyUsage
from bisheng.dsh.domain.models.tool_call import DshToolCall
from bisheng.dsh.domain.models.unified_policy import PersonalLedgerState
from bisheng.dsh.domain.models.user_policy import DshUserPolicy
from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository
from bisheng.dsh.domain.schemas.model_policy import model_configs_payload
from bisheng.dsh.domain.schemas.usage import ToolUsageEvent, UsageEvent


def _pricing_json(value) -> str | None:
    if value is None:
        return None
    data = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


class DshUsageRepository:
    """Caller owns transaction and only acknowledges Stream events after commit."""

    def __init__(self, session: Session):
        self.session = session

    def project_batch(self, events: list[UsageEvent | ToolUsageEvent]) -> int:
        if not self.session.in_transaction():
            raise RuntimeError("Projection requires an explicit transaction")
        if len(events) > 500:
            raise ValueError("Projection batches are bounded to 500 events")
        tenant = get_current_tenant_id()
        merged: dict[str, UsageEvent | ToolUsageEvent] = {}
        for raw in events:
            if isinstance(raw, ToolUsageEvent) or getattr(raw, "event_kind", None) == "tool":
                event: UsageEvent | ToolUsageEvent = ToolUsageEvent.model_validate(raw.model_dump())
            else:
                event = UsageEvent.model_validate(raw.model_dump())
            if event.tenant_id != tenant:
                raise ValueError("Event tenant does not match trusted worker context")
            previous = merged.get(event.request_id)
            if previous is not None and type(previous) is not type(event):
                raise ValueError("Conflicting event kind for one request")
            if previous and previous.event_version == event.event_version and previous != event:
                raise ValueError("Conflicting event payload for one version")
            if previous is None or previous.event_version < event.event_version:
                merged[event.request_id] = event
        changed = 0
        deltas = defaultdict(int)
        quota_deltas = defaultdict(int)
        timezones = {}
        with strict_tenant_filter():
            # Existing policy/member rows serialize first request/month inserts.
            for user_id in sorted({e.user_id for e in merged.values()}):
                policies = list(
                    self.session.scalars(
                        select(DshUserPolicy)
                        .where(DshUserPolicy.user_id == user_id)
                        .order_by(DshUserPolicy.model_id)
                        .with_for_update()
                    )
                )
                policy = next((p for p in policies if p.tenant_id == tenant), None)
                if policy is None:
                    membership = self.session.scalar(
                        select(UserTenant)
                        .where(
                            UserTenant.user_id == user_id,
                            UserTenant.tenant_id == tenant,
                        )
                        .order_by(UserTenant.id)
                        .limit(1)
                        .with_for_update()
                    )
                    if membership is None:
                        # Admitted operator calls and historical usage do not require membership.
                        # The retained tenant serializes these inserts without granting an allowance.
                        retained_tenant = self.session.scalar(
                            select(Tenant).where(Tenant.id == tenant).with_for_update()
                        )
                        if retained_tenant is None:
                            raise ValueError("Projection requires a retained tenant")
            for request_id, event in sorted(merged.items()):
                if isinstance(event, ToolUsageEvent):
                    existing = self.session.scalar(
                        select(DshToolCall).where(DshToolCall.request_id == request_id).with_for_update()
                    )
                    if existing is not None:
                        tool_immutable = (
                            "tenant_id",
                            "user_id",
                            "tool_id",
                            "tool_key",
                            "usage_month",
                            "billed_tokens",
                            "counts_toward_allowance",
                        )
                        if any(getattr(existing, k) != getattr(event, k) for k in tool_immutable):
                            raise ValueError("Tool call ownership and billed amount are immutable")
                        if _pricing_json(existing.pricing_snapshot) != _pricing_json(event.pricing_snapshot):
                            raise ValueError("Tool pricing snapshot is immutable")
                        continue
                    snapshot_data = (
                        event.pricing_snapshot.model_dump(mode="json")
                        if hasattr(event.pricing_snapshot, "model_dump")
                        else event.pricing_snapshot
                    )
                    self.session.add(
                        DshToolCall(
                            request_id=event.request_id,
                            tenant_id=event.tenant_id,
                            user_id=event.user_id,
                            usage_month=event.usage_month,
                            tool_group_id=event.tool_group_id,
                            tool_group_name=event.tool_group_name,
                            tool_id=event.tool_id,
                            tool_key=event.tool_key,
                            engine=event.engine,
                            pricing_snapshot=snapshot_data,
                            billed_tokens=event.billed_tokens,
                            counts_toward_allowance=event.counts_toward_allowance,
                            cost_micro=event.cost_micro,
                            currency=event.currency,
                            result=event.result,
                            source_type=event.source_type,
                            source_id=event.source_id,
                            started_at=event.started_at,
                            ended_at=event.ended_at,
                        )
                    )
                    key = ("TOOL", event.user_id, event.usage_month, event.tool_id)
                    deltas[key] += event.billed_tokens
                    quota_deltas[key] += event.quota_tokens
                    timezones[key] = event.billing_timezone
                    changed += 1
                    continue
                current = self.session.scalar(
                    select(DshModelCall).where(DshModelCall.request_id == request_id).with_for_update()
                )
                if current is not None:
                    immutable = (
                        "tenant_id",
                        "user_id",
                        "model_id",
                        "credit_rate",
                        "usage_month",
                        "seat_id",
                        "session_id",
                        "quota_epoch",
                        "policy_version",
                        "grant_version",
                        "counts_toward_allowance",
                    )
                    if any(getattr(current, k) != getattr(event, k) for k in immutable):
                        raise ValueError("Request identity and admission ownership are immutable")
                    # F016: the frozen prices are immutable too. Compare normalized JSON because the
                    # column round-trips through JSON (a CLOB on DM8), never the Python object.
                    if _pricing_json(current.pricing) != _pricing_json(event.pricing):
                        raise ValueError("Request price snapshot is immutable")
                    if event.event_version == current.event_version:
                        fields = (
                            "input_tokens",
                            "output_tokens",
                            "total_tokens",
                            "cache_read_tokens",
                            "cache_creation_tokens",
                            "status",
                            "usage_source",
                            "provider_request_id",
                            "error_code",
                            "latency_ms",
                        )
                        if any(getattr(current, key) != getattr(event, key) for key in fields):
                            raise ValueError("Conflicting persisted payload for the same event version")
                    if event.event_version <= current.event_version:
                        continue
                    if current.total_tokens is not None:
                        raise ValueError("Reliable settlement is immutable")
                    if current.status == "USAGE_UNKNOWN" and event.status == "RUNNING":
                        raise ValueError("Request state cannot regress")
                payload = event.model_dump(
                    exclude={"billing_timezone", "operation_id", "payload_hash", "operation_generation"}
                )
                payload["billed_tokens"] = event.billed_tokens
                payload["cost_micro"] = event.cost_micro
                payload["currency"] = event.currency
                payload["source_type"] = event.source_type
                payload["source_id"] = event.source_id
                if current is None:
                    current = DshModelCall(**payload)
                    self.session.add(current)
                else:
                    for key, value in payload.items():
                        setattr(current, key, value)
                if event.total_tokens is not None:
                    key = ("MODEL", event.user_id, event.usage_month, event.model_id)
                    deltas[key] += event.billed_tokens
                    quota_deltas[key] += event.quota_tokens
                    timezones[key] = event.billing_timezone
                changed += 1
            for (usage_type, user_id, month, model_id), delta in sorted(deltas.items()):
                rows = list(
                    self.session.scalars(
                        select(DshMonthlyUsage)
                        .where(
                            DshMonthlyUsage.user_id == user_id,
                            DshMonthlyUsage.usage_month == month,
                            DshMonthlyUsage.usage_type == usage_type,
                            DshMonthlyUsage.model_id == model_id,
                        )
                        .with_for_update()
                    )
                )
                row = next((r for r in rows if r.tenant_id == tenant), None)
                if row is None:
                    row = DshMonthlyUsage(
                        tenant_id=tenant,
                        user_id=user_id,
                        usage_month=month,
                        usage_type=usage_type,
                        model_id=model_id,
                        billing_timezone=timezones[(usage_type, user_id, month, model_id)],
                    )
                    self.session.add(row)
                legacy_quota = row.used_tokens if row.quota_used_tokens is None else row.quota_used_tokens
                row.quota_used_tokens = legacy_quota + quota_deltas[(usage_type, user_id, month, model_id)]
                row.used_tokens += delta
                row.version += 1
                row.projected_at = datetime.now(UTC).replace(tzinfo=None)
            self.session.flush()
        return changed

    def unresolved(self, user_id: int) -> list[DshModelCall]:
        with strict_tenant_filter():
            rows = self.session.scalars(
                select(DshModelCall).where(
                    DshModelCall.user_id == user_id, DshModelCall.status.in_(["RUNNING", "USAGE_UNKNOWN"])
                )
            )
            return [row for row in rows if row.tenant_id == get_current_tenant_id()]

    def recovery_snapshot(self, user_id: int, *, billing_timezone: str) -> tuple[list[UsageEvent], dict]:
        """Read all retained state; refuse partial inventories and summaries without supporting calls."""
        import json

        tenant = get_current_tenant_id()
        with strict_tenant_filter():
            policy = UnifiedPolicyRepository(self.session).accounting_policy(user_id, lock=True)
            if policy is None:
                raise ValueError("Recovery requires a current SQL user policy")
            calls = []
            after_id = ""
            while True:
                page = list(
                    self.session.scalars(
                        select(DshModelCall)
                        .where(
                            DshModelCall.tenant_id == tenant,
                            DshModelCall.user_id == user_id,
                            DshModelCall.request_id > after_id,
                        )
                        .order_by(DshModelCall.request_id)
                        .limit(500)
                    )
                )
                if not page:
                    break
                calls.extend(page)
                after_id = page[-1].request_id
            tool_calls = []
            after_tool_id = ""
            while True:
                tpage = list(
                    self.session.scalars(
                        select(DshToolCall)
                        .where(
                            DshToolCall.tenant_id == tenant,
                            DshToolCall.user_id == user_id,
                            DshToolCall.request_id > after_tool_id,
                        )
                        .order_by(DshToolCall.request_id)
                        .limit(500)
                    )
                )
                if not tpage:
                    break
                tool_calls.extend(tpage)
                after_tool_id = tpage[-1].request_id
            totals = [
                row
                for row in self.session.scalars(select(DshMonthlyUsage).where(DshMonthlyUsage.user_id == user_id))
                if row.tenant_id == tenant
            ]
        sql_totals = {(row.usage_month, row.usage_type, row.model_id): row.used_tokens for row in totals}
        calculated = {}
        quota_calculated: dict[tuple, int] = {}
        events: list[UsageEvent | ToolUsageEvent] = []
        for row in calls:
            data = {key: value for key, value in row.model_dump().items() if key in UsageEvent.model_fields}
            data["billing_timezone"] = next(
                (item.billing_timezone for item in totals if item.usage_month == row.usage_month), billing_timezone
            )
            data["operation_id"] = row.reconciliation_operation_id if row.usage_source == "RECONCILED" else None
            event = UsageEvent.model_validate_json(json.dumps(data))
            # Rebuild through the event so F016 price snapshots and pre-F016 multipliers both apply.
            if event.billed_tokens is not None:
                key = (row.usage_month, "MODEL", row.model_id)
                calculated[key] = calculated.get(key, 0) + event.billed_tokens
                quota_calculated[key] = quota_calculated.get(key, 0) + event.quota_tokens
            events.append(event)
        for trow in tool_calls:
            tdata = {key: value for key, value in trow.model_dump().items() if key in ToolUsageEvent.model_fields}
            tdata["billing_timezone"] = next(
                (item.billing_timezone for item in totals if item.usage_month == trow.usage_month), billing_timezone
            )
            tevent = ToolUsageEvent.model_validate_json(json.dumps(tdata))
            key = (trow.usage_month, "TOOL", trow.tool_id)
            calculated[key] = calculated.get(key, 0) + tevent.billed_tokens
            quota_calculated[key] = quota_calculated.get(key, 0) + tevent.quota_tokens
            events.append(tevent)
        sql_quota = {(row.usage_month, row.usage_type, row.model_id): self.quota_used(row) for row in totals}
        if calculated != sql_totals or quota_calculated != sql_quota:
            raise ValueError("SQL summary cannot be reconstructed from retained request evidence")
        return events, policy.recovery_payload()

    def automatic_recovery_snapshot(self, user_id: int, *, billing_timezone: str):
        from bisheng.dsh.domain.models.admin_operation import DshAdminOperation

        events, policy = self.recovery_snapshot(user_id, billing_timezone=billing_timezone)
        pending = {}
        for row in policy["rows"]:
            operation_id = row.get("pending_operation_id")
            if operation_id:
                operation = self.session.get(DshAdminOperation, operation_id)
                if operation is None or operation.tenant_id != get_current_tenant_id() or operation.user_id != user_id:
                    raise ValueError("Pending quota policy operation is unavailable")
                pending[operation_id] = operation.model_dump()
        return events, policy, pending

    def complete_recovery(self, user_id: int, *, expected_policy: dict, epoch: int):
        """Publish the recovered epoch only if policy authority has not changed during IO."""
        current = UnifiedPolicyRepository(self.session).accounting_policy(user_id, lock=True)
        if current is None or current.recovery_payload() != expected_policy:
            raise ValueError("SQL policy changed during controlled recovery")
        if epoch < current.quota_epoch:
            raise ValueError("Recovery cannot move the policy epoch backwards")
        with strict_tenant_filter():
            ledger = self.session.scalar(select(PersonalLedgerState).where(PersonalLedgerState.user_id == user_id))
        if ledger is None:
            ledger = PersonalLedgerState(tenant_id=get_current_tenant_id(), user_id=user_id)
        ledger.quota_epoch = epoch
        self.session.add(ledger)
        self.session.flush()

    @staticmethod
    def quota_used(row: DshMonthlyUsage) -> int:
        return row.used_tokens if row.quota_used_tokens is None else row.quota_used_tokens

    def _ledger_state(self, user_id: int, *, lock=False):
        statement = select(PersonalLedgerState).where(
            PersonalLedgerState.tenant_id == get_current_tenant_id(),
            PersonalLedgerState.user_id == user_id,
        )
        return self.session.scalar(statement.with_for_update() if lock else statement)

    def quota_receipt_head(self, user_id: int, *, lock=False) -> int:
        state = self._ledger_state(user_id, lock=lock)
        return state.quota_receipt_head if state else 0

    def tool_settlement_proof(self, event: ToolUsageEvent):
        with strict_tenant_filter():
            record = self.session.scalar(
                select(DshToolCall).where(
                    DshToolCall.request_id == event.request_id,
                    DshToolCall.tenant_id == event.tenant_id,
                    DshToolCall.user_id == event.user_id,
                )
            )
        if record is None:
            return None
        fields = ("tool_id", "tool_key", "usage_month", "billed_tokens", "counts_toward_allowance", "result")
        if any(getattr(record, field) != getattr(event, field) for field in fields):
            raise ValueError("Tool settlement differs from durable usage")
        if _pricing_json(record.pricing_snapshot) != _pricing_json(event.pricing_snapshot):
            raise ValueError("Tool pricing differs from durable usage")
        return record.quota_receipt_seq or 0

    def persist_quota_receipt(self, event: UsageEvent | ToolUsageEvent) -> None:
        # Projection locks the membership/tenant before the user's quota state.
        if isinstance(event, UsageEvent) and event.total_tokens is not None:
            with strict_tenant_filter():
                current = self.session.get(DshModelCall, event.request_id)
            if (
                current is not None
                and current.tenant_id == event.tenant_id
                and current.user_id == event.user_id
                and current.status == "USAGE_UNKNOWN"
                and current.event_version == event.event_version
            ):
                event = event.model_copy(
                    update={"event_version": current.event_version + 1, "usage_source": "RECONCILED"}
                )
        if not self.project_batch([event]) or not event.quota_tokens:
            return
        state = self._ledger_state(event.user_id, lock=True)
        if state is None:
            state = PersonalLedgerState(tenant_id=event.tenant_id, user_id=event.user_id)
        state.quota_receipt_head += 1
        self.session.add(state)
        model = DshToolCall if isinstance(event, ToolUsageEvent) else DshModelCall
        record = self.session.get(model, event.request_id)
        record.quota_receipt_seq = state.quota_receipt_head
        self.session.flush()

    def unknown_pending(self, user_id: int) -> int:
        with strict_tenant_filter():
            return self.session.scalar(
                select(func.count())
                .select_from(DshModelCall)
                .where(
                    DshModelCall.tenant_id == get_current_tenant_id(),
                    DshModelCall.user_id == user_id,
                    DshModelCall.status == "USAGE_UNKNOWN",
                )
            )

    def persisted_usage(self, user_id: int, usage_month: str) -> dict:
        tenant = get_current_tenant_id()
        with strict_tenant_filter():
            rows = [
                row
                for row in self.session.scalars(
                    select(DshMonthlyUsage).where(
                        DshMonthlyUsage.user_id == user_id, DshMonthlyUsage.usage_month == usage_month
                    )
                )
                if row.tenant_id == tenant
            ]
            policy = UnifiedPolicyRepository(self.session).accounting_policy(user_id)
            unknown_pending = self.unknown_pending(user_id)
        if not rows or policy is None or any(row.projected_at is None for row in rows):
            raise ValueError("No trustworthy persisted usage snapshot exists")
        used = sum(self.quota_used(row) for row in rows)
        model_limits = {str(config.model_id): config.monthly_token_limit for config in policy.model_configs}
        limit = policy.monthly_token_limit
        return {
            "used": used,
            "limit": limit,
            "remaining": limit - used,
            "model_limits": model_limits,
            "source": "sql_estimate",
            "unknown_pending": unknown_pending,
            "as_of": max(row.projected_at for row in rows),
            "quota_state": "unavailable",
            "models": {str(row.model_id): self.quota_used(row) for row in rows if row.usage_type == "MODEL"},
            "tools": {str(row.model_id): self.quota_used(row) for row in rows if row.usage_type == "TOOL"},
        }

    def new_month_proof(self, user_id: int, usage_month: str) -> dict:
        tenant = get_current_tenant_id()
        with strict_tenant_filter():
            calls = [
                row
                for row in self.session.scalars(
                    select(DshModelCall)
                    .where(DshModelCall.user_id == user_id, DshModelCall.usage_month == usage_month)
                    .limit(1)
                )
                if row.tenant_id == tenant
            ]
            tool_calls = [
                row
                for row in self.session.scalars(
                    select(DshToolCall)
                    .where(DshToolCall.user_id == user_id, DshToolCall.usage_month == usage_month)
                    .limit(1)
                )
                if row.tenant_id == tenant
            ]
            totals = [
                row
                for row in self.session.scalars(
                    select(DshMonthlyUsage)
                    .where(DshMonthlyUsage.user_id == user_id, DshMonthlyUsage.usage_month == usage_month)
                    .limit(1)
                )
                if row.tenant_id == tenant
            ]
            policy = UnifiedPolicyRepository(self.session).accounting_policy(user_id)
        if calls or tool_calls or totals or policy is None:
            raise ValueError("Month history is not proven empty")
        return {
            "tenant_id": tenant,
            "user_id": user_id,
            "usage_month": usage_month,
            "history_empty": True,
            "policy_version": policy.version,
            "model_configs": model_configs_payload(policy.model_configs),
        }


async def project_usage_direct(event: UsageEvent | ToolUsageEvent) -> None:
    """Publish only cost and usage for a call explicitly exempt from personal allowance."""
    if event.counts_toward_allowance is not False:
        raise ValueError("Direct SQL usage requires a zero personal deduction")
    await _persist_terminal(event, quota_receipt=False)


async def persist_quota_receipt(event: UsageEvent | ToolUsageEvent) -> None:
    await _persist_terminal(event, quota_receipt=True)


async def _persist_terminal(event: UsageEvent | ToolUsageEvent, *, quota_receipt: bool) -> None:
    import asyncio

    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.core.database import get_sync_db_session

    def _write():
        with tenant_execution_scope(event.tenant_id), get_sync_db_session() as session, session.begin():
            repository = DshUsageRepository(session)
            if quota_receipt:
                repository.persist_quota_receipt(event)
            else:
                repository.project_batch([event])

    await asyncio.to_thread(_write)
