"""E2E-001: the login page opens, and the super administrator's console opens every menu and tab.

The login form is only looked at: nobody types a password (the admin session comes from the
session service). Menus and tabs are found by their testids, so a renamed menu, a new logo or a
new platform name does not matter (AC-45). Read-only.
"""

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

# testid → the name the console shows, for the report.
NAVS = {"nav-build": "构建", "nav-knowledge": "知识", "nav-model": "模型", "nav-approval": "审批", "nav-system": "系统"}
SYSTEM_TABS = {
    "sys-tab-org": "组织与成员",
    "sys-tab-user-group": "用户组管理",
    "sys-tab-role": "角色与权限",
    "sys-tab-config": "系统配置",
    "sys-tab-theme": "外观设置",
}


@ui_check("IAM-034", "E2E-001", needs=("IAM-015", "IAM-024"), timeout=150)
def admin_console_pages(ui):
    with ui.step("打开登录页"):
        login = ui.anonymous_page
        login.goto(ui.platform_url("/"))
        for testid in ("login-username", "login-password", "login-submit"):
            login.get_by_test_id(testid).wait_for()
    with ui.step("打开用户端登录页"):
        login.goto(ui.client_url("/"))
        login.get_by_test_id("login-username").wait_for()

    page = ui.admin_page
    with ui.step("进入管理后台"):
        page.goto(ui.platform_url("/build/apps"))
        page.get_by_test_id("nav-system").wait_for()
    for testid, label in NAVS.items():
        with ui.step(f"打开左侧菜单「{label}」"):
            page.get_by_test_id(testid).click()
            page.wait_for_load_state("networkidle")
            if "/menu-pending" in page.url or "/403" in page.url:
                raise CaseFailed(f"管理员点左侧菜单「{label}」后被带到了「申请菜单」或无权限页面 ({page.url})")
    with ui.step("查看内置工具列表"):
        page.get_by_test_id("nav-build").click()
        page.get_by_test_id("build-tab-tools").click()
        page.get_by_test_id("tool-category-builtin").click()
        tools = page.get_by_test_id("tool-list")
        tools.wait_for()
        if not tools.inner_text().strip():
            raise CaseFailed("「构建 → 工具 → 内置工具」列表是空的, 平台预置的工具没有初始化")
    with ui.step("打开系统设置各页签"):
        page.get_by_test_id("nav-system").click()
        for testid, label in SYSTEM_TABS.items():
            with ui.step(f"打开「系统」里的「{label}」页签"):
                page.get_by_test_id(testid).click()
                page.wait_for_load_state("networkidle")
    with ui.step("刷新后仍保持登录"):
        page.reload()
        page.get_by_test_id("nav-system").wait_for()
    return None
