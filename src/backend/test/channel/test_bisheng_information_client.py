from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from bisheng.common.errcode.channel import BishengInformationServiceError
from bisheng.core.config.settings import IntelligenceCenterConf
from bisheng.core.context.manager import ApplicationContextManager
from bisheng.core.external.bisheng_information_client.bisheng_information_manager import get_bisheng_information_client
from bisheng.core.external.bisheng_information_client.client import BishengInformationClient
from bisheng.core.external.http_client.http_client_manager import get_http_client


async def test_information_client_uses_a_separate_session_that_trusts_environment(monkeypatch):
    context = ApplicationContextManager()
    monkeypatch.setattr("bisheng.core.context.manager.app_context", context)

    try:
        information = await get_bisheng_information_client()
        information_session = await information.http_client.get_aiohttp_client()
        default_session = await (await get_http_client()).get_aiohttp_client()

        assert information_session.trust_env
        assert not default_session.trust_env
        assert (await get_bisheng_information_client()).http_client is information.http_client
    finally:
        await context.get_registry().async_close_all()

    assert information_session.closed
    assert default_session.closed


async def test_subscribe_failure_emits_collectable_error_log_and_reraises():
    http_client = SimpleNamespace(
        post=AsyncMock(return_value=SimpleNamespace(status_code=503, body={"message": "unavailable"}))
    )
    client = BishengInformationClient(
        http_client=http_client,
        get_conf=lambda: IntelligenceCenterConf(base_url="http://information.test", api_key="secret"),
    )

    with patch("bisheng.core.external.bisheng_information_client.client.logger.exception") as log_exception:
        with pytest.raises(BishengInformationServiceError):
            await client.subscribe_information_source(["source-1", "source-2"])

    log_exception.assert_called_once_with(
        "BISHENG_INFORMATION_SUBSCRIPTION_REQUEST_FAILED endpoint={} source_count={}",
        "http://information.test/information/subscribe",
        2,
    )
