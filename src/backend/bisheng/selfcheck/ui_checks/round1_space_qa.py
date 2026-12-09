"""E2E-023: the bot asks the knowledge space AI about its file; the answer has the passphrase and the citation opens the source.

Uses the space and file of KB-027. The answer opens in a new chat, which is deleted at run end.
"""

from bisheng.selfcheck.domain.checks.kb._support import token
from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import REPLY_TIMEOUT, run_started, track_bot_conversations, wait_reply
from bisheng.selfcheck.ui_checks.round1_space_upload import space_name

QUESTION = "文档里的验收口令是什么？请直接给出口令。"  # noqa: RUF001


@ui_check("KB-028", "E2E-023", needs=("KB-027", "KB-017", "KB-018"), timeout=240)
def space_question_with_citation(ui):
    track_bot_conversations(ui, run_started())
    page = ui.page
    with ui.step("打开知识空间"):
        page.goto(ui.client_url("/"))
        page.get_by_test_id("sidebar-nav-knowledge").click()
        page.get_by_test_id("kspace-card").filter(has_text=space_name(ui)).click()
    with ui.step("在空间里提问"):
        page.get_by_test_id("knowledge-ai-input").click()
        page.keyboard.type(QUESTION)
        page.get_by_test_id("send-button").click()
    with ui.step("等待回答"):
        answer = page.get_by_test_id("chat-answer").last
        answer.wait_for(timeout=REPLY_TIMEOUT * 1000)
        wait_reply(page, answer, "", expect=token("docx"))
    with ui.step("查看引用来源"):
        badge = page.get_by_test_id("citation-badge").first
        badge.hover()
        page.get_by_test_id("citation-card").wait_for()
    with ui.step("打开原文预览"):
        badge.click()
        page.get_by_test_id("citation-preview").wait_for()
    return None
