"""What a UI smoke case gets, and how one case runs in a browser (F001 decision 12, AC-42..AC-45).

A case is a sync function ``case(ui: UiContext)`` written with the Playwright sync API. It finds
elements only by ``data-testid`` (``src/frontend/selfcheck-testids.json``), names its data with
``ui.prefix`` and registers a cleanup for everything it creates. It returns ``None`` or a pass
note, and raises ``CaseFailed`` (or any error) to fail.

The framework gives the case:
- ``ui.base_url``: the configured public address when the server reaches it, else the internal
  frontend address; the fallback is written to the run scope for the ops text (AC-44).
- ``ui.page``: a browser page signed in as ``selfcheck_bot``. The session comes from the
  platform session service; nobody types the bot's password, so its lockout counter never moves.
- ``ui.admin_page``: a second page signed in as the super administrator who started the run,
  for the steps the bot may not take. Opening it issues a second session for that admin; when
  the platform allows only one session per account that would sign the admin out, so the case
  is skipped instead.
- ``ui.step(name)``: names the current step; a failure reports it as ``failed_step``.
- On failure: one screenshot of the active page, taken after password and key fields are
  masked (AC-43), stored in the tmp bucket under ``selfcheck_<run_no>/ui/``.

One Chromium at a time (AC-42): the run executes ui checks one by one, and a process-wide lock
also holds back a case whose timed-out predecessor still has its browser open.
"""

import asyncio
import os
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from loguru import logger

from bisheng.selfcheck.domain.registry import Outcome

INTERNAL_URL_ENV = "BISHENG_SELFCHECK_UI_INTERNAL_URL"
# The compose service of the nginx that serves both SPAs and proxies /api.
INTERNAL_URL = "http://frontend:3001"
CLIENT_BASE = "/workspace"
WEB_CLIENT = "bisheng-web"
PROBE_TIMEOUT = 5.0
ACTION_TIMEOUT_MS = 30_000
LOCK_WAIT = 300.0
VIEWPORT = {"width": 1440, "height": 900}
SCREENSHOT_DIR = "ui"
BROWSER_BUSY = f"上一项页面检查等了 {LOCK_WAIT / 60:g} 分钟仍没有结束, 自检浏览器一直被占用, 这一项没有执行"
MULTI_LOGIN_OFF = (
    "平台设置为同一账号只能在一处登录。自检如果以你的身份打开管理后台, 会把你现在的登录挤掉, 所以这一项没有检查"
)
NO_ADMIN = "找不到发起这次自检的管理员账号, 无法以管理员身份打开页面"

# Fields whose value is a credential, by type or by how the field is labelled.
MASK_SCRIPT = r"""
() => {
  const hint = /pass|pwd|secret|token|api[-_ ]?key|access[-_ ]?key|credential|authorization|密码|密钥|令牌/i;
  const inline = [
    /\b(?:sk|ak|pk)-[A-Za-z0-9_-]{8,}/g,
    /\beyJ[\w-]{6,}\.[\w-]{6,}\.[\w-]+/g,
    /([\w-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token)[\w-]*\s*[:=]\s*)[^\s,;'"]+/gi,
  ];
  const scrub = (text) => inline.reduce((t, re) => t.replace(re, (m, keep) => (typeof keep === 'string' ? keep : '') + '******'), text);
  let masked = 0;
  for (const el of document.querySelectorAll('input, textarea')) {
    const label = [el.type, el.name, el.id, el.placeholder, el.autocomplete,
      el.getAttribute('aria-label'), el.getAttribute('data-testid')].join(' ');
    if (!el.value) continue;
    const next = el.type === 'password' || hint.test(label) ? '******' : scrub(el.value);
    if (next !== el.value) { el.value = next; masked++; }
  }
  // Code editors and read-only views render text nodes, not inputs.
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const next = scrub(node.nodeValue);
    if (next !== node.nodeValue) { node.nodeValue = next; masked++; }
  }
  return masked;
}
"""


class CaseFailed(Exception):
    """Fail a case with a plain-language reason for the administrator."""

    def __init__(self, reason: str, step: str | None = None):
        super().__init__(reason)
        self.reason, self.step = reason, step


