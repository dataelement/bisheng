"""E2E-008: the admin creates a department in the organization page; a new user reaches the workbench.

Changed from the acceptance case: the case opens the "create local member" form but does not save
it, because users cannot be deleted and a new account per run would pile up (decision 7). The
"new user signs in" half is played by selfcheck_bot, which was created the same way an admin
creates a user (IAM-016). Its first space is created in KB-027. The department is deleted at run end.
"""

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

BOT_ACCOUNT = "selfcheck_bot"


def _track_department(ui, name: str) -> None:
    async def remove() -> None:
        from bisheng.selfcheck.domain.checks.iam.smokes import drop_department
        from bisheng.selfcheck.domain.repositories.iam_repository import IamRepository
        from bisheng.selfcheck.domain.services.bot_account import bot_user_id
        from bisheng.selfcheck.ui_checks.ctx import run_admin

        admin = await run_admin(ui.run_id)
        for dept in await IamRepository.departments_named(name):
            if dept.name == name:
                await drop_department(dept.dept_id, dept.status, await bot_user_id(), admin)

    ui.register_cleanup("department", name, remove)


@ui_check("IAM-035", "E2E-008", needs=("IAM-016", "IAM-018"), timeout=150)
def department_and_new_user(ui):
    name = ui.name("ui_dept")
    page = ui.admin_page
    with ui.step("打开组织与成员"):
        page.goto(ui.platform_url("/sys"))
        page.get_by_test_id("sys-tab-org").click()
        page.get_by_test_id("org-dept-tree").wait_for()
    with ui.step("新建部门"):
        page.get_by_test_id("org-dept-create").click()
        page.get_by_test_id("dept-form-parent").click()
        page.get_by_test_id("dept-select-tree").get_by_test_id("dept-tree-row").first.click()
        page.get_by_test_id("dept-form-name").fill(name)
        _track_department(ui, name)
        page.get_by_test_id("dept-form-submit").click()
    with ui.step("在部门树中选中新部门"):
        row = page.get_by_test_id("org-dept-tree").get_by_test_id("dept-tree-row").filter(has_text=name)
        row.wait_for()
        row.click()
    with ui.step("打开创建本地人员"):
        page.get_by_test_id("org-member-add").click()
        for testid in ("local-member-account", "local-member-nickname", "local-member-password", "local-member-roles"):
            page.get_by_test_id(testid).wait_for()
        page.keyboard.press("Escape")

    bot = ui.page
    with ui.step("新用户打开用户端账号信息"):
        bot.goto(ui.client_url("/"))
        bot.get_by_test_id("sidebar-user-settings").click()
        bot.get_by_test_id("settings-nav-account").click()
        account = bot.get_by_test_id("account-info-account")
        account.wait_for()
        if account.inner_text().strip() != BOT_ACCOUNT:
            raise CaseFailed(f"账号信息里显示的账号是 {account.inner_text().strip()!r}, 不是 {BOT_ACCOUNT}")
    return None
