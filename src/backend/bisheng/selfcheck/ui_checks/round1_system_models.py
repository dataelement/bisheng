"""E2E-004: the system model settings show a default model for every feature.

Read-only: the acceptance case clicks "save" on each tab, but saving writes the customer's global
configuration, which a self-check must not touch. A tab counts as loaded when its save button is
enabled (it stays disabled until the tab's configuration has been read).
"""

from playwright.sync_api import expect

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

TABS = (
    ("system-model-tab-knowledge", "system-model-save-knowledge"),
    ("system-model-tab-assistant", "system-model-save-assistant"),
    ("system-model-tab-workflow", "system-model-save-workflow"),
    ("system-model-tab-evaluation", "system-model-save-evaluation"),
)


@ui_check("MDL-033", "E2E-004", needs=("MDL-005",), timeout=120)
def system_model_settings(ui):
    page = ui.admin_page
    with ui.step("打开系统模型设置"):
        page.goto(ui.platform_url("/model/management"))
        page.get_by_test_id("model-system-settings").click()
    with ui.step("查看用户可选模型"):
        page.get_by_test_id("system-model-tab-workbench").click()
        page.get_by_test_id("system-model-user-models").wait_for()
        if page.get_by_test_id("system-model-user-model-row").count() == 0:
            raise CaseFailed("「用户可选模型」里没有模型, 用户在工作台无法选择模型")
        page.get_by_test_id("system-model-other-settings").click()
        expect(page.get_by_test_id("system-model-save-workbench")).to_be_enabled()
        if page.get_by_test_id("system-model-unavailable").count():
            raise CaseFailed("工作台配置里引用了已经不可用的模型, 请在系统模型设置中重新选择")
    for tab, save in TABS:
        with ui.step(f"打开页签 {tab}"):
            page.get_by_test_id(tab).click()
            expect(page.get_by_test_id(save)).to_be_enabled()
    return None
