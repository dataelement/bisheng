"""Authorized detail projection with ordinary T+1 paging, not a snapshot ledger."""

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
from bisheng.common.errcode.telemetry import (
    UsageDependencyUnavailableError,
    UsageInvalidQueryError,
    UsageQueryBudgetExceededError,
    UsageScopeDeniedError,
)
from bisheng.common.schemas.api import resp_200
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.repositories.submission_details import (
    DOC_KEY,
    canonical_identity,
    validate_source,
)
from bisheng.telemetry_search.domain.schemas.submission_details import (
    SubmissionDetail,
    SubmissionDetailsPage,
    SubmissionDetailsQuery,
    SubmissionSync,
)
from bisheng.telemetry_search.domain.schemas.usage_analytics import (
    ACTIVITY_INDEX,
    DAY_MS,
    STAT_ZONE,
    epoch_ms,
    timestamp_text,
)


class SubmissionDetailsService:
    def __init__(self, repository, sync_results_loader, *, now=None, max_response_bytes=2 * 1024 * 1024):
        self.repository = repository
        self.sync_results_loader = sync_results_loader
        self.now = now or (lambda: datetime.now(UTC))
        self.max_response_bytes = max_response_bytes

    @staticmethod
    def _context(scope, reader, query):
        filters = {
            "start": query.start_ms,
            "end": query.end_ms,
            "users": query.user_ids,
            "submission": query.submission_id,
            "limit": query.limit,
        }
        digest = hashlib.sha256(
            json.dumps(filters, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        return f"dsh-submissions:v1|tenant={scope.tenant_id}|actor={reader}|filters={digest}"

    @staticmethod
    def _position(query, context, now_ms):
        if query.cursor is None:
            return now_ms, None
        try:
            key = decode_cursor(query.cursor, expected_key_len=3, expected_context=context)
            issued, at, identifier = key
            if (
                type(issued) is not int
                or not 0 <= issued <= now_ms + 300000
                or now_ms - issued >= DAY_MS
                or type(at) is not int
                or not query.start_ms <= at < query.end_ms
                or not isinstance(identifier, str)
                or DOC_KEY.fullmatch(identifier) is None
                or encode_cursor(key, context=context) != query.cursor
            ):
                raise ValueError("Invalid submission cursor")
            return issued, [at, identifier]
        except (CursorDecodeError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            # Never include the encoded cursor or producer values in the error.
            raise UsageInvalidQueryError() from None

    @staticmethod
    def _detail(scope, query, row):
        try:
            at, _key = validate_source(scope, query, row)
            day = datetime.fromtimestamp(at // 1000, UTC).astimezone(STAT_ZONE).date().isoformat()
            if row["stat_date"] != day:
                raise ValueError("Submission date disagrees with its acceptance time")
            user = canonical_identity(row["user_id"])
            return SubmissionDetail(
                submission_id=row["submission_id"],
                tenant_id=scope.tenant_id,
                user_id=str(user),
                user_name=row.get("user_name") or str(user),
                accepted_at_ms=at,
                accepted_at=timestamp_text(at),
                agent_session_id=row["agent_session_id"],
                root_session_id=row.get("root_session_id"),
                query_text=row["query_text"],
                has_attachment=row["has_attachment"],
                user_department_infos=row.get("user_department_infos") or [],
                org_basis=row["org_basis"],
                stat_date=day,
                processed_at_ms=row["processed_at_ms"],
            )
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            raise UsageDependencyUnavailableError() from None

    async def _sync_info(self, scope, query):
        start_day = datetime.fromtimestamp(query.start_ms // 1000, UTC).astimezone(STAT_ZONE).date()
        end_day = datetime.fromtimestamp((query.end_ms - 1) // 1000, UTC).astimezone(STAT_ZONE).date() + timedelta(
            days=1
        )
        values = await self.sync_results_loader(scope.tenant_id, ACTIVITY_INDEX, start_day, end_day)
        complete, stamps = True, []
        day = start_day
        while day < end_day:
            value = values.get(day.isoformat()) if isinstance(values, Mapping) else None
            if not isinstance(value, Mapping) or (
                value.get("tenant_id") != scope.tenant_id
                or value.get("index_name") != ACTIVITY_INDEX
                or value.get("stat_date") != day.isoformat()
            ):
                complete = False
                day += timedelta(days=1)
                continue
            if value.get("outcome") == "failed":
                raise UsageDependencyUnavailableError()
            midnight = datetime(day.year, day.month, day.day, tzinfo=STAT_ZONE)
            a, b = max(query.start_ms, epoch_ms(midnight)), min(query.end_ms, epoch_ms(midnight + timedelta(days=1)))
            completed = value.get("completed_at")
            if (
                value.get("outcome") != "success"
                or type(completed) is not int
                or completed < 0
                or type(value.get("range_start")) is not int
                or value["range_start"] > a
                or type(value.get("range_end")) is not int
                or value["range_end"] < b
                or value.get("source_partial_reasons")
            ):
                complete = False
            else:
                try:
                    timestamp_text(completed)
                except (ValueError, OverflowError):
                    complete = False
                else:
                    stamps.append(completed)
            day += timedelta(days=1)
        return SubmissionSync(
            status="success" if complete else "unknown",
            data_through=timestamp_text(query.end_ms) if complete else None,
            last_sync_at=timestamp_text(max(stamps)) if stamps else None,
        )

    @staticmethod
    def _response_size(page):
        envelope = resp_200(data=page).model_dump(mode="json")
        return len(json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())

    async def query(
        self, scope: TelemetryReadScope, reader_user_id: int, query: SubmissionDetailsQuery
    ) -> SubmissionDetailsPage:
        if type(reader_user_id) is not int or not 0 < reader_user_id <= 2**63 - 1:
            raise UsageScopeDeniedError()
        context = self._context(scope, reader_user_id, query)
        issued, after = self._position(query, context, epoch_ms(self.now()))
        sync = await self._sync_info(scope, query)
        facts = await self.repository.page(scope, query, after=after)

        def response(items, more, cursor):
            return SubmissionDetailsPage(
                data=items,
                total=facts.total,
                has_more=more,
                next_cursor=cursor,
                start_at=timestamp_text(query.start_ms),
                end_at=timestamp_text(query.end_ms),
                sync=sync,
            )

        result = response([], False, None)
        if self._response_size(result) > self.max_response_bytes:
            raise UsageQueryBudgetExceededError()
        items = []
        for index, row in enumerate(facts.rows[: query.limit]):
            item = self._detail(scope, query, row)
            more = index + 1 < len(facts.rows)
            cursor = encode_cursor([issued, row["event_time_ms"], row["doc_key"]], context=context) if more else None
            candidate = response([*items, item], more, cursor)
            if self._response_size(candidate) > self.max_response_bytes:
                if not items:
                    raise UsageQueryBudgetExceededError()
                break
            items.append(item)
            result = candidate
        return result
