"""Preserve the old platform-global user-created dataset in its Root statistics scope."""

from datetime import datetime

from bisheng.core.context.tenant import DEFAULT_TENANT_ID, strict_tenant_filter, tenant_execution_scope
from bisheng.user.domain.repositories.global_user_telemetry import GlobalUserTelemetryRepository

GLOBAL_USER_STATISTICS_TENANT_ID = DEFAULT_TENANT_ID
GLOBAL_USER_STATISTICS_SCOPE = "global_identities"


def iter_global_user_creations(start: datetime, end: datetime, *, page_size: int = 1000):
    """The global identity dataset is owned by statistics tenant 1, not a member's home tenant.

    This is an explicit legacy dataset contract, not a fallback for unowned
    business events. Business/client activity retains its verified source tenant.
    """
    if start >= end or start.tzinfo is not None or end.tzinfo is not None:
        raise ValueError("Global user creation export requires an ordered naive source time range")
    if type(page_size) is not int or not 1 <= page_size <= 1000:
        raise ValueError("Global user export page size must be between 1 and 1000")
    after = 0
    while True:
        with tenant_execution_scope(GLOBAL_USER_STATISTICS_TENANT_ID), strict_tenant_filter():
            rows = GlobalUserTelemetryRepository.page(start, end, after_id=after, page_size=page_size)
        if not rows:
            return
        for row in rows:
            yield {
                **row,
                "tenant_id": GLOBAL_USER_STATISTICS_TENANT_ID,
                "statistics_scope": GLOBAL_USER_STATISTICS_SCOPE,
            }
        after = rows[-1]["user_id"]
        if len(rows) < page_size:
            return
