"""F054 AC-27 / F010 AC-08: the platform login must receive the full app URL in this tab."""

from __future__ import annotations

import json
import shutil
import subprocess
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.websockets import WebSocketDisconnect

from app_proxy.config import load_config, set_config
from tests.conftest import NAVIGATE_HEADERS, XHR_HEADERS
from tests.fakes import deny_response


@pytest.fixture
def anonymous(proxy_client, fake_backend):
    fake_backend.response = deny_response("login")
    return proxy_client


def _redirect(body: str, target: str, *, storage: bool = False) -> dict:
    """Run the emitted JS with or without tab storage. Node is optional for Python-only environments."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to execute the browser handoff script")
    script = body.split("<script>", 1)[1].split("</script>", 1)[0]
    stub = f"""
    const location = new URL({json.dumps(target)});
    const saved = {{}};
    if ({json.dumps(storage)}) globalThis.sessionStorage = {{setItem: (k, v) => saved[k] = JSON.parse(v)}};
    location.replace = url => console.log(JSON.stringify({{url: String(url), saved}}));
    """
    result = subprocess.run([node, "-e", stub + script], capture_output=True, text=True, check=True, timeout=5)
    return json.loads(result.stdout)


class TestHandoffPage:
    def test_navigation_gets_inline_js_handoff(self, anonymous):
        response = anonymous.get("/apps/foo", headers=NAVIGATE_HEADERS)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        body = response.text
        assert "<script>" in body
        assert "localStorage" not in body and "LOGIN_PATHNAME" not in body
        assert "return_to" in body and "location.replace" in body
        assert 'href="/"' in body

    @pytest.mark.parametrize(
        ("configured", "landing"),
        [("", "/"), ("/admin", "/"), ("/custom/admin/", "/custom/"), ("/custom/admin-login", "/custom/admin-login")],
    )
    def test_login_url_preserves_query_and_fragment(self, anonymous, wired, monkeypatch, configured, landing):
        """AC-08: preserve the fragment that never reaches the proxy, even without storage."""
        monkeypatch.setenv("APP_PROXY_LOGIN_PATH", configured)
        set_config(wired.with_overrides(login_path=load_config().login_path))
        body = anonymous.get("/apps/foo/?a=1", headers=NAVIGATE_HEADERS).text
        assert "/apps/foo/" not in body
        target = "https://site.test:8443/apps/foo/?a=1&next=%2Ffoo%3Fa%3D2&return_to=other#tab?x=1&y=2"
        login = urlsplit(_redirect(body, target)["url"])
        assert (login.scheme, login.netloc, login.path) == ("https", "site.test:8443", landing)
        assert parse_qs(login.query) == {"return_to": [target]}
        assert not login.fragment

    def test_login_override_replaces_stale_targets_without_injecting_markup(self, anonymous, wired):
        path = '/admin-login?lang=en&return_to=old&return_to=old2&title="</script>#form'
        set_config(wired.with_overrides(login_path=path))
        body = anonymous.get("/apps/foo/", headers=NAVIGATE_HEADERS).text
        assert body.count("</script>") == 1
        target = "https://site.test/apps/foo/"
        login = urlsplit(_redirect(body, target)["url"])
        assert login.path == "/admin-login" and login.fragment == "form"
        assert parse_qs(login.query) == {"lang": ["en"], "return_to": [target], "title": ['"</script>']}

    @pytest.mark.parametrize("storage", [True, False])
    def test_external_login_keeps_return_only_in_this_tab(self, anonymous, wired, storage):
        login = "https://idp.test/login?tenant=one"
        set_config(wired.with_overrides(login_path=login))
        body = anonymous.get("/apps/foo/", headers=NAVIGATE_HEADERS).text
        target = "https://site.test/apps/foo/?a=1#details"
        result = _redirect(body, target, storage=storage)
        assert result["url"] == login
        if storage:
            saved = result["saved"]["bisheng:login-return"]
            assert saved["target"] == target and saved["at"] > 0
        else:
            assert not result["saved"]

    def test_handoff_page_is_not_indexable_and_has_no_external_asset(self, anonymous):
        body = anonymous.get("/apps/foo", headers=NAVIGATE_HEADERS).text
        assert "noindex" in body
        assert "//" not in body.replace("http://www.w3.org", "").replace("location.href", "")


class TestNonNavigationSplit:
    @pytest.mark.parametrize(
        ("decision", "status", "code"),
        [
            ("login", 401, 16141),
            ("forbidden", 403, 16142),
            ("stopped", 403, 16143),
            ("not_found", 404, 16144),
            ("not_enabled", 503, 16145),
        ],
    )
    def test_xhr_gets_json_and_real_status(self, logged_in, fake_backend, decision, status, code):
        """An in-app ``fetch()`` that receives an HTML page parses it and dies
        somewhere unrelated. Give it the truth in the shape it expects."""
        fake_backend.response = deny_response(decision)
        response = logged_in.get("/apps/foo/api/data", headers=XHR_HEADERS)

        assert response.status_code == status
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["status_code"] == code
        assert response.json()["decision"] == decision

    def test_accept_html_without_sec_fetch_still_gets_a_page(self, anonymous):
        """Older browsers (and 信创 builds) send no ``Sec-Fetch-*`` at all."""
        response = anonymous.get("/apps/foo", headers={"Accept": "text/html,application/xhtml+xml"})
        assert response.headers["content-type"].startswith("text/html")

    def test_bare_request_is_treated_as_programmatic(self, anonymous):
        """No navigation signal at all → JSON. curl and health probes land here."""
        response = anonymous.get("/apps/foo", headers={"Accept": "*/*"})
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/json")

    def test_sec_fetch_wins_over_accept(self, logged_in, fake_backend):
        """``fetch('/x', {headers:{Accept:'text/html'}})`` is still not a navigation."""
        fake_backend.response = deny_response("forbidden")
        response = logged_in.get(
            "/apps/foo", headers={"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty", "Accept": "text/html"}
        )
        assert response.headers["content-type"].startswith("application/json")


class TestWebSocketRefusal:
    @pytest.mark.parametrize(
        ("decision", "close_code"),
        [("login", 4401), ("forbidden", 4403), ("stopped", 4403), ("not_found", 4404), ("not_enabled", 4503)],
    )
    def test_ws_upgrade_rejected_with_close_code(self, proxy_client, fake_backend, decision, close_code):
        """A refused upgrade must not become an HTML page: the client is a
        WebSocket, and the only thing it can read is a close code."""
        fake_backend.response = deny_response(decision)
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with proxy_client.websocket_connect("/apps/foo/ws"):
                pass
        assert excinfo.value.code == close_code

    def test_ws_refused_with_4501_when_proxying_is_switched_off(self, proxy_client, wired):
        """Allowed, but ``APP_PROXY_WS_PROXY_ENABLED=false`` on this deployment.

        A distinct code so a walkthrough can tell "you may not" from "this
        deployment does not proxy sockets" without reading logs. The proxied
        path itself is ``test_websocket.py``.
        """
        from app_proxy.config import set_config

        set_config(wired.with_overrides(ws_proxy_enabled=False))
        proxy_client.cookies.set("access_token_cookie", "jwt-token-for-tests")
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with proxy_client.websocket_connect("/apps/foo/ws"):
                pass
        assert excinfo.value.code == 4501
