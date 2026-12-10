"""UI smoke framework (F001 T023a, design decision 12, AC-42..AC-44).

The base address, the run scope and the ops text use the real DAOs on SQLite; sessions, MinIO
and Playwright are fakes. The masking test drives a real headless Chromium when one is installed.
"""

import threading
import time
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.selfcheck.domain.models import result as result_mod
from bisheng.selfcheck.domain.models import run as run_mod
from bisheng.selfcheck.domain.models.result import SelfcheckResult
from bisheng.selfcheck.domain.models.run import SelfcheckRun, SelfcheckRunDao
from bisheng.selfcheck.domain.services import run_service
from bisheng.selfcheck.ui_checks import ctx as ui


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "selfcheck.db"
    engine = create_engine(f"sqlite:///{path}")
    SelfcheckRun.__table__.create(engine)
    SelfcheckResult.__table__.create(engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")

    @asynccontextmanager
    async def async_session():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(run_mod, "get_async_db_session", async_session)
    monkeypatch.setattr(result_mod, "get_async_db_session", async_session)
    ui._BASE.clear()
    ui._SESSIONS.clear()
    yield
    engine.dispose()


async def _run(entry: dict | None = None) -> SelfcheckRun:
    return await SelfcheckRunDao.acreate(
        SelfcheckRun(run_no="20261210000000ab01", started_by=1, scope={"items": [], "entry": entry or {}})
    )


# ---- base address (AC-44) ----------------------------------------------------


async def test_public_address_is_used_when_the_server_reaches_it(db, monkeypatch):
    run = await _run({"public_origin": "https://ai.example.com", "origin": "https://ai.example.com"})
    probed = []

    async def probe(url):
        probed.append(url)
        return None

    monkeypatch.setattr(ui, "external_origins", _origins(["https://ai.example.com"]))
    monkeypatch.setattr(ui, "probe", probe)

    base = await ui.resolve_base_url(run.id)

    assert (base.url, base.fallback_from) == ("https://ai.example.com", None)
    assert probed == ["https://ai.example.com"]
    assert "ui_base" not in (await SelfcheckRunDao.aget(run.id)).scope
    # Probed once per run.
    await ui.resolve_base_url(run.id)
    assert probed == ["https://ai.example.com"]


async def test_unreachable_public_address_falls_back_to_internal_and_reaches_the_ops_text(db, monkeypatch):
    run = await _run()

    async def probe(url):
        return "ConnectTimeout: timed out"

    monkeypatch.setattr(ui, "external_origins", _origins(["https://ai.example.com"]))
    monkeypatch.setattr(ui, "probe", probe)
    monkeypatch.setenv(ui.INTERNAL_URL_ENV, "http://bisheng-frontend:3001/")

    base = await ui.resolve_base_url(run.id)

    assert base.url == "http://bisheng-frontend:3001"
    assert base.fallback_from == "https://ai.example.com"
    stored = await SelfcheckRunDao.aget(run.id)
    assert stored.scope["ui_base"]["url"] == "http://bisheng-frontend:3001"
    assert stored.scope["items"] == []  # the rest of the scope is kept
    text = run_service._ops_text(stored, [])
    assert "https://ai.example.com" in text and "http://bisheng-frontend:3001" in text and "内部地址" in text


async def test_ops_text_has_no_address_note_when_the_public_address_worked(db):
    run = await _run()
    assert run_service._ops_text(run, []) == ""


async def test_external_origins_prefer_config_then_the_admins_request(db, monkeypatch):
    from bisheng.common.services.config_service import settings

    monkeypatch.setattr(settings.platform_auth, "public_origin", "https://ai.example.com/")
    run = await _run(
        {"public_origin": "https://ai.example.com", "origin": "http://10.0.0.5:3001", "origin_allowed": True}
    )
    assert (await ui.external_origins(run))[0] == "https://ai.example.com"
    assert "http://10.0.0.5:3001" in await ui.external_origins(run)


async def test_external_origins_skip_an_origin_login_would_refuse(db, monkeypatch):
    """The cases put admin and bot cookies on these origins; a refused Origin header is not trusted."""
    from bisheng.common.services.config_service import settings

    monkeypatch.setattr(settings.platform_auth, "public_origin", "")
    run = await _run(
        {"public_origin": "https://ai.example.com", "origin": "https://evil.example", "origin_allowed": False}
    )
    origins = await ui.external_origins(run)
    assert "https://ai.example.com" in origins and "https://evil.example" not in origins


def _origins(values):
    async def fake(run):
        return values

    return fake


# ---- sessions: the bot never logs in through the form ------------------------------


def test_session_cookies_match_what_a_browser_login_leaves():
    sid = "a" * 32
    cookies = ui.session_cookies(
        "https://ai.example.com:8443", {"session_id": sid, "access_token": "acc", "refresh_token": "ref"}
    )
    by_name = {c["name"]: c for c in cookies}
    assert by_name["platform_session_hint"]["value"] == sid and not by_name["platform_session_hint"]["httpOnly"]
    assert by_name[f"platform_access_{sid}"] == {
        "name": f"platform_access_{sid}",
        "value": "acc",
        "path": "/",
        "httpOnly": True,
        "domain": "ai.example.com",
        "secure": True,
        "sameSite": "Lax",
    }
    assert by_name[f"platform_refresh_{sid}"]["path"] == "/api/v1/auth"
    assert not ui.session_cookies("http://10.0.0.5:3001", {"session_id": sid, "access_token": "a"})[0]["secure"]


async def test_browser_session_is_issued_once_per_run_and_revoked_by_the_cleanup(db, monkeypatch):
    issued, revoked, registered = [], [], []

    async def issue(user_id, tenant_id, label):
        issued.append((user_id, tenant_id, label))
        return {"session_id": "b" * 32, "access_token": f"tok{len(issued)}", "refresh_token": "r"}

    async def revoke(token):
        revoked.append(token)

    monkeypatch.setattr(ui, "issue_session", issue)
    monkeypatch.setattr(ui, "revoke_session", revoke)
    run_ctx = SimpleNamespace(
        run_id=1, prefix="selfcheck_20261210000000ab01", register_cleanup=lambda *a: registered.append(a)
    )

    first = await ui.browser_cookies(run_ctx, 9, 1, "http://h:3001")
    second = await ui.browser_cookies(run_ctx, 9, 1, "http://h:3001")

    assert first == second and issued == [(9, 1, "selfcheck_20261210000000ab01")]
    assert [(kind, ref) for kind, ref, _ in registered] == [("login_session", "b" * 32)]
    await registered[0][2]()
    assert revoked == ["tok1"]


async def test_admin_page_is_skipped_when_one_login_per_account(db, monkeypatch):
    async def single_login():
        return False

    monkeypatch.setattr(ui, "multi_login_allowed", single_login)
    with pytest.raises(ui.CaseSkipped, match="只能在一处登录"):
        await ui.admin_cookies(SimpleNamespace(run_id=1), "http://h")


# ---- one browser, failed step, masked screenshot (AC-42, AC-43) ------------------


class FakePage:
    def __init__(self, log):
        self.log = log

    def evaluate(self, script):
        self.log.append("mask")
        return 1

    def screenshot(self, **kwargs):
        self.log.append("screenshot")
        return b"\x89PNG fake"


class FakeContext:
    def __init__(self, log):
        self.log = log

    def add_cookies(self, cookies):
        self.log.append(("cookies", [c["name"] for c in cookies]))

    def set_default_timeout(self, ms):
        pass

    def new_page(self):
        return FakePage(self.log)


class FakeBrowser:
    def __init__(self, log):
        self.log = log

    def new_context(self, **kwargs):
        return FakeContext(self.log)

    def close(self):
        self.log.append("close")


class FakePlaywright:
    """Counts browsers open at the same time."""

    def __init__(self, hold: float = 0.0):
        self.hold, self.open, self.peak, self.log = hold, 0, 0, []
        self.lock = threading.Lock()

    @contextmanager
    def start(self):
        yield self

    def launch(self, _playwright):
        with self.lock:
            self.open += 1
            self.peak = max(self.peak, self.open)
        time.sleep(self.hold)
        browser = FakeBrowser(self.log)
        original = browser.close

        def close():
            with self.lock:
                self.open -= 1
            original()

        browser.close = close
        return browser


def _env(**kwargs) -> ui.BrowserEnv:
    return ui.BrowserEnv(
        base_url="http://h:3001",
        prefix="selfcheck_x",
        bot_cookies=[{"name": "platform_session_hint", "value": "s"}],
        deadline=time.monotonic() + 60,
        **kwargs,
    )


def test_a_failing_step_is_reported_with_a_masked_screenshot():
    fake = FakePlaywright()

    def case(page_ui):
        with page_ui.step("打开知识空间"):
            _ = page_ui.page
            raise ui.CaseFailed("知识空间列表没有出现")

    result = ui.run_in_browser(case, _env(), start=fake.start, launch=fake.launch)

    assert (result.status, result.reason, result.failed_step) == ("fail", "知识空间列表没有出现", "打开知识空间")
    assert result.screenshot == b"\x89PNG fake"
    assert fake.log.index("mask") < fake.log.index("screenshot") < fake.log.index("close")
    assert ("cookies", ["platform_session_hint"]) in fake.log


def test_an_unexpected_error_keeps_the_step_and_a_passing_case_takes_no_screenshot():
    fake = FakePlaywright()

    def broken(page_ui):
        _ = page_ui.page
        with page_ui.step("点击发送"):
            raise RuntimeError("element detached")

    result = ui.run_in_browser(broken, _env(), start=fake.start, launch=fake.launch)
    assert result.status == "fail" and result.failed_step == "点击发送" and "element detached" in result.reason

    fake = FakePlaywright()
    result = ui.run_in_browser(lambda page_ui: "ok", _env(), start=fake.start, launch=fake.launch)
    assert (result.status, result.reason, result.screenshot) == ("pass", "ok", None)
    assert "screenshot" not in fake.log


def test_admin_steps_without_permission_to_sign_in_skip_the_case():
    fake = FakePlaywright()

    def refuse():
        raise ui.CaseSkipped(ui.MULTI_LOGIN_OFF)

    result = ui.run_in_browser(
        lambda page_ui: page_ui.admin_page, _env(admin_cookies=refuse), start=fake.start, launch=fake.launch
    )
    assert (result.status, result.reason) == ("skip", ui.MULTI_LOGIN_OFF)


def test_only_one_browser_is_open_at_a_time():
    fake = FakePlaywright(hold=0.2)
    threads = [
        threading.Thread(
            target=ui.run_in_browser,
            args=(lambda page_ui: None, _env()),
            kwargs={"start": fake.start, "launch": fake.launch},
        )
        for _ in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert fake.peak == 1


def test_a_step_after_the_deadline_fails_without_running():
    fake = FakePlaywright()
    ran = []

    def case(page_ui):
        with page_ui.step("慢步骤"):
            ran.append(1)

    env = _env()
    env.deadline = time.monotonic() - 1
    result = ui.run_in_browser(case, env, start=fake.start, launch=fake.launch)
    assert (result.status, result.failed_step, ran) == ("fail", "慢步骤", [])


async def test_run_case_stores_the_screenshot_under_the_run_prefix(db, monkeypatch):
    stored = {}

    async def base(run_id):
        return ui.BaseUrl("http://h:3001")

    async def cookies(run_ctx, user_id, tenant_id, base_url):
        return []

    async def store(prefix, item_id, data):
        stored[(prefix, item_id)] = data
        return ui.screenshot_key(prefix, item_id)

    def fake_run(case, env):
        return ui.CaseResult("fail", "没有回答", "等待回答", b"png")

    monkeypatch.setattr(ui, "resolve_base_url", base)
    monkeypatch.setattr(ui, "browser_cookies", cookies)
    monkeypatch.setattr(ui, "store_screenshot", store)
    monkeypatch.setattr(ui, "run_in_browser", fake_run)
    run_ctx = SimpleNamespace(
        run_id=1, prefix="selfcheck_r1", bot=SimpleNamespace(user_id=9, tenant_id=1), register_cleanup=lambda *a: None
    )

    outcome = await ui.run_case(run_ctx, "WS-035", lambda page_ui: None, 30)

    assert (outcome.status, outcome.failed_step) == ("fail", "等待回答")
    assert outcome.screenshot_key == "selfcheck_r1/ui/WS-035.png"
    assert stored == {("selfcheck_r1", "WS-035"): b"png"}


# ---- masking in a real browser (AC-43) ---------------------------------------------


def _chromium():
    try:
        from playwright.sync_api import sync_playwright

        p = sync_playwright().start()
        try:
            return p, p.chromium.launch()
        except Exception:
            p.stop()
    except Exception:
        pass
    pytest.skip("Chromium for Playwright is not installed here")


def test_password_and_key_fields_are_masked_before_the_screenshot():
    p, browser = _chromium()
    try:
        page = browser.new_page()
        page.set_content(
            """
            <input id=pwd type=password value="Hunter2!x">
            <input id=key placeholder="请输入 API Key" value="plain-key-value">
            <input id=name value="selfcheck_r1_space">
            <textarea id=cfg>minio:\n  secret_key: minio-secret-123\napi: sk-abcdef1234567890</textarea>
            <pre id=view>password: Pa55word token=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl</pre>
            """
        )
        shot = ui.capture(page)
        assert shot and shot[:4] == b"\x89PNG"
        assert page.input_value("#pwd") == "******"
        assert page.input_value("#key") == "******"
        assert page.input_value("#name") == "selfcheck_r1_space"
        cfg = page.input_value("#cfg")
        assert "minio-secret-123" not in cfg and "sk-abcdef" not in cfg and "minio:" in cfg
        view = page.inner_text("#view")
        assert "Pa55word" not in view and "eyJhbGci" not in view
    finally:
        browser.close()
        p.stop()


class _Alert:
    def __init__(self, text):
        self.text = text
        self.first = self

    def count(self):
        return 1 if self.text is not None else 0

    def inner_text(self, timeout=None):
        return self.text


class _NoticePage:
    def __init__(self, text):
        self.text = text

    def locator(self, selector):
        assert selector == "[data-bisheng-notice] [role=alert]"
        return _Alert(self.text)


def test_timeout_reason_carries_the_latest_warning_toast():
    # 119 run 3, APP-036: the node run was refused with a toast; the reason only said "timeout".
    assert ui._notice(_NoticePage("流程已变化, 请重试")) == " (页面提示: 流程已变化, 请重试)"
    assert ui._notice(_NoticePage("")) == ""
    assert ui._notice(_NoticePage(None)) == ""
