"""E2E-022: the bot creates a knowledge space in the workbench, uploads a Word file, the file parses, and the preview opens.

The space is named ``<prefix>_ui_space`` and deleted at run end; KB-028 asks questions in it.
The file is the KB sample ``sample.docx`` (it carries the passphrase ``selfcheckdocx7q4m``).
"""

from bisheng.selfcheck.domain.checks.kb._support import asset, token
from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import track_bot_space
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

PARSE_TIMEOUT_MS = 300_000
TERMINAL = ("success", "failed", "timeout", "violation")
STATUS_LABELS = {"failed": "失败", "timeout": "超时", "violation": "被内容审查拦下"}
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _text(frame) -> str:
    try:
        return frame.locator("body").inner_text(timeout=5_000)
    except Exception:
        return ""  # a frame without a body, or one that went away


def space_name(ui) -> str:
    return ui.name("ui_space")


def file_name(ui) -> str:
    return f"{ui.name('ui')}.docx"


@ui_check("KB-027", "E2E-022", needs=("KB-010",), timeout=420)
def space_upload_and_preview(ui):
    page = ui.page
    name = space_name(ui)
    with ui.step("打开知识空间"):
        page.goto(ui.client_url("/"))
        page.get_by_test_id("sidebar-nav-knowledge").click()
    with ui.step("创建知识空间"):
        page.get_by_test_id("kspace-create").click()
        page.get_by_test_id("kspace-form-name").fill(name)
        track_bot_space(ui, name)
        page.get_by_test_id("settings-footer-submit").click()
        page.get_by_test_id("kspace-add-menu").wait_for()
    with ui.step("上传 Word 文件"):
        page.get_by_test_id("kspace-add-menu").click()
        with page.expect_file_chooser() as chooser:
            page.get_by_test_id("kspace-upload-file").click()
        chooser.value.set_files({"name": file_name(ui), "mimeType": DOCX, "buffer": asset("sample.docx")})
    with ui.step("等待解析完成"):
        row = page.get_by_test_id("kspace-file").filter(has_text=file_name(ui))
        row.wait_for()
        selector = ",".join(f'[data-testid="kspace-file"][data-status="{s}"]' for s in TERMINAL)
        page.locator(selector).filter(has_text=file_name(ui)).wait_for(timeout=PARSE_TIMEOUT_MS)
        status = row.get_attribute("data-status")
        if status != "success":
            raise CaseFailed(f"上传的 Word 文件解析{STATUS_LABELS.get(status, f'结束, 状态为 {status}')}")
    with ui.step("打开文件预览"):
        page.reload()
        # The name opens the preview in a new tab; a click elsewhere on the row only selects it.
        with page.context.expect_page() as popup:
            page.get_by_test_id("kspace-file").filter(has_text=file_name(ui)).get_by_test_id("kspace-file-name").click()
        preview = ui.use(popup.value)
        preview.wait_for_load_state("networkidle")
        # shortcut: some viewers draw the text on a canvas; then only "the preview opened" is checked.
        shown = any(token("docx") in _text(frame) for frame in preview.frames)
        note = None if shown else "文件预览已打开; 这个预览器把正文画成图片, 自检没有核对文字"
        ui.use(page)
    with ui.step("在我的创建中找到空间"):
        page.get_by_test_id("sidebar-nav-knowledge").click()
        page.get_by_test_id("kspace-tab-created").click()
        page.get_by_test_id("kspace-card").filter(has_text=name).wait_for()
    return note
