"""E2E-051: the bot uploads an Excel file to a deep research task, the task runs code, and the report downloads as Markdown, PDF and Word.

When the task asks clarifying questions the bot skips them, as the acceptance case does. The
task conversation is deleted at run end. This is the slowest case (up to 15 minutes).
"""

import time

from bisheng.selfcheck.domain.checks.kb._support import asset
from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import run_started, track_bot_conversations
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

TASK_TIMEOUT = 900.0
POLL_MS = 3_000
DOWNLOAD_TIMEOUT_MS = 120_000
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PROMPT = "请用 Python 读取附件表格, 统计行数和各列名称, 写成一份 Markdown 报告, 同时把统计结果另存为一个 Excel 文件。"
MD_FORMATS = ("artifact-download-md", "artifact-download-pdf", "artifact-download-docx")
# Download button testid → what the report calls it.
FORMAT_LABELS = {
    "artifact-download-md": "Markdown",
    "artifact-download-pdf": "PDF",
    "artifact-download-docx": "Word",
    "artifact-download-original": "原文件",
}


def _skip_clarify(page) -> None:
    for testid in ("clarify-skip-start", "clarify-skip-question", "clarify-confirm"):
        button = page.get_by_test_id(testid)
        if button.count() and button.first.is_visible() and button.first.is_enabled():
            button.first.click()
            return


def _download(page, row, testid: str) -> int:
    row.hover()
    row.get_by_test_id("artifact-save-as").click()
    with page.expect_download(timeout=DOWNLOAD_TIMEOUT_MS) as download:
        page.get_by_test_id(testid).click()
    path = download.value.path()
    size = path.stat().st_size if path else 0
    if download.value.failure() or not size:
        raise CaseFailed(f"下载{FORMAT_LABELS[testid]}失败: {download.value.failure() or '下载到的文件是空的'}")
    return size


@ui_check("WS-036", "E2E-051", needs=("WS-015", "WS-017", "WS-019"), timeout=TASK_TIMEOUT + 180)
def deep_research_with_downloads(ui):
    track_bot_conversations(ui, run_started())
    page = ui.page
    with ui.step("新建对话并开启深度研究"):
        page.goto(ui.client_url("/"))
        page.get_by_test_id("sidebar-new-chat").click()
        page.get_by_test_id("chat-add-menu").click()
        page.get_by_test_id("chat-add-research").click()
        page.keyboard.press("Escape")
        page.get_by_test_id("chat-research-active").wait_for()
        page.get_by_test_id("chat-model-select").wait_for()
    with ui.step("上传 Excel 附件"):
        page.get_by_test_id("chat-add-menu").click()
        with page.expect_file_chooser() as chooser:
            page.get_by_test_id("chat-add-upload-file").click()
        chooser.value.set_files({"name": f"{ui.name('ui')}.xlsx", "mimeType": XLSX, "buffer": asset("sample.xlsx")})
    with ui.step("发送任务"):
        page.get_by_test_id("ai-chat-input").click()
        page.keyboard.type(PROMPT)
        send = page.get_by_test_id("send-button")
        # Enabled once the attachment finished uploading.
        send.wait_for()
        page.wait_for_function(
            "() => { const b = document.querySelector('[data-testid=\"send-button\"]'); return b && !b.disabled; }",
            timeout=120_000,
        )
        send.click()
    with ui.step("等待任务完成"):
        deadline = time.monotonic() + TASK_TIMEOUT
        result = page.get_by_test_id("task-result")
        while not result.count():
            if time.monotonic() > deadline:
                raise CaseFailed(f"深度研究任务 {TASK_TIMEOUT:g} 秒内没有完成")
            _skip_clarify(page)
            page.wait_for_timeout(POLL_MS)
    with ui.step("在工作区查看文件"):
        page.get_by_test_id("chat-workspace-open").click()
        page.get_by_test_id("workspace-file").first.wait_for()
        page.keyboard.press("Escape")
    outputs = page.get_by_test_id("result-output-file")
    with ui.step("找到输出文件"):
        outputs.first.wait_for()
        report = outputs.filter(has_text=".md")
        if not report.count():
            raise CaseFailed("任务完成了, 但输出文件里没有 Markdown 报告")
    sizes = {}
    for testid in MD_FORMATS:
        with ui.step(f"把报告下载为 {FORMAT_LABELS[testid]}"):
            sizes[testid] = _download(page, report.first, testid)
    others = outputs.filter(has_not_text=".md")
    if others.count():
        with ui.step("下载其他输出文件"):
            sizes["artifact-download-original"] = _download(page, others.first, "artifact-download-original")
    return "已下载: " + ", ".join(f"{FORMAT_LABELS[k]} {v} 字节" for k, v in sizes.items())
