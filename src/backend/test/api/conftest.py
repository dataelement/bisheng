import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.fixture
def report_cache(monkeypatch):
    from bisheng.api.services import report_template

    entries = {}
    lock = asyncio.Lock()
    redis = SimpleNamespace(
        async_connection=SimpleNamespace(lock=Mock(return_value=lock)),
        aget=AsyncMock(side_effect=entries.get),
        aset=AsyncMock(side_effect=lambda key, value, ttl: entries.update({key: value})),
    )
    monkeypatch.setattr(report_template, "get_redis_client", AsyncMock(return_value=redis))
    return entries
