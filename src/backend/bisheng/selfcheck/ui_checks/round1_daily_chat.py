"""E2E-021: in the workbench the bot starts a chat, the answer streams in, then it renames and deletes the chat.

The title wait of the acceptance case is left to WS-012 (it reads the title from the database);
this case renames to its own name and checks that delete removes the row after a reload.
"""

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import REPLY_TIMEOUT, run_started, track_bot_conversations, wait_reply
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

QUESTION = "请用一句话介绍你自己"


@ui_check("WS-035", "E2E-021", needs=("WS-011", "WS-012"), timeout=240)
def daily_chat(ui):
    track_bot_conversations(ui, run_started())
    page = ui.page
    name = ui.name("ui_chat")
    with ui.step("新建对话"):
        page.goto(ui.client_url("/"))
        page.get_by_test_id("sidebar-new-chat").click()
        page.get_by_test_id("chat-model-select").wait_for()
    with ui.step("发送消息"):
        page.get_by_test_id("ai-chat-input").click()
        page.keyboard.type(QUESTION)
        page.get_by_test_id("send-button").click()
    with ui.step("等待流式回答"):
        answer = page.get_by_test_id("chat-answer").last
        answer.wait_for(timeout=REPLY_TIMEOUT * 1000)
        wait_reply(page, answer, "")
        page.get_by_test_id("chat-stop-button").wait_for(state="hidden", timeout=REPLY_TIMEOUT * 1000)
    with ui.step("重命名会话"):
        row = page.get_by_test_id("sidebar-convo-list").locator('[data-testid="convo-row"][data-active="true"]')
        row.hover()
        row.get_by_test_id("convo-menu").click()
        page.get_by_test_id("convo-menu-rename").click()
        page.get_by_test_id("convo-rename-input").fill(name)
        page.keyboard.press("Enter")
        renamed = page.get_by_test_id("convo-row").filter(has_text=name)
        renamed.wait_for()
    with ui.step("删除会话"):
        renamed.hover()
        renamed.get_by_test_id("convo-menu").click()
        page.get_by_test_id("convo-menu-delete").click()
        page.get_by_test_id("confirm-dialog-ok").click()
        renamed.wait_for(state="detached")
    with ui.step("刷新后会话不再出现"):
        page.reload()
        page.get_by_test_id("sidebar-convo-list").wait_for()
        if page.get_by_test_id("convo-row").filter(has_text=name).count():
            raise CaseFailed("删除的会话刷新后又出现在列表里")
    return None
