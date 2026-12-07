"""Raw OAuth introspection for integration_execution, separate from native grants."""

import asyncio
from base64 import b64encode
from urllib.parse import quote_plus

import httpx
from pydantic import ValidationError

from bisheng.kunlian_integration.domain.schemas.protocol import ExecutionActive, ProtocolError, parse_json
from bisheng.workflow.domain.clients.kunlian_resources import (
    ResponseTooLargeError,
    build_async_client,
    resolve_oidc_introspect_url,
    send_bounded,
)


async def introspect_execution(token, credentials, *, timeout=2, transport=None):
    if not isinstance(token, str) or not 1 <= len(token) <= 4096 or token != token.strip():
        raise ProtocolError("PERMISSION_DENIED")
    material = f"{quote_plus(credentials.client_id)}:{quote_plus(credentials.client_secret.get_secret_value())}"
    headers = {"Authorization": "Basic " + b64encode(material.encode()).decode(), "Accept": "application/json"}
    try:
        async with build_async_client(timeout=timeout, transport=transport) as client:
            async with asyncio.timeout(timeout):
                request = client.build_request(
                    "POST",
                    resolve_oidc_introspect_url(credentials.oidc_token_url),
                    headers=headers,
                    data={"token": token},
                )
                response, raw = await send_bounded(client, request, max_bytes=64 * 1024)
    except (httpx.TransportError, TimeoutError, ResponseTooLargeError):
        raise ProtocolError("DEPENDENCY_UNAVAILABLE") from None
    if response.status_code != 200:
        raise ProtocolError("DEPENDENCY_UNAVAILABLE" if response.status_code >= 500 else "PERMISSION_DENIED")
    try:
        # Native OAuth JSON only: no data envelope or permissive active coercion.
        return ExecutionActive.model_validate(parse_json(raw))
    except (ValidationError, ProtocolError, ValueError):
        raise ProtocolError("PERMISSION_DENIED") from None
