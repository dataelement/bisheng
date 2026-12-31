"""Same-host 8443 workspace. Only a platform login decision signals renewal."""

import pytest

from tests.conftest import NAVIGATE_HEADERS, XHR_HEADERS
from tests.fakes import DEFAULT_PREVIEW_SESSION, deny_response

GATEWAY = {"X-Bisheng-Workspace-Port": "8443"}
FRAME = {**GATEWAY, **NAVIGATE_HEADERS, "Sec-Fetch-Dest": "iframe"}


@pytest.mark.parametrize("headers", [FRAME, GATEWAY | NAVIGATE_HEADERS, GATEWAY | {"Sec-Fetch-Dest": "iframe"}])
def test_workspace_handoff_targets_only_the_platform(proxy_client, fake_backend, headers):
    fake_backend.response = deny_response("login")
    response = proxy_client.get("/apps/Mini_app-1/path?q=secret", headers=headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "window.parent.postMessage" in response.text
    assert "bisheng:hosted-login" in response.text and "Mini_app-1" in response.text
    assert "window.parent === window" in response.text
    assert "https://" in response.text and "location.hostname" in response.text
    assert "location.pathname + location.search + location.hash" in response.text
    assert "/admin" not in response.text and "secret" not in response.text and "localStorage" not in response.text
    assert "set-cookie" not in response.headers


def test_workspace_fetch_retains_json_and_signals_only_slug(proxy_client, fake_backend):
    fake_backend.response = deny_response("login")
    response = proxy_client.get("/apps/foo/api", headers=GATEWAY | XHR_HEADERS | {"Accept": "text/html"})
    assert response.status_code == 401 and response.json()["status_code"] == 16141
    assert response.headers["cache-control"] == "no-store"
    assert set(response.headers["set-cookie"].lower().split("; ")) == {
        "bs_hosted_renew=foo",
        "max-age=15",
        "path=/",
        "samesite=strict",
        "secure",
    }


@pytest.mark.parametrize(
    ("path", "headers"),
    [
        ("/apps/foo/", {}),
        ("/apps/foo/", {"X-Bisheng-Workspace-Port": "443"}),
        (f"/apps/preview/{DEFAULT_PREVIEW_SESSION}/", GATEWAY),
    ],
)
def test_normal_login_unchanged(proxy_client, fake_backend, path, headers):
    fake_backend.response = fake_backend.preview_response = deny_response("login")
    page = proxy_client.get(path, headers=headers | NAVIGATE_HEADERS)
    assert "LOGIN_PATHNAME" in page.text and "bisheng:hosted-login" not in page.text
    fetch = proxy_client.get(path, headers=headers | XHR_HEADERS)
    assert fetch.status_code == 401 and "set-cookie" not in fetch.headers


@pytest.mark.parametrize("decision", ["forbidden", "unavailable"])
def test_platform_non_login_does_not_signal(logged_in, fake_backend, decision):
    fake_backend.response = deny_response(decision)
    for headers in [FRAME, GATEWAY | XHR_HEADERS]:
        response = logged_in.get("/apps/foo/", headers=headers)
        assert "bisheng:hosted-login" not in response.text and "set-cookie" not in response.headers


@pytest.mark.parametrize("code", [401, 403, 503])
def test_business_error_cannot_signal_or_overwrite_credentials(logged_in, echo_upstream, code):
    echo_upstream.status_code = code
    echo_upstream.response_headers = [
        (b"Set-Cookie", name + b"=bad; Path=/")
        for name in [
            b"platform_access_x",
            b"platform_refresh_x",
            b"platform_session_hint",
            b"access_token_cookie",
            b"bisheng_app_session_x",
            b"bs_hosted_renew",
        ]
    ]
    logged_in.cookies.set("bs_hosted_renew", "foo")
    response = logged_in.get("/apps/foo/", headers=FRAME)
    assert response.status_code == code
    assert "set-cookie" not in response.headers and "bisheng:hosted-login" not in response.text
    headers = {k.lower(): v for k, v in echo_upstream.requests[-1]["headers"]}
    assert "cookie" not in headers and "x-bisheng-workspace-port" not in headers
    echo_upstream.response_headers = []
    logged_in.get("/apps/foo/", headers=FRAME)
    assert "cookie" not in {k.lower() for k, _ in echo_upstream.requests[-1]["headers"]}


def test_business_cookies_stay_separate_and_scoped(logged_in, echo_upstream):
    echo_upstream.response_headers = [
        (b"Set-Cookie", b"sid=a=b; Path=/; Domain=.test; HttpOnly; Secure"),
        (b"set-cookie", b"lang=zh; Expires=Wed, 21 Oct 2037 07:28:00 GMT; SameSite=Lax"),
        (b"set-cookie", b"page=1; Path=/apps/foo/private; path = /apps/bar"),
    ]
    response = logged_in.get("/apps/foo/", headers=FRAME)
    assert response.headers.get_list("set-cookie") == [
        "sid=a=b; HttpOnly; Secure; Path=/apps/foo/",
        "lang=zh; Expires=Wed, 21 Oct 2037 07:28:00 GMT; SameSite=Lax; Path=/apps/foo/",
        "page=1; Path=/apps/foo/",
    ]


def test_invalid_slug_cannot_reach_the_handoff(proxy_client, fake_backend):
    fake_backend.response = deny_response("login")
    response = proxy_client.get("/apps/foo%0A/", headers=GATEWAY | XHR_HEADERS)
    assert response.status_code == 404 and "set-cookie" not in response.headers
    assert not fake_backend.calls


def test_gateway_marker_must_be_unambiguous(proxy_client, fake_backend):
    fake_backend.response = deny_response("login")
    response = proxy_client.get("/apps/foo/", headers=[*GATEWAY.items(), *GATEWAY.items(), *XHR_HEADERS.items()])
    assert response.status_code == 401 and "set-cookie" not in response.headers


def test_narrower_path_and_unmarked_business_cookie_unchanged(logged_in, echo_upstream):
    echo_upstream.response_headers = [
        (b"Set-Cookie", b"sid=123; Path=/apps/foo/private"),
        (b"Set-Cookie", b"bs_hosted_renew=foo; Path=/"),
    ]
    for headers in [NAVIGATE_HEADERS, FRAME]:
        response = logged_in.get("/apps/foo/", headers=headers)
        assert response.headers.get_list("set-cookie") == ["sid=123; Path=/apps/foo/private"]


def test_nested_document_signals_only_with_fetch_hint(proxy_client, fake_backend):
    fake_backend.response = deny_response("login")
    frame = proxy_client.get("/apps/foo/subframe", headers=FRAME)
    api = proxy_client.get("/apps/foo/data", headers=GATEWAY | XHR_HEADERS)
    nested, direct = frame.text.split("window.parent !== window.top", 1)[1].split("} else {", 1)
    assert f"document.cookie = '{api.headers['set-cookie']}'" in nested
    assert "刷新" in nested and "postMessage" not in nested and "location.replace" not in nested
    assert "window.parent.postMessage" in direct and "document.cookie" not in direct
    assert "window.top.postMessage" not in frame.text


@pytest.mark.parametrize("decision", ["forbidden", "stopped", "not_found"])
@pytest.mark.parametrize(("language", "square"), [("zh-CN", "广场"), ("en", "square"), ("ja", "広場")])
def test_refused_workspace_documents_leave_return_to_the_shell(logged_in, fake_backend, decision, language, square):
    fake_backend.response = deny_response(decision)
    frame = logged_in.get("/apps/foo/", headers=FRAME | {"Accept-Language": language})
    assert frame.status_code == 200
    assert "<a " not in frame.text and square not in frame.text.lower()
    ordinary = logged_in.get("/apps/foo/", headers=NAVIGATE_HEADERS | {"Accept-Language": language})
    assert 'href="/workspace/apps/explore"' in ordinary.text
