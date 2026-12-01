"""Expiring ordinary task results, not business checkpoints or read barriers."""

from datetime import date, timedelta

from loguru import logger
from redis.exceptions import RedisError

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.cache.redis_manager import get_redis_client, get_redis_client_sync
from bisheng.telemetry.domain.mid_table.client_usage import USAGE_TABLE_NAMES

RESULT_TTL_SECONDS = 400 * 86_400


def _key(tenant_id: int, index_name: str, day: date) -> str:
    TelemetryReadScope(tenant_id)
    if index_name not in USAGE_TABLE_NAMES or type(day) is not date:
        raise ValueError("Unsupported sync-result scope")
    # All dates for one table/tenant share a Redis Cluster hash slot.
    return f"telemetry:client_usage:sync:{{{tenant_id}:{index_name}}}:{day.isoformat()}"


class SyncResultsRepository:
    def __init__(self, client=None):
        self.client = client

    def record(
        self,
        tenant_id: int,
        index_name: str,
        day: date,
        *,
        completed_at: int,
        range_start: int,
        range_end: int,
        outcome: str,
        source_partial_reasons=(),
        record_count: int = 0,
    ) -> bool:
        if outcome not in {"success", "failed"}:
            raise ValueError("Unsupported task outcome")
        key = _key(tenant_id, index_name, day)
        value = {
            "tenant_id": tenant_id,
            "index_name": index_name,
            "stat_date": day.isoformat(),
            "completed_at": completed_at,
            "range_start": range_start,
            "range_end": range_end,
            "outcome": outcome,
            "source_partial_reasons": sorted(set(source_partial_reasons)),
            "record_count": record_count,
        }
        try:
            client = self.client if self.client is not None else get_redis_client_sync()
            client.set(key, value, expiration=RESULT_TTL_SECONDS)
            return True
        except (RedisError, OSError, TimeoutError, RuntimeError, ValueError, TypeError):
            # This optional timestamp never changes the already-produced facts
            # or blocks a user's business operation. Missing metadata is unknown.
            logger.opt(exception=True).warning(
                "usage sync-result write unavailable tenant={} index={} day={}", tenant_id, index_name, day
            )
            return False

    async def aread(self, tenant_id: int, index_name: str, start_date: date, end_date: date) -> dict:
        if type(start_date) is not date or type(end_date) is not date or start_date >= end_date:
            raise ValueError("Sync-result range requires ordered dates")
        days = []
        current = start_date
        while current < end_date:
            days.append(current)
            current += timedelta(days=1)
        keys = [_key(tenant_id, index_name, day) for day in days]
        result = {day.isoformat(): None for day in days}
        try:
            client = self.client if self.client is not None else await get_redis_client()
            values = await client.amget(keys)
            # RedisClient.amget drops misses. Re-associate authenticated values
            # by their own date, never by zip position.
            for value in values or []:
                if (
                    isinstance(value, dict)
                    and value.get("tenant_id") == tenant_id
                    and value.get("index_name") == index_name
                    and value.get("stat_date") in result
                    and value.get("outcome") in {"success", "failed"}
                ):
                    result[value["stat_date"]] = value
        except (RedisError, OSError, TimeoutError, RuntimeError, ValueError, TypeError):
            logger.opt(exception=True).warning(
                "usage sync-result read unavailable tenant={} index={}", tenant_id, index_name
            )
        return result


async def get_sync_results(tenant_id: int, index_name: str, start_date: date, end_date: date) -> dict:
    return await SyncResultsRepository().aread(tenant_id, index_name, start_date, end_date)
