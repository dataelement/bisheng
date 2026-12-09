"""E2E-006: the code executor settings open, and in sandbox mode "test connection" reaches the sandbox.

The dialog is closed without saving: the execution mode is the customer's configuration.
Local mode needs no connection test; whether code runs there is covered by E2E-051.
"""

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

CODE_TOOL = "bisheng_code_interpreter"
MODES = ("local", "container", "e2b")
TEST_TIMEOUT_MS = 60_000
NO_ENDPOINT = (
    "代码执行方式是「沙箱运行」, 但没有可测试的沙箱地址: 页面和部署配置都没有填写沙箱服务地址。"
    "请确认代码执行沙箱 (code-runner) 已部署, 并在部署配置 SANDBOX_CONF__ENDPOINTS 中填写它的地址"
)


@ui_check("INF-045", "E2E-006", needs=("APP-002",), timeout=150)
def code_sandbox_connection(ui):
    page = ui.admin_page
    with ui.step("打开内置工具"):
        page.goto(ui.platform_url("/build/tools"))
        page.get_by_test_id("tool-category-builtin").click()
    with ui.step("打开代码执行器设置"):
        group = page.get_by_test_id(f"tool-group-{CODE_TOOL}")
        group.hover()
        page.get_by_test_id(f"tool-group-settings-{CODE_TOOL}").click()
        page.get_by_test_id("code-exec-mode-local").wait_for()
    mode = next(
        (m for m in MODES if page.get_by_test_id(f"code-exec-mode-{m}").get_attribute("data-state") == "checked"),
        None,
    )
    if mode != "container":
        page.keyboard.press("Escape")
        return f"代码执行方式为 {mode or '未选择'}, 不需要测试沙箱连接"
    with ui.step("测试沙箱连接"):
        page.get_by_test_id("sandbox-test-connection").click()
        results = page.get_by_test_id("sandbox-test-results")
        empty = page.get_by_test_id("sandbox-test-empty")
        error = page.get_by_test_id("sandbox-test-error")
        # The test ends in one of three outcomes; each is a result the page shows, not a timeout.
        results.or_(empty).or_(error).first.wait_for(timeout=TEST_TIMEOUT_MS)
        if empty.count():
            page.keyboard.press("Escape")
            raise CaseFailed(NO_ENDPOINT, "测试沙箱连接")
        if error.count():
            message = error.inner_text().strip()
            page.keyboard.press("Escape")
            raise CaseFailed(f"测试沙箱连接时出错: {message}", "测试沙箱连接")
        items = results.locator("li")
        bad = [
            items.nth(i).inner_text()
            for i in range(items.count())
            if "text-destructive" in (items.nth(i).get_attribute("class") or "")
        ]
    page.keyboard.press("Escape")
    if not items.count() or bad:
        raise CaseFailed(f"沙箱连接测试没有全部通过: {'; '.join(bad) or '没有返回结果'}", "测试沙箱连接")
    return None
