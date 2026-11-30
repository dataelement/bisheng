"""Evaluate the Gateway-owned dashboard grant without changing resource authorization."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

from bisheng.commercial_license.domain.repositories.license_info_repository import LicenseInfoRepository
from bisheng.core.database import get_async_db_session

MAX_AGE = timedelta(minutes=5)


def gateway_dashboard_allowed(row: Any, *, required: bool, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    extra = getattr(row, "extra", None) if row is not None else None
    owned = isinstance(extra, dict) and extra.get("runtime") == "gateway"
    if not owned:
        return not required
    if extra.get("enforced") is not True or row.source_status != "active" or row.checked_at is None:
        return False
    # Use epochs across runtimes; SQL checked_at remains a display field in UTC+08.
    epoch = now.timestamp() if now.tzinfo is not None else now.astimezone().timestamp()
    published = extra.get("published_at")
    if type(published) is not int:
        return False
    age = epoch - published
    if age > MAX_AGE.total_seconds() or age < -timedelta(minutes=1).total_seconds():
        return False
    expiry = extra.get("expires_at")
    if expiry is None:
        return extra.get("source") == "legacy" and extra.get("version") not in {None, "", "trial"}
    if type(expiry) is not int:
        return False
    return epoch < expiry


async def dashboard_grant_active() -> bool:
    required = os.getenv("BISHENG_DASHBOARD_LICENSE_ENFORCED", "false").lower() == "true"
    if not required:
        return True  # Existing installations retain their explicit dashboard_pro contract.
    try:
        async with get_async_db_session() as session:
            row = await LicenseInfoRepository(session).get_by_code("dashboard")
        return gateway_dashboard_allowed(row, required=required)
    except Exception:
        # An unavailable source cannot confirm either historical or new authorization.
        return False
