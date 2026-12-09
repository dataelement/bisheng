"""E2E-003: the model management page shows a usable chat model and a usable embedding model.

Rows already marked available pass without a call. For a type with no available row the case
clicks "update status" on up to ``MAX_VERIFY`` rows of that type, as the acceptance step does;
that only refreshes the status column. Status is read from ``data-status`` (0 = available).
"""

from playwright.sync_api import expect

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

TYPES = ("llm", "embedding")
AVAILABLE = "0"
MAX_VERIFY = 3
VERIFY_TIMEOUT_MS = 60_000


def _rows(page, model_type: str):
    rows = page.get_by_test_id("model-row")
    return [
        rows.nth(i)
        for i in range(rows.count())
        if rows.nth(i).get_by_test_id("model-row-type").inner_text().strip() == model_type
    ]


def _available(rows) -> bool:
    return any(row.get_by_test_id("model-row-status").get_attribute("data-status") == AVAILABLE for row in rows)


@ui_check("MDL-032", "E2E-003", needs=("MDL-003", "MDL-004"), timeout=240)
def models_show_available(ui):
    page = ui.admin_page
    with ui.step("打开模型管理"):
        page.goto(ui.platform_url("/build/apps"))
        page.get_by_test_id("nav-model").click()
        page.get_by_test_id("model-tab-management").click()
        page.get_by_test_id("model-provider").first.wait_for()
    with ui.step("展开全部服务商"):
        toggles = page.get_by_test_id("model-provider-toggle")
        for i in range(toggles.count()):
            if toggles.nth(i).get_attribute("aria-expanded") != "true":
                toggles.nth(i).click()
    missing = []
    for model_type in TYPES:
        with ui.step(f"确认 {model_type} 模型可用"):
            rows = _rows(page, model_type)
            if not rows:
                missing.append(f"没有 {model_type} 类型的模型")
                continue
            if _available(rows):
                continue
            for row in rows[:MAX_VERIFY]:
                verify = row.get_by_test_id("model-row-verify")
                if verify.count() == 0:
                    continue
                verify.click()
                # The button stays disabled while the model is being called.
                expect(verify).to_be_enabled(timeout=VERIFY_TIMEOUT_MS)
            if not _available(_rows(page, model_type)):
                missing.append(f"{model_type} 类型的模型更新状态后仍不可用")
    if missing:
        raise CaseFailed("；".join(missing) + "。请在模型管理页查看模型的报错说明")  # noqa: RUF001
    return None
