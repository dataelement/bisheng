"""E2E-023: the bot asks the knowledge space AI about its file; the answer has the passphrase and the citation opens the source.

Uses the space and file of KB-027. The answer opens in a new chat, which is deleted at run end.
On a desktop viewport the badge opens the preview inside the chat's source panel; the Word viewer
renders the file as page text, so the passphrase must show up in the preview.
"""

import time

from bisheng.selfcheck.domain.checks.kb._support import token
from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import (
    POLL_MS,
    REPLY_TIMEOUT,
    run_started,
    track_bot_conversations,
    wait_reply,
)
from bisheng.selfcheck.ui_checks.ctx import CaseFailed
from bisheng.selfcheck.ui_checks.round1_space_upload import space_name

QUESTION = "文档里的验收口令是什么？请直接给出口令。"  # noqa: RUF001
PREVIEW_TIMEOUT = 30.0


def _wait_preview_text(page, preview, expect: str) -> None:
    deadline = time.monotonic() + PREVIEW_TIMEOUT
    text = ""
    while time.monotonic() < deadline:
        text = preview.inner_text()
        if expect in text:
            return
        page.wait_for_timeout(POLL_MS)
    shown = " ".join(text.split())[:80]
    raise CaseFailed(
        f"原文预览已打开, 但 {PREVIEW_TIMEOUT:g} 秒内没有显示文件内容 (预览区显示: {shown})。"
        "请检查前端 nginx 是否把 /object/ 开头的文件地址转发到文件存储"
    )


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
        preview = page.get_by_test_id("citation-preview")
        preview.wait_for()
        _wait_preview_text(page, preview, token("docx"))
    return None
