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


@pytest.mark.parametrize("entry", ["published", "preview", "websocket", "preview_ws"])
def test_authorizing_bearer_is_never_sent_to_an_app(
    proxy_client, fake_backend, fake_manager, echo_upstream, ws_upstream, entry
):
    headers = {"Authorization": "Bearer platform-proof"}
    path = "/apps/foo/"
    if entry.startswith("preview"):
        fake_backend.preview_response = preview_allow_response()
        fake_manager.routes[DEFAULT_PREVIEW_SESSION] = {
            "upstream": DEFAULT_UPSTREAM,
            "version_id": "preview-version",
            "generation": 0,
        }
        path = f"/apps/preview/{DEFAULT_PREVIEW_SESSION}/"
    if entry in {"websocket", "preview_ws"}:
        with proxy_client.websocket_connect(path + "ws", headers=headers) as ws:
            ws.send_text("hello")
            assert ws.receive_text() == "hello"
        sent = ws_upstream.handshakes[-1]["headers"]
    else:
        echo_upstream.response_headers = [
            (b"set-cookie", b"platform_session_hint=wrong; Path=/"),
            (b"set-cookie", b"platform_access_abc=wrong; Path=/"),
            (b"set-cookie", b"platform_refresh_abc=wrong; Path=/"),
            (b"set-cookie", b"access_token_cookie=wrong; Path=/"),
            (b"set-cookie", b"app=good; Path=/"),
        ]
        response = proxy_client.get(path, headers=headers)
        assert response.status_code == 200
        assert response.headers.get_list("set-cookie") == ["app=good; Path=/"]
        sent = echo_upstream.requests[-1]["headers"]
    assert "authorization" not in {name.lower() for name, _ in sent}
    assert fake_backend.calls[0]["access_token"] == "platform-proof"
    if entry.startswith("preview"):
        assert fake_backend.paths[0].endswith("/authorize-preview")


def test_conflict_never_reaches_backend_or_hosted_app(proxy_client, fake_backend, echo_upstream):
    import base64

    from starlette.websockets import WebSocketDisconnect

    header = base64.urlsafe_b64encode(b'{"typ":"bisheng-platform-access+jwt"}').decode().rstrip("=")
    proxy_client.cookies.set("platform_session_hint", SID)
    proxy_client.cookies.set(f"platform_access_{SID}", "selected-platform-proof")
    headers = {"Authorization": f"Bearer {header}.e30.proof"}
    assert proxy_client.get("/apps/foo/", headers=headers).status_code == 400
    with pytest.raises(WebSocketDisconnect) as closed, proxy_client.websocket_connect("/apps/foo/ws", headers=headers):
        pytest.fail("conflict reached the upstream")
    assert closed.value.code == 1008
    assert not fake_backend.calls and not echo_upstream.requests


def test_preserve_app_bearer_only_with_independent_cookie_proof(proxy_client, echo_upstream):
    proxy_client.cookies.set("platform_session_hint", SID)
    proxy_client.cookies.set(f"platform_access_{SID}", "selected-platform-proof")
    for proof in ("selected-platform-proof", "app-specific"):
        response = proxy_client.get("/apps/foo/", headers={"Authorization": f"Bearer {proof}"})
        assert response.status_code == 200
        headers = {k.lower(): v for k, v in echo_upstream.requests[-1]["headers"]}
        assert headers.get("authorization") == ("Bearer app-specific" if proof == "app-specific" else None)


def test_pooled_client_never_stores_visitor_cookies(proxy_client, echo_upstream):
    from app_proxy.proxy import get_upstream_client

    proxy_client.cookies.set("platform_session_hint", SID)
    proxy_client.cookies.set(f"platform_access_{SID}", "selected-platform-proof")
    for index in range(3):
        cookie = f"visitor_{index}=one; Path=/"
        echo_upstream.response_headers = [(b"set-cookie", cookie.encode()), (b"set-cookie", b"platform_access_x=two")]
        response = proxy_client.get("/apps/foo/")
        assert response.headers.get_list("set-cookie") == [cookie]
        assert not get_upstream_client().cookies


def test_wrong_preview_binding_cannot_use_the_published_route(proxy_client, fake_backend, echo_upstream):
    fake_backend.preview_response = preview_allow_response(session="another-session")
    proxy_client.cookies.set("platform_session_hint", SID)
    proxy_client.cookies.set(f"platform_access_{SID}", "selected-platform-proof")
    proxy_client.get(f"/apps/preview/{DEFAULT_PREVIEW_SESSION}/", headers=NAVIGATE_HEADERS)
    assert not echo_upstream.requests
