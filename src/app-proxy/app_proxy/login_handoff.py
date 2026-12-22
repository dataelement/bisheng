"""Sending an unauthenticated visitor to the login page — and getting them back.

Three separate audiences hit the same refusal and each needs a different shape
(D7, "非导航请求分流"):

* a **navigation** gets HTML — for ``login`` specifically, the handoff page
  below;
* a **programmatic request** (XHR / fetch) gets JSON and the true status code.
  Handing an in-app ``fetch()`` a chunk of HTML with a 200 makes it fail while
  parsing, three layers away from the actual cause;
* a **WebSocket upgrade** gets a close code, because that is the only channel
  its client can read.

Only the browser sees the fragment. It passes the full app URL to the platform
login landing using the return_to contract in packages/api-client/src/loginReturn.ts.
"""

from __future__ import annotations

import html
import json

from starlette.requests import HTTPConnection

from app_proxy.authz import (
    DECISION_FORBIDDEN,
    DECISION_LOGIN,
    DECISION_NOT_ENABLED,
    DECISION_NOT_FOUND,
    DECISION_STOPPED,
    DECISION_UNAVAILABLE,
)
from app_proxy.config import DEFAULT_LOGIN_PATH
from app_proxy.pages import PAGE_DEPLOYING, PAGE_RECOVERING

#: WebSocket close codes in the private 4000–4999 range. These are the contract
#: a hosted app's frontend handles (D6 invariant ③): every one of them means
#: "re-handshake", and the code says whether that will succeed.
#:
#: * ``4001`` — the connection's authorised lifetime ran out (invariant ①).
#:   Reconnect at once; the new handshake gets a fresh lifetime.
#: * ``4401`` / ``4403`` / ``4404`` — the verdict: sign in / not allowed (also
#:   "the app was stopped or your access was revoked" for a connection that was
#:   open, invariant ②) / no such app.
#: * ``4503`` — nothing is answering right now (deploying, recovering, the
#:   platform cannot decide). Reconnect with backoff.
#: * ``4501`` — allowed, but this deployment has ``ws_proxy_enabled`` off.
#:   Deliberately distinct from the refusals so a walkthrough can tell "you may
#:   not" from "sockets are switched off here" without reading logs.
WS_CLOSE_EXPIRED = 4001
WS_CLOSE_NOT_IMPLEMENTED = 4501
WS_CLOSE_CODES = {
    DECISION_LOGIN: 4401,
    DECISION_FORBIDDEN: 4403,
    DECISION_STOPPED: 4403,
    DECISION_NOT_FOUND: 4404,
    DECISION_NOT_ENABLED: 4503,
    DECISION_UNAVAILABLE: 4503,
    PAGE_DEPLOYING: 4503,
    PAGE_RECOVERING: 4503,
}


def is_navigation(connection: HTTPConnection) -> bool:
    """Is this a top-level page load?

    ``Sec-Fetch-*`` is authoritative when present — it is set by the browser and
    cannot be spoofed by page script — and it wins over ``Accept`` because
    ``fetch(url, {headers: {Accept: 'text/html'}})`` is legal and common.
    ``Accept`` is the fallback for browsers that do not send Fetch Metadata
    (which includes the Chromium 108 builds on 信创 desktops).
    """
    mode = connection.headers.get("Sec-Fetch-Mode", "").lower()
    dest = connection.headers.get("Sec-Fetch-Dest", "").lower()
    if mode or dest:
        return mode == "navigate" or dest == "document"
    return "text/html" in connection.headers.get("Accept", "").lower()


def ws_close_code(decision: str) -> int:
    return WS_CLOSE_CODES.get(decision, 4503)


def render_login_handoff(login_path: str = DEFAULT_LOGIN_PATH) -> str:
    """Use this tab's URL and map legacy same-origin /admin paths to the login landing."""
    # A script element ends at a literal </script>, even inside a JS string.
    login_js = json.dumps(login_path).replace("<", r"\u003c")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta name="referrer" content="no-referrer">
<title>正在跳转到登录页</title>
<style>
body {{
  margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
  color: #8f959e; background: #f5f6f8;
  font: 14px/1.7 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
        "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
}}
@media (prefers-color-scheme: dark) {{ body {{ background: #1a1a1a; color: #9a9a9a; }} }}
</style>
</head>
<body>
<p>正在跳转到登录页…</p>
<script>
(function () {{
  const login = new URL({login_js}, location.origin);
  if (login.origin === location.origin) {{
    login.pathname = login.pathname.replace(/\\/admin\\/?$/, '/');
    login.searchParams.set('return_to', location.href);
  }} else {{
    /* Direct SSO skips the platform landing. Keep its fallback here, never in the IdP URL. */
    try {{
      sessionStorage.setItem('bisheng:login-return', JSON.stringify({{target: location.href, at: Date.now()}}));
    }} catch (err) {{ /* Storage may be disabled; still allow login. */ }}
  }}
  location.replace(login.href);
}})();
</script>
<noscript><a href="{html.escape(login_path)}">请点击此处前往登录页</a></noscript>
</body>
</html>
"""
