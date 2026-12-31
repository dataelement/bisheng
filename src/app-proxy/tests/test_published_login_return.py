"""Execute the actual browser handoff scripts, without contacting a login provider."""

import json
import shutil
import subprocess

import pytest

from app_proxy.config import set_config
from tests.conftest import NAVIGATE_HEADERS
from tests.fakes import DEFAULT_PREVIEW_SESSION, deny_response

NODE = shutil.which("node")
PATH = "/apps/foo/order/1?tag=a%20b&tag=c%26d#items"
TARGET = "https://portal.test" + PATH


def run_script(page, href, blocked=False):
    if not NODE:
        pytest.skip("Browser handoff execution needs Node.js")
    script = page.text.split("<script>", 1)[1].split("</script>", 1)[0]
    driver = """
const {script, href, blocked} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const location = new URL(href);
const result = {local: {}, session: {}};
location.replace = url => result.target = new URL(url, href).href;
const storage = dest => ({setItem(key,value) {
    if (blocked) throw new Error('Storage unavailable');
    dest[key] = String(value);
}});
const window = {};
window.top = window.parent = window;
require('node:vm').runInNewContext(script, {
  window, location, URL, localStorage: storage(result.local), sessionStorage: storage(result.session)
});
console.log(JSON.stringify(result));
"""
    execution = subprocess.run(
        [NODE, "-e", driver],
        input=json.dumps({"script": script, "href": href, "blocked": blocked}),
        text=True,
        check=True,
        capture_output=True,
        timeout=10,
    )
    return json.loads(execution.stdout)


@pytest.mark.parametrize("blocked", [False, True])
def test_top_level_preserves_full_return_and_legacy_storage(proxy_client, fake_backend, blocked):
    from urllib.parse import parse_qs, urlsplit

    fake_backend.response = deny_response("login")
    top = proxy_client.get(PATH, headers={**NAVIGATE_HEADERS, "X-Bisheng-Workspace-Port": "8443"})
    handoff = run_script(top, "https://portal.test:8443" + PATH, blocked)
    assert handoff["target"] == TARGET
    ordinary = proxy_client.get(PATH, headers=NAVIGATE_HEADERS)
    result = run_script(ordinary, handoff["target"], blocked)
    target = urlsplit(result["target"])
    assert (target.scheme, target.netloc, target.path) == ("https", "portal.test", "/")
    assert parse_qs(target.query) == {"return_to": [TARGET]}
    assert ordinary.headers["cache-control"] == "no-store"
    assert ordinary.headers["referrer-policy"] == "no-referrer"
    if blocked:
        assert not result["session"] and not result["local"]
    else:
        entry = json.loads(result["session"]["bisheng:login-return"])
        assert entry["target"] == TARGET and entry["at"] > 0
        assert result["local"]["LOGIN_PATHNAME"] == TARGET
        assert int(result["local"]["LOGIN_PATHNAME_AT"]) > 0


@pytest.mark.parametrize("destination", ["https://sso.test/sign-in?tenant=A", "/custom/login?tenant=B"])
def test_configured_login_keeps_destination_without_app_query(proxy_client, fake_backend, wired, destination):
    from urllib.parse import urljoin

    set_config(wired.with_overrides(login_path=destination))
    fake_backend.response = deny_response("login")
    page = proxy_client.get(PATH, headers=NAVIGATE_HEADERS)
    result = run_script(page, TARGET)
    assert result["target"] == urljoin(TARGET, destination)
    assert page.headers["referrer-policy"] == "no-referrer"


def test_preview_keeps_legacy_destination(proxy_client, fake_backend):
    fake_backend.preview_response = deny_response("login")
    path = f"/apps/preview/{DEFAULT_PREVIEW_SESSION}/"
    page = proxy_client.get(path, headers=NAVIGATE_HEADERS)
    result = run_script(page, "https://portal.test" + path)
    assert result["target"] == "https://portal.test/admin" and not result["session"]
