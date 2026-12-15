"""Per-call network bounds and metadata-only diagnostics for Desktop models."""

import asyncio
import re
from contextlib import asynccontextmanager
from time import monotonic
from uuid import uuid4

import httpx
from loguru import logger

from bisheng.core.logger import trace_id_var

FIRST_RESPONSE_SECONDS = 240
STREAM_IDLE_SECONDS = 50
HTTP_TIMEOUT = httpx.Timeout(connect=10, write=60, read=240, pool=10)


class UpstreamTransport(httpx.AsyncBaseTransport):
    """Keep the SDK's existing proxy, TLS settings and connection pool."""

    def __init__(self, client):
        self.client = client

    async def handle_async_request(self, request):
        return await self.client.send(request, stream=True)


@asynccontextmanager
async def model_network(execution):
    inner = getattr(getattr(execution, "llm", None), "llm", None)
    root = getattr(inner, "root_async_client", None) if inner is not None else getattr(execution, "client", None)
    # Other providers still receive the outer first-response/idle deadlines.
    if root is None or not hasattr(root, "with_options"):
        yield
        return
    request_id = trace_id_var.get() or str(uuid4())

    async def request_hook(request):
        started = monotonic()
        phases = {}
        logger.info("DSH_MODEL_NETWORK request_id={} phase=request_started state=started", request_id)

        async def trace(event, info):
            phase, _, state = event.rpartition(".")
            if not phase.startswith(("connection.", "http11.", "http2.")) or "receive_response_body" in phase:
                return
            now = monotonic()
            if state == "started":
                phases[phase] = now
            logger.info(
                "DSH_MODEL_NETWORK request_id={} phase={} state={} elapsed_ms={} phase_ms={} exception_type={}",
                request_id,
                phase,
                state,
                round((now - started) * 1000),
                round((now - phases.get(phase, now)) * 1000),
                type(info["exception"]).__name__ if state == "failed" and "exception" in info else "none",
            )

        request.extensions["trace"] = trace
        request.headers["X-Request-ID"] = request_id
        request.headers["X-Client-Request-ID"] = request_id

    async def response_hook(response):
        upstream_id = response.headers.get("x-request-id", "")
        upstream_id = upstream_id if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", upstream_id) else "unavailable"
        logger.info(
            "DSH_MODEL_NETWORK request_id={} phase=response_headers status={} upstream_request_id={}",
            request_id,
            response.status_code,
            upstream_id,
        )

    async with httpx.AsyncClient(
        transport=UpstreamTransport(root._client),
        timeout=HTTP_TIMEOUT,
        event_hooks={"request": [request_hook], "response": [response_hook]},
    ) as client:
        bounded = root.with_options(http_client=client, timeout=HTTP_TIMEOUT, max_retries=0)
        if inner is not None:
            original = execution.llm
            execution.llm = original.model_copy(
                update={
                    "llm": inner.model_copy(
                        update={
                            "root_async_client": bounded,
                            "async_client": bounded.chat.completions,
                        }
                    )
                }
            )
        else:
            execution.client = bounded
        try:
            yield
        finally:
            if inner is not None:
                execution.llm = original
            else:
                execution.client = root


async def invoke_model(execution):
    started = monotonic()
    try:
        async with model_network(execution):
            async with asyncio.timeout(FIRST_RESPONSE_SECONDS):
                return await execution._invoke()
    except TimeoutError:
        logger.warning(
            "DSH_MODEL_NETWORK request_id={} phase=response state=timeout elapsed_ms={}",
            trace_id_var.get(),
            round((monotonic() - started) * 1000),
        )
        raise


async def stream_model(execution):
    async with model_network(execution):
        source = execution._stream()
        first = True
        started = monotonic()
        try:
            while True:
                try:
                    async with asyncio.timeout(FIRST_RESPONSE_SECONDS if first else STREAM_IDLE_SECONDS):
                        item = await anext(source)
                except StopAsyncIteration:
                    break
                if first:
                    logger.info(
                        "DSH_MODEL_NETWORK request_id={} phase=first_event elapsed_ms={}",
                        trace_id_var.get(),
                        round((monotonic() - started) * 1000),
                    )
                    first = False
                yield item
        except TimeoutError:
            logger.warning(
                "DSH_MODEL_NETWORK request_id={} phase={} state=timeout elapsed_ms={}",
                trace_id_var.get(),
                "first_event" if first else "stream_idle",
                round((monotonic() - started) * 1000),
            )
            raise
        finally:
            await source.aclose()
