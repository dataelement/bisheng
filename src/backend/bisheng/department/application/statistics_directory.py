"""Statistics uses the existing authorized current directory, not a history DB."""

from starlette.concurrency import run_in_threadpool

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.department.domain.repositories.statistics_directory import StatisticsDirectoryRepository


def statistics_directory_sync(tenant_id: int) -> dict:
    TelemetryReadScope(tenant_id)
    return StatisticsDirectoryRepository.read(tenant_id)


async def statistics_directory(tenant_id: int) -> dict:
    TelemetryReadScope(tenant_id)
    return await run_in_threadpool(statistics_directory_sync, tenant_id)


def statistics_member_departments_sync(tenant_id: int, user_id: int) -> list[dict]:
    TelemetryReadScope(tenant_id)
    if type(user_id) is not int or user_id < 0:
        raise ValueError("Statistics member identity must be a non-negative integer")
    return StatisticsDirectoryRepository.member_departments(tenant_id, user_id)


async def statistics_member_departments(tenant_id: int, user_id: int) -> list[dict]:
    TelemetryReadScope(tenant_id)
    return await run_in_threadpool(statistics_member_departments_sync, tenant_id, user_id)
