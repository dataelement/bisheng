"""Platform cookie selection must agree with login and never leak to hosted apps."""

import pytest
from starlette.requests import HTTPConnection

from app_proxy.authz import extract_access_token
from tests.conftest import NAVIGATE_HEADERS
from tests.fakes import DEFAULT_PREVIEW_SESSION, DEFAULT_UPSTREAM, preview_allow_response

SID = "a" * 32
OTHER_SID = "b" * 32


@pytest.mark.parametrize("entry", ["published", "preview", "websocket"])
def test_selected_platform_session_reaches_authorizer_without_leaking_cookies(
    proxy_client, fake_backend, fake_manager, echo_upstream, ws_upstream, entry
):
    proxy_client.cookies.set("platform_session_hint", SID)
    proxy_client.cookies.set(f"platform_access_{SID}", "selected-platform-proof")
    proxy_client.cookies.set(f"platform_access_{OTHER_SID}", "other-platform-proof")
    proxy_client.cookies.set(f"platform_refresh_{SID}", "refresh-proof")
    proxy_client.cookies.set("access_token_cookie", "stale-legacy-proof")
    proxy_client.cookies.set("theme", "dark")
    if entry == "websocket":
        with proxy_client.websocket_connect("/apps/foo/ws") as ws:
            ws.send_text("ping")
            assert ws.receive_text() == "ping"
        headers = {k.lower(): v for k, v in ws_upstream.handshakes[-1]["headers"]}
        assert headers["cookie"] == "theme=dark"
    else:
        path = "/apps/foo/"
        if entry == "preview":
            fake_backend.preview_response = preview_allow_response()
            fake_manager.routes[DEFAULT_PREVIEW_SESSION] = {
                "upstream": DEFAULT_UPSTREAM,
                "version_id": "preview-version",
                "generation": 0,
            }
            path = f"/apps/preview/{DEFAULT_PREVIEW_SESSION}/"
        response = proxy_client.get(path, headers=NAVIGATE_HEADERS)
        assert response.status_code == 200
        assert "正在跳转到登录页" not in response.text
        headers = {k.lower(): v for k, v in echo_upstream.requests[-1]["headers"]}
        assert headers["cookie"] == "theme=dark"
    assert fake_backend.calls[0]["access_token"] == "selected-platform-proof"


@pytest.mark.parametrize("hint", [SID, "invalid-selector"])
def test_selected_session_never_falls_back_to_legacy_or_another_session(hint):
    request = HTTPConnection(
        {
            "type": "http",
            "path_params": {"slug": "foo"},
            "headers": [
                (
                    b"cookie",
                    (
                        f"platform_session_hint={hint}; platform_access_{OTHER_SID}=other-proof; "
                        "access_token_cookie=stale-legacy-proof"
                    ).encode(),
                )
            ],
        }
    )
    assert extract_access_token(request) is None


def test_retired_app_scoped_cookie_does_not_override_platform_session():
    request = HTTPConnection(
        {
            "type": "http",
            "path_params": {"slug": "foo"},
            "headers": [
                (
                    b"cookie",
                    (
                        f"platform_session_hint={SID}; platform_access_{SID}=browser-proof; "
                        "bisheng_app_session_foo=app-scoped-proof"
                    ).encode(),
                )
            ],
        }
    )
    assert extract_access_token(request) == "browser-proof"
