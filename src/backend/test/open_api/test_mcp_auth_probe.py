"""Auth-only probes use real ASGI/IAM/employee policies, never an MCP tool."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from starlette.responses import JSONResponse

from bisheng.common.errcode.open_api import QwenworkSsoTokenInvalidError
from bisheng.open_api.domain.context import get_current_open_api_principal
from bisheng.open_api.domain.services.qwenwork_exchange_service import QwenworkExchangeService
from bisheng.permission.application.identity import get_current_permission_actor
from test.open_api import test_dual_mcp as dual

managed = dual.managed
employees = dual.employees
sso = dual.sso
PROBE = "X-Bisheng-MCP-Auth-Probe"
RESULT = "X-Bisheng-MCP-Auth-Result"
AUTH = {**dual.AUTH, PROBE: "sso-v1"}


def assert_empty(response, status, result):
    assert response.status_code == status
    assert response.content == b""
    assert response.headers[RESULT] == result
    assert response.headers["cache-control"] == "no-store"
    assert not response.headers.get("set-cookie")


def watch_business(client, monkeypatch, *, status=200, result_header=False):
    calls = []

    async def business(scope, receive, send):
        calls.append(True)
        headers = {RESULT: "sso-invalid-v1"} if result_header else {}
        await JSONResponse({"business": True}, status_code=status, headers=headers)(scope, receive, send)

    monkeypatch.setattr(client._transport.app, "app", business)
    return calls


async def test_probe_valid_empty_204_no_business_audit_or_credential_issue(managed, sso, monkeypatch):
    issue = AsyncMock(side_effect=AssertionError("probe must not issue a credential"))
    monkeypatch.setattr(dual.PersonalTokenService, "issue", issue)
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert_empty(response, 204, "sso-valid-v1")
        assert sso.calls == 1 and not calls and not audits
        issue.assert_not_awaited()
        assert get_current_open_api_principal() is None
        assert get_current_permission_actor() is None


async def test_only_explicit_iam_401_is_empty_invalid_401(managed, sso, monkeypatch):
    sso.answers[dual.SSO_TOKEN] = (401, {"error": "expired"})
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert_empty(response, 401, "sso-invalid-v1")
        assert sso.calls == 1 and not calls and not audits


@pytest.mark.parametrize("status", [403, 429, 500, 503])
async def test_ambiguous_iam_refusal_or_fault_has_no_fallback_result(status, managed, sso, monkeypatch):
    sso.answers[dual.SSO_TOKEN] = (status, {})
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert response.status_code == 503
        assert RESULT not in response.headers and response.headers["cache-control"] == "no-store"
        assert dual.SSO_TOKEN not in response.text
        assert not calls and not audits


async def test_iam_timeout_is_not_invalid_auth(managed, monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    monkeypatch.setattr(
        QwenworkExchangeService,
        "_http_client",
        staticmethod(lambda seconds: httpx.AsyncClient(transport=httpx.MockTransport(timeout), timeout=seconds)),
    )
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert response.status_code == 503 and RESULT not in response.headers
        assert not calls and not audits


@pytest.mark.parametrize("body,expected", [({"sub": "E3003"}, 403), ({"sub": "unknown"}, 403), ({}, 503)])
async def test_account_or_unknown_identity_refusal_is_not_fallback(body, expected, managed, sso, monkeypatch):
    sso.answers[dual.SSO_TOKEN] = (200, body)
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert response.status_code == expected and RESULT not in response.headers
        assert not calls and not audits


async def test_policy_disabled_is_not_invalid_sso(managed, monkeypatch):
    from bisheng.common.services.config_service import settings

    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        monkeypatch.setattr(settings.open_api, "pat_enabled", False)
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert response.status_code == 403 and RESULT not in response.headers
        assert not calls and not audits


@pytest.mark.parametrize(
    "headers,body",
    [
        ([*AUTH.items(), (PROBE, "sso-v1")], b""),
        ({**AUTH, PROBE: "unknown"}, b""),
        ({**AUTH, PROBE: ""}, b""),
        ({**AUTH, "Authorization": "Bearer synthetic"}, b""),
        ({**AUTH, "X-On-Behalf-Of": "1"}, b""),
        ({**AUTH, "X-End-User": "synthetic"}, b""),
        ({**AUTH, RESULT: "sso-invalid-v1"}, b""),
        ({**AUTH, "X-Bisheng-Scope-Limit": "unknown"}, b""),
        ({PROBE: "sso-v1", "X-Bisheng-Scope-Limit": "knowledge:read"}, b""),
        ([*AUTH.items(), (dual.HEADER.lower(), dual.SSO_TOKEN)], b""),
        ({**AUTH, "Content-Length": "1"}, b"x"),
        (AUTH, b'{"jsonrpc":"2.0","method":"tools/call"}'),
    ],
)
async def test_malformed_control_or_body_never_authenticates_or_calls_business(
    headers, body, managed, sso, monkeypatch
):
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=headers, content=body)
        assert response.status_code >= 400 and RESULT not in response.headers
        assert response.headers["cache-control"] == "no-store"
        assert not calls and not audits and sso.calls == 0


async def test_probe_never_reuses_old_negative_identity_cache(managed, sso, monkeypatch):
    sso.answers[dual.SSO_TOKEN] = (403, {})
    with pytest.raises(QwenworkSsoTokenInvalidError):
        await QwenworkExchangeService.verify_sso_token(dual.SSO_TOKEN)
    sso.answers[dual.SSO_TOKEN] = (200, {"sub": "E1001"})
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert_empty(response, 204, "sso-valid-v1")
        assert sso.calls == 2 and not calls and not audits


async def test_successful_probe_is_not_a_reusable_business_authorization(managed, sso, monkeypatch):
    async with managed() as (client, _, _):
        calls = watch_business(client, monkeypatch)
        assert_empty(await client.post(dual.MCP_PATH, headers=AUTH, content=b""), 204, "sso-valid-v1")
        sso.answers[dual.SSO_TOKEN] = (401, {})
        response = await client.post(dual.MCP_PATH, headers=dual.AUTH, json=dual.LIST)
        assert response.status_code == 401 and RESULT not in response.headers
        assert sso.calls == 2 and not calls


@pytest.mark.parametrize("status", [401, 403, 503])
async def test_normal_business_refusal_never_carries_probe_result(status, managed, monkeypatch):
    async with managed() as (client, _, _):
        calls = watch_business(client, monkeypatch, status=status, result_header=True)
        response = await client.post(dual.MCP_PATH, headers=dual.AUTH, json=dual.LIST)
        assert response.status_code == status and RESULT not in response.headers
        assert calls == [True]


async def test_normal_single_sso_keeps_legacy_iam_403_semantics(managed, sso, monkeypatch):
    sso.answers[dual.SSO_TOKEN] = (403, {})
    async with managed() as (client, _, _):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=dual.AUTH, json=dual.LIST)
        assert response.status_code == 401 and RESULT not in response.headers and not calls


async def test_policy_error_named_token_invalid_is_not_auth_stage_fallback(managed, monkeypatch):
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        monkeypatch.setattr(
            dual.TenantSettingService, "get_policy", AsyncMock(side_effect=QwenworkSsoTokenInvalidError())
        )
        response = await client.post(dual.MCP_PATH, headers=AUTH, content=b"")
        assert response.status_code == 401 and RESULT not in response.headers
        assert not calls and not audits


@pytest.mark.parametrize(
    "extra",
    [
        [("Content-Length", "0"), ("Content-Length", "0")],
        [("Transfer-Encoding", "chunked")],
        [("Trailer", "x-synthetic")],
    ],
)
async def test_probe_http_framing_controls_do_not_reach_iam(extra, managed, sso, monkeypatch):
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers=[*AUTH.items(), *extra], content=b"")
        assert response.status_code >= 400 and RESULT not in response.headers
        assert not calls and not audits and sso.calls == 0


@pytest.mark.parametrize(
    "method,path",
    [("GET", dual.MCP_PATH), ("POST", dual.MCP_PATH + "/other"), ("POST", dual.MCP_PATH + "?synthetic=1")],
)
async def test_probe_fixed_post_path(method, path, managed, sso, monkeypatch):
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.request(method, path, headers=AUTH, content=b"")
        assert response.status_code >= 400 and RESULT not in response.headers
        assert not calls and not audits and sso.calls == 0


async def test_response_control_header_on_business_request_cannot_reach_app(managed, sso, monkeypatch):
    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers={**dual.AUTH, RESULT: "sso-valid-v1"}, json=dual.LIST)
        assert response.status_code >= 400 and RESULT not in response.headers
        assert not calls and not audits and sso.calls == 0


@pytest.mark.parametrize("chunks,expected,reads", [(3, 204, 4), (4, 401, 4)])
async def test_actual_asgi_empty_stream_has_four_frame_bound(chunks, expected, reads, managed, sso, monkeypatch):
    class EmptyStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(chunks):
                yield b""

    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        app = client._transport.app
        frames = []

        async def traced(scope, receive, send):
            assert b"transfer-encoding" not in {key.lower() for key, _ in scope["headers"]}

            async def recorded():
                frame = await receive()
                frames.append((len(frame.get("body", b"")), frame.get("more_body", False)))
                return frame

            await app(scope, recorded, send)

        client._transport.app = traced
        response = await client.post(dual.MCP_PATH, headers={**AUTH, "Content-Length": "0"}, content=EmptyStream())
        assert response.status_code == expected
        assert len(frames) == reads and all(length == 0 for length, _ in frames)
        if expected == 204:
            assert_empty(response, 204, "sso-valid-v1")
            assert frames[-1] == (0, False) and sso.calls == 1
        else:
            assert RESULT not in response.headers and sso.calls == 0
        assert not calls and not audits


async def test_actual_slow_empty_stream_shares_one_second_deadline(managed, sso, monkeypatch):
    class SlowEmptyStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(2):
                await asyncio.sleep(0.6)
                yield b""

    async with managed() as (client, _, audits):
        calls = watch_business(client, monkeypatch)
        response = await client.post(dual.MCP_PATH, headers={**AUTH, "Content-Length": "0"}, content=SlowEmptyStream())
        assert response.status_code == 503 and RESULT not in response.headers
        assert not calls and not audits and sso.calls == 0
