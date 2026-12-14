"""E2E-073: in the workbench the bot finds an online assistant and an online workflow in the app square and chats with both.

Uses the assistant of APP-013 and the workflow of APP-015 (owned by the bot, online during the
run), so the case does not depend on who may see an admin's app. The chats are deleted at run end.
"""

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import REPLY_TIMEOUT, run_started, track_bot_conversations, wait_reply

GREETING = "你好"


def _open_square(page, ui) -> None:
    page.goto(ui.client_url("/"))
    page.get_by_test_id("sidebar-nav-apps").click()
    page.get_by_test_id("apps-explore-link").first.click()
    page.get_by_test_id("square-tab-apps").click()


def _chat_with(page, ui, name: str) -> None:
    with ui.step(f"在应用广场搜索 {name}"):
        _open_square(page, ui)
        page.get_by_test_id("app-search").fill(name)
        card = page.get_by_test_id("app-card").filter(has_text=name)
        card.hover()
        card.get_by_test_id("app-card-start").click()
    with ui.step(f"与 {name} 对话"):
        messages = page.get_by_test_id("app-chat-messages")
        messages.wait_for()
        before = messages.inner_text()
        page.get_by_test_id("chat-composer-input").fill(GREETING)
        page.get_by_test_id("chat-composer-send").click()
        wait_reply(page, messages, before, REPLY_TIMEOUT)


@ui_check("WS-037", "E2E-073", needs=("APP-013", "APP-015", "APP-023", "WS-033"), timeout=300)
def square_apps_chat(ui):
    track_bot_conversations(ui, run_started())
    page = ui.page
    names = (f"{ui.prefix}_assistant", f"{ui.prefix}_workflow")
    for name in names:
        _chat_with(page, ui, name)
    with ui.step("在常用应用中看到两个应用"):
        page.goto(ui.client_url("/"))
        page.get_by_test_id("sidebar-nav-apps").click()
        recent = page.get_by_test_id("apps-recent-list")
        for name in names:
            recent.get_by_test_id("app-card").filter(has_text=name).wait_for()
    return None
