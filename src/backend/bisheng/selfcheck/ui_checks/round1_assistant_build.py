"""E2E-062: the super administrator builds an assistant with the time tool, debugs it in a chat, and takes it online.

Acts as the admin who started the run (the bot has no build menu). The assistant is named
``<prefix>_ui_assistant``; going online is a status change of this new assistant only, and the
assistant is deleted at run end.
"""

from playwright.sync_api import expect

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import REPLY_TIMEOUT, by_prefix, track_admin_app, wait_reply
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

TIME_TOOL = "get_current_time"
ROLE = "你是系统自检助手。回答时间问题时必须先调用工具获取当前时间, 回答要简短。"
PORTRAIT_TIMEOUT_MS = 120_000
QUESTION = "现在几点？"  # noqa: RUF001


def open_template(page, ui, type_testid: str) -> None:
    """Build → apps → new app → pick the type → blank template (shared with the workflow case)."""
    page.goto(ui.platform_url("/build/apps"))
    page.get_by_test_id("app-create-card").click()
    page.get_by_test_id(type_testid).click()
    page.get_by_test_id("app-template-blank").click()


def find_in_build_list(page, ui, name: str) -> None:
    page.goto(ui.platform_url("/build/apps"))
    page.get_by_test_id("build-app-search").fill(name)
    page.get_by_test_id("build-app-card").filter(has_text=name).wait_for()


def _open_section(page, testid: str) -> None:
    """Expand a collapsed section of the settings column; its content is not rendered while closed."""
    trigger = page.get_by_test_id(testid)
    if trigger.get_attribute("data-state") != "open":
        trigger.click()


def _add_time_tool(page) -> None:
    sheet = page.get_by_test_id("tools-sheet")
    sheet.wait_for()
    add = sheet.get_by_test_id(f"tool-item-add-{TIME_TOOL}")
    if not add.count():
        # The group of the time tool is keyed by its first tool; open groups until the tool shows.
        groups = by_prefix(sheet, "tool-group-")
        for i in range(groups.count()):
            groups.nth(i).click()
            if add.count():
                break
    if not add.count():
        raise CaseFailed("添加工具面板里找不到预置的「时间」工具")
    add.click()
    page.keyboard.press("Escape")


@ui_check("APP-035", "E2E-062", needs=("APP-013", "MDL-010"), timeout=300)
def assistant_build_and_publish(ui):
    page = ui.admin_page
    name = ui.name("ui_assistant")
    with ui.step("新建自定义助手"):
        open_template(page, ui, "app-template-type-assistant")
        page.get_by_test_id("app-create-name").fill(name)
        page.get_by_test_id("app-create-desc").fill(ROLE)
        track_admin_app(ui, "assistant", name)
        page.get_by_test_id("app-create-submit").click()
    with ui.step("等待助手画像生成"):
        page.get_by_test_id("assistant-prompt").wait_for()
        page.get_by_test_id("assistant-prompt-generating").wait_for(state="hidden", timeout=PORTRAIT_TIMEOUT_MS)
    with ui.step("确认模型已默认选中"):
        _open_section(page, "assistant-model-section")
        try:
            expect(page.get_by_test_id("assistant-model-select")).to_have_attribute("data-selected", "true")
        except AssertionError:
            raise CaseFailed("助手没有默认选中模型, 请在系统模型设置中设置助手默认模型") from None
    with ui.step("挂载时间工具"):
        page.get_by_test_id("assistant-tool-add").click()
        _add_time_tool(page)
        _open_section(page, "assistant-tool-section")
        expect(page.get_by_test_id("assistant-tool-row")).not_to_have_count(0)
    with ui.step("调试对话"):
        messages = page.get_by_test_id("chat-message-list")
        # Clicking the input saves the changed configuration before the debug chat starts.
        page.get_by_test_id("chat-composer-input").click()
        before = messages.inner_text() if messages.count() else ""
        page.get_by_test_id("chat-composer-input").fill(QUESTION)
        page.get_by_test_id("chat-composer-send").click()
        wait_reply(page, messages, before, REPLY_TIMEOUT)
    with ui.step("上线"):
        page.get_by_test_id("assistant-online-toggle").click()
        page.wait_for_url("**/build/**", timeout=30_000)
    with ui.step("在应用列表找到助手"):
        find_in_build_list(page, ui, name)
    return None