class CaseSkipped(Exception):
    """The case cannot run in this deployment for a reason that is not a fault of the platform."""


@dataclass
class BaseUrl:
    url: str
    fallback_from: str | None = None
    reason: str | None = None


@dataclass
class CaseResult:
    status: str
    reason: str | None = None
    failed_step: str | None = None
    screenshot: bytes | None = None


@dataclass
class BrowserEnv:
    """Everything the browser thread needs; built on the event loop before the thread starts."""

    base_url: str
    prefix: str
    bot_cookies: list[dict]
    deadline: float
    admin_cookies: Callable[[], list[dict]] | None = None
    call: Callable[[Any], Any] | None = None
    register_cleanup: Callable[[str, str, Callable], None] | None = None
    run_id: int | None = None


# ---- base address (AC-44) --------------------------------------------------

# Per-run caches. shortcut: process memory, like Cleanup; a run executes inside one Celery task.
_BASE: dict[int, BaseUrl] = {}
_SESSIONS: dict[tuple[int, int], list[dict]] = {}
_BROWSER = threading.Lock()


def _origin(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(str(url).strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


async def external_origins(run) -> list[str]:
    """Public addresses, most explicit first: config, then what the admin's own request showed."""
    from bisheng.common.services.config_service import settings

    entry = ((run.scope if run else None) or {}).get("entry") or {}
    candidates = [
        settings.platform_auth.public_origin,
        getattr(settings.bs_client, "platform_public_url", None),
        entry.get("public_origin"),
        # The raw Origin header only when login would accept it: the cases put admin and bot
        # session cookies on whatever origin they open.
        entry.get("origin") if entry.get("origin_allowed") else None,
    ]
    return list(dict.fromkeys(o for c in candidates if (o := _origin(c))))


async def probe(url: str) -> str | None:
    """None when the server gets a page from ``url``; else what went wrong."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=PROBE_TIMEOUT, verify=False, trust_env=False) as client:
            response = await client.get(url, follow_redirects=True)
    except Exception as exc:
        return f"连不上: {_detail(exc, 120)}"
    return None if response.status_code < 500 else f"返回服务器错误 HTTP {response.status_code}"


def internal_url() -> str:
    return (os.environ.get(INTERNAL_URL_ENV) or INTERNAL_URL).rstrip("/")


async def resolve_base_url(run_id: int) -> BaseUrl:
    """The address every case of this run opens; probed once per run."""
    from bisheng.selfcheck.domain.models.run import SelfcheckRunDao

    if run_id in _BASE:
        return _BASE[run_id]
    run = await SelfcheckRunDao.aget(run_id)
    origins = await external_origins(run)
    errors = []
    for origin in origins:
        error = await probe(origin)
        if error is None:
            _BASE[run_id] = BaseUrl(origin)
            return _BASE[run_id]
        errors.append(f"{origin}: {error}")
    base = BaseUrl(internal_url(), origins[0] if origins else None, "；".join(errors) or "没有配置平台对外访问地址")  # noqa: RUF001
    _BASE[run_id] = base
    scope = dict((run.scope if run else None) or {})
    scope["ui_base"] = {"url": base.url, "fallback_from": base.fallback_from, "reason": base.reason}
    await SelfcheckRunDao.aupdate_fields(run_id, scope=scope)
    logger.warning("[selfcheck run={}] public address unreachable from the server, using {}", run_id, base.url)
    return base


def ops_note(scope: dict | None) -> str:
    """The ops-text paragraph for a run whose page checks used the internal address (AC-44)."""
    note = (scope or {}).get("ui_base") or {}
    if not note.get("url"):
        return ""
    public = note.get("fallback_from")
    reason = note.get("reason") or "原因未知"
    where = f"平台对外地址 {public}（{reason}）" if public else f"平台对外地址（{reason}）"  # noqa: RUF001
    return (
        f"页面检查：服务器打不开{where}，已改用内部地址 {note['url']} 打开页面。"  # noqa: RUF001
        "这只影响自检用的访问路径，用户访问平台不受影响。"  # noqa: RUF001
        "如果要让页面检查走对外地址，请运维检查服务器到该地址的 DNS、防火墙和代理，"  # noqa: RUF001
        "或把配置文件 config.yaml 里的 platform_auth.public_origin（平台对外访问地址）改成服务器能打开的地址。"  # noqa: RUF001
    )


# ---- browser sessions -------------------------------------------------------


def session_cookies(base_url: str, data: dict) -> list[dict]:
    """The cookies a browser login leaves (platform_transport.deliver plus the SPA's session hint)."""
    parts = urlsplit(base_url)
    secure = parts.scheme == "https"
    common = {"domain": parts.hostname, "secure": secure, "sameSite": "Lax"}
    sid = data["session_id"]
    cookies = [
        {"name": "platform_session_hint", "value": sid, "path": "/", "httpOnly": False, **common},
        {"name": f"platform_access_{sid}", "value": data["access_token"], "path": "/", "httpOnly": True, **common},
    ]
    if data.get("refresh_token"):
        cookies.append(
            {
                "name": f"platform_refresh_{sid}",
                "value": data["refresh_token"],
                "path": "/api/v1/auth",
                "httpOnly": True,
                **common,
            }
        )
    return cookies


async def multi_login_allowed() -> bool:
    from bisheng.common.services.config_service import settings

    return bool((await settings.aget_system_login_method()).allow_multi_login)


async def issue_session(user_id: int, tenant_id: int, label: str) -> dict:
    from bisheng.user.platform_auth_runtime import platform_auth_service

    return await platform_auth_service().issue(user_id, tenant_id, WEB_CLIENT, device_label=label)


async def revoke_session(access_token: str) -> None:
    from bisheng.user.platform_auth_runtime import platform_auth_service

    await platform_auth_service().logout(access_token)


async def browser_cookies(run_ctx, user_id: int, tenant_id: int, base_url: str) -> list[dict]:
    """A web session for ``user_id``, issued once per run and revoked by the run cleanup."""
    key = (run_ctx.run_id, user_id)
    if key not in _SESSIONS:
        data = await issue_session(user_id, tenant_id, run_ctx.prefix)

        async def logout() -> None:
            await revoke_session(data["access_token"])
            _SESSIONS.pop(key, None)

        run_ctx.register_cleanup("login_session", data["session_id"], logout)
        _SESSIONS[key] = session_cookies(base_url, data)
    return _SESSIONS[key]


async def run_admin(run_id: int):
    from bisheng.common.errcode.selfcheck import SelfcheckRunNotFoundError
    from bisheng.selfcheck.domain.services.bot_account import starter_identity

    # A starter disabled during the run raises UserForbiddenError: the case fails, it is not skipped.
    try:
        return await starter_identity(run_id)
    except SelfcheckRunNotFoundError as exc:
        raise CaseSkipped(NO_ADMIN) from exc


async def admin_cookies(run_ctx, base_url: str) -> list[dict]:
    if not await multi_login_allowed():
        raise CaseSkipped(MULTI_LOGIN_OFF)
    admin = await run_admin(run_ctx.run_id)
    return await browser_cookies(run_ctx, admin.user_id, getattr(admin, "tenant_id", None) or 1, base_url)


# ---- screenshots (AC-43) ----------------------------------------------------


def capture(page) -> bytes | None:
    """Mask credentials on the page, then screenshot it. Never raises."""
    try:
        page.evaluate(MASK_SCRIPT)
    except Exception:
        # A page we cannot mask is not photographed: a screenshot must never show a credential.
        logger.opt(exception=True).warning("[selfcheck] masking the page failed, no screenshot")
        return None
    try:
        return page.screenshot(full_page=False)
    except Exception:
        logger.opt(exception=True).warning("[selfcheck] screenshot failed")
        return None


def screenshot_key(prefix: str, item_id: str) -> str:
    return f"{prefix}/{SCREENSHOT_DIR}/{item_id}.png"


async def store_screenshot(prefix: str, item_id: str, data: bytes) -> str:
    """Tmp bucket: not public, and its lifecycle removes old screenshots."""
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    key = screenshot_key(prefix, item_id)
    storage = await get_minio_storage()
    await storage.put_object_tmp(object_name=key, file=data, content_type="image/png")
    return key


# ---- the case's view ----------------------------------------------------------


class UiContext:
    """Handed to a case inside the browser thread."""

    def __init__(self, env: BrowserEnv, browser):
        self.base_url = env.base_url.rstrip("/")
        self.prefix = env.prefix
        self.run_id = env.run_id
        self.failed_step: str | None = None
        self._env = env
        self._browser = browser
        self._pages: dict[str, Any] = {}
        self._active = None

    # pages
    def _open(self, role: str, cookies: list[dict] | None):
        if role not in self._pages:
            context = self._browser.new_context(
                viewport=VIEWPORT, ignore_https_errors=True, accept_downloads=True, locale="zh-CN"
            )
            if cookies:
                context.add_cookies(cookies)
            context.set_default_timeout(ACTION_TIMEOUT_MS)
            self._pages[role] = context.new_page()
        self._active = self._pages[role]
        return self._active

    @property
    def page(self):
        """Signed in as selfcheck_bot."""
        return self._open("bot", self._env.bot_cookies)

    @property
    def admin_page(self):
        """Signed in as the super administrator who started the run. Raises CaseSkipped when not allowed."""
        if "admin" not in self._pages:
            if self._env.admin_cookies is None:
                raise CaseSkipped("这次自检拿不到发起人的登录信息, 无法以管理员身份打开页面")
            cookies = self._env.admin_cookies()
        else:
            cookies = None
        return self._open("admin", cookies)

    @property
    def anonymous_page(self):
        """Not signed in, like a new browser."""
        return self._open("anonymous", None)

    def use(self, page):
        """Mark ``page`` (for example a popup) as the one to photograph on failure."""
        self._active = page
        return page

    @property
    def active_page(self):
        return self._active

    # addresses
    def platform_url(self, path: str = "/") -> str:
        return f"{self.base_url}{path}"

    def client_url(self, path: str = "/") -> str:
        return f"{self.base_url}{CLIENT_BASE}{path}"

    # steps
    @contextmanager
    def step(self, name: str):
        if time.monotonic() > self._env.deadline:
            raise CaseFailed("这一项用完了它的时间上限, 从这一步起没有执行", name)
        outer, self.failed_step = self.failed_step, name
        yield
        self.failed_step = outer

    # platform services and cleanup
    def call(self, coro_fn, *args):
        """Run ``await coro_fn(*args)`` on the run's event loop and return its result."""
        if self._env.call is None:
            raise CaseSkipped("这一项要直接读写平台数据, 只能在「系统自检」里运行")
        return self._env.call(coro_fn(*args))

    def register_cleanup(self, kind: str, ref: str, fn: Callable) -> None:
        if self._env.register_cleanup is not None:
            self._env.register_cleanup(kind, ref, fn)

    def name(self, suffix: str) -> str:
        return f"{self.prefix}_{suffix}"


def _start_playwright():
    from playwright.sync_api import sync_playwright

    return sync_playwright()


def _launch(playwright):
    return playwright.chromium.launch(headless=True)


def _detail(exc: Exception, limit: int = 300) -> str:
    """The first line of the error, for the reader who wants the technical detail."""
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{type(exc).__name__}: {text[:limit]}" if text else type(exc).__name__


def _reason(exc: Exception) -> str:
    if type(exc).__name__ == "TimeoutError":
        return f"等了很久, 页面上仍没有出现要找的按钮或内容 (技术细节: {_detail(exc)})"
    return f"页面操作出错 (技术细节: {_detail(exc)})"


def _notice(page) -> str:
    """The latest warning or error toast; it explains most "element never appeared" timeouts."""
    try:
        alert = page.locator("[data-bisheng-notice] [role=alert]")
        text = alert.first.inner_text(timeout=1000).strip() if alert.count() else ""
    except Exception:
        return ""
    return f" (页面提示: {text[:200]})" if text else ""


def run_in_browser(case: Callable, env: BrowserEnv, start=_start_playwright, launch=_launch) -> CaseResult:
    """Run one case in its own Chromium (in a worker thread). Never raises."""
    if not _BROWSER.acquire(timeout=LOCK_WAIT):
        return CaseResult("fail", BROWSER_BUSY)
    try:
        with start() as playwright:
            browser = launch(playwright)
            ui = UiContext(env, browser)
            try:
                note = case(ui)
                return CaseResult("pass", note)
            except CaseSkipped as exc:
                return CaseResult("skip", str(exc))
            except CaseFailed as exc:
                step = exc.step or ui.failed_step
                return CaseResult("fail", exc.reason, step, capture(ui.active_page) if ui.active_page else None)
            except Exception as exc:
                shot = capture(ui.active_page) if ui.active_page else None
                hint = _notice(ui.active_page) if ui.active_page else ""
                return CaseResult("fail", _reason(exc) + hint, ui.failed_step, shot)
            finally:
                try:
                    browser.close()
                except Exception:
                    logger.opt(exception=True).warning("[selfcheck] closing the browser failed")
    except Exception as exc:
        # Playwright or Chromium itself did not start.
        return CaseResult("fail", f"服务器上的自检浏览器没有启动 (技术细节: {_detail(exc)})")
    finally:
        _BROWSER.release()


async def run_case(run_ctx, item_id: str, case: Callable, timeout: float) -> Outcome:
    """The registered check: prepare on the loop, run the browser in a thread, store the screenshot."""
    bot = run_ctx.bot
    if bot is None:
        return Outcome("fail", "自检账号不可用, 这一项没有执行")
    loop = asyncio.get_running_loop()
    base = await resolve_base_url(run_ctx.run_id)
    bot_cookies = await browser_cookies(run_ctx, bot.user_id, getattr(bot, "tenant_id", None) or 1, base.url)

    def call(coro):
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=timeout)

    env = BrowserEnv(
        base_url=base.url,
        prefix=run_ctx.prefix,
        bot_cookies=bot_cookies,
        deadline=time.monotonic() + timeout,
        admin_cookies=lambda: call(admin_cookies(run_ctx, base.url)),
        call=call,
        register_cleanup=run_ctx.register_cleanup,
        run_id=run_ctx.run_id,
    )
    result = await asyncio.to_thread(run_in_browser, case, env)
    key = None
    if result.screenshot:
        try:
            key = await store_screenshot(run_ctx.prefix, item_id, result.screenshot)
        except Exception:
            logger.opt(exception=True).warning("[selfcheck run={}] storing the screenshot failed", run_ctx.run_id)
    return Outcome(result.status, result.reason, failed_step=result.failed_step, screenshot_key=key)


def ci_login(base_url: str, user_name: str, password: str) -> list[dict]:
    """Password login over HTTP as POST /api/v1/auth/login does for the web client (captcha must be off)."""
    import base64

    import httpx
    import rsa

    with httpx.Client(base_url=base_url, verify=False, trust_env=False, timeout=30) as client:
        key = client.get("/api/v1/user/public_key").json()["data"]["public_key"]
        secret = base64.b64encode(rsa.encrypt(password.encode(), rsa.PublicKey.load_pkcs1(key.encode()))).decode()
        response = client.post(
            "/api/v1/auth/login",
            json={"user_name": user_name, "password": secret, "client_id": WEB_CLIENT},
            headers={"Origin": base_url.rstrip("/")},
        )
        body = response.json()
        if response.status_code != 200 or not (body.get("data") or {}).get("session_id"):
            raise RuntimeError(f"CI login of {user_name} failed: {response.status_code} {str(body)[:200]}")
        cookies = [
            {"name": c.name, "value": c.value, "domain": urlsplit(base_url).hostname, "path": c.path or "/"}
            for c in client.cookies.jar
        ]
    hint = session_cookies(base_url, {"session_id": body["data"]["session_id"], "access_token": ""})[0]
    return [*cookies, hint]
