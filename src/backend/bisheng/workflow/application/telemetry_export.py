"""Existing application-created feed, preserving each source row's tenant."""

from datetime import datetime

from bisheng.database.models.flow import FlowDao


def created_apps_sync(start_time: datetime, end_time: datetime, *, page: int = 1, page_size: int = 1000) -> list[dict]:
    return FlowDao.get_all_app_by_time_range_sync(start_time, end_time, page, page_size)
