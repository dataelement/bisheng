"""E2E-004: the system model settings show a default model for every feature.

Read-only: the acceptance case clicks "save" on each tab, but saving writes the customer's global
configuration, which a self-check must not touch. A tab counts as loaded when its save button is
enabled (it stays disabled until the tab's configuration has been read).
"""

from playwright.sync_api import expect

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

TABS = (
    ("system-model-tab-knowledge", "system-model-save-knowledge", "知识模型"),
    ("system-model-tab-workflow", "system-model-save-workflow", "工作流模型"),
    ("system-model-tab-evaluation", "system-model-save-evaluation", "评测模型"),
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
            raise CaseFailed("「系统模型设置 → 用户可选模型」里没有模型, 用户在工作台选不了模型")
        page.get_by_test_id("system-model-other-settings").click()
        expect(page.get_by_test_id("system-model-save-workbench")).to_be_enabled()
        expect(page.get_by_test_id("system-model-assistant-optimization")).to_be_visible()
        if page.get_by_test_id("system-model-unavailable").count():
            raise CaseFailed("「系统模型设置 → 用户可选模型」里选了已经不可用的模型 (已删除或不再可见)")
    for tab, save, label in TABS:
        with ui.step(f"打开「{label}」页签"):
            page.get_by_test_id(tab).click()
            expect(page.get_by_test_id(save)).to_be_enabled()
    return None
