from bisheng.core.context import BaseContextManager
from bisheng.core.context.base import T
from bisheng.core.external.http_client.client import AsyncHttpClient


class HttpClientManager(BaseContextManager[AsyncHttpClient]):
    """HTTP Client Manager

    Inherited From BaseContextManagerProvided by HTTP Client lifecycle management
    Supports lazy loading and caching
    """

    name = "http_client"

    def __init__(self, *, name: str | None = None, trust_env: bool = False):
        super().__init__(name=name)
        self._trust_env = trust_env

    async def _async_initialize(self) -> AsyncHttpClient:
        """Async Initialization HTTP Client"""
        http_client = AsyncHttpClient(trust_env=self._trust_env)
        await http_client.get_aiohttp_client()
        return http_client

    def _sync_initialize(self) -> T:
        pass

    async def _async_cleanup(self) -> None:
        """Asynchronous Cleanup HTTP Client"""
        if self._instance:
            await self._instance.close_aiohttp_client()

    def _sync_cleanup(self) -> None:
        """Synchronous Cleanup HTTP Client"""
        pass


async def get_http_client(*, trust_env: bool = False) -> AsyncHttpClient:
    """Get the cached HTTP client for the requested proxy behavior."""
    from bisheng.core.context.manager import app_context

    name = "http_client_trust_env" if trust_env else HttpClientManager.name
    try:
        app_context.get_context(name)
    except KeyError:
        app_context.register_context(HttpClientManager(name=name, trust_env=trust_env))
    return await app_context.async_get_instance(name)
