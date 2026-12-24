"""E2E-065: the super administrator builds the smallest workflow on the canvas, debugs the LLM node, runs it and takes it online.

Acts as the admin who started the run. A blank workflow holds only the start node, so input, LLM,
output and end are dragged from the palette and wired start → input → LLM → output → end;
variables are inserted through the "{x}" picker. The canvas is zoomed out first so that the five
nodes fit side by side in one row of the 1440 px viewport without covering each other's handles. The workflow
is named ``<prefix>_ui_workflow`` and deleted at run end. Node ids are ``<type>_<random>``,
so the variable picker is matched by testid prefix.
"""

from itertools import pairwise

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks._common import REPLY_TIMEOUT, by_prefix, track_admin_app, wait_reply
from bisheng.selfcheck.ui_checks.ctx import CaseFailed
from bisheng.selfcheck.ui_checks.round1_assistant_build import find_in_build_list, open_template

CHAIN = ("start", "input", "llm", "output", "end")
NODE_LABELS = {"start": "开始", "input": "输入", "llm": "大模型", "output": "输出", "end": "结束"}
# Slot of each new node, in node widths from the start node: output and end left of it, input and LLM right.
SLOTS = {"output": -2, "end": -1, "input": 1, "llm": 2}
SLOT_STEP = 1.6
# Zoomed-out node width that lets four slots fit around the start node.
MAX_NODE_WIDTH = 150
MAX_ZOOM_CLICKS = 6
RUN_TIMEOUT_MS = 120_000


def _node(page, node_type: str):
    return page.get_by_test_id(f"flow-node-{node_type}").first


def _connect(page, source: str, target: str) -> None:
    start = _node(page, source).get_by_test_id("flow-handle-source").bounding_box()
    end = _node(page, target).get_by_test_id("flow-handle-target").bounding_box()
    if not start or not end:
        raise CaseFailed(f"画布上找不到「{NODE_LABELS[source]}」或「{NODE_LABELS[target]}」节点的连线点")
    page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
    page.mouse.down()
    page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=10)
    page.mouse.up()


def _zoom_out(page) -> dict:
    """Click "zoom out" until the start node is narrow enough; return its box."""
    start = _node(page, "start")
    box = start.bounding_box()
    for _ in range(MAX_ZOOM_CLICKS):
        if box and box["width"] <= MAX_NODE_WIDTH:
            break
        page.get_by_test_id("flow-zoom-out").click()
        page.wait_for_timeout(500)  # the zoom animates for 300 ms
        box = start.bounding_box()
    if not box or box["width"] > MAX_NODE_WIDTH:
        raise CaseFailed("画布缩到最小后「开始」节点仍然太宽, 放不下其他节点")
    return box


def _drop_nodes(page) -> None:
    start = _zoom_out(page)
    canvas = page.get_by_test_id("flow-canvas")
    frame = canvas.bounding_box()
    step = start["width"] * SLOT_STEP
    # Below the node headers, clear of the palette tooltips at the top of the sidebar.
    y = start["y"] + start["height"] * 0.4 - frame["y"]
    for node_type, slot in SLOTS.items():
        x = start["x"] + slot * step - frame["x"]
        page.get_by_test_id(f"flow-palette-{node_type}").drag_to(canvas, target_position={"x": x, "y": y})
        _node(page, node_type).wait_for()


def _insert_var(page, node_type: str, param: str, from_type: str, var: str) -> None:
    field = _node(page, node_type).get_by_test_id(f"flow-param-{param}")
    field.get_by_test_id("flow-var-insert").click()
    by_prefix(page, f"flow-var-node-{from_type}_").first.click()
    page.get_by_test_id(f"flow-var-item-{var}").first.click()
    page.keyboard.press("Escape")


def _is_save(response) -> bool:
    return response.request.method == "PUT" and "/api/v1/workflow/versions/" in response.url


@ui_check("APP-036", "E2E-065", needs=("APP-015", "APP-016", "APP-017"), timeout=360)
def workflow_build_and_publish(ui):
    page = ui.admin_page
    name = ui.name("ui_workflow")
    with ui.step("新建自定义工作流"):
        open_template(page, ui, "app-template-type-workflow")
        page.get_by_test_id("app-create-name").fill(name)
        track_admin_app(ui, "workflow", name)
        page.get_by_test_id("app-create-submit").click()
        _node(page, "start").wait_for()
    with ui.step("拖入输入、大模型、输出、结束节点"):
        _drop_nodes(page)
    with ui.step("连线"):
        for source, target in pairwise(CHAIN):
            _connect(page, source, target)
    with ui.step("设置大模型和输出节点的变量"):
        _insert_var(page, "llm", "user_prompt", "input", "user_input")
        # The canvas keys the output node's message field "message"; "output_msg" is only the run-log name.
        _insert_var(page, "output", "message", "llm", "output")
    with ui.step("单独运行大模型节点"):
        # Select the node first, as a user does: a click on its toolbar would otherwise change the selection
        # while the run's preflight compares the node, and the run is refused as "changed".
        _node(page, "llm").click(position={"x": 24, "y": 8})
        _node(page, "llm").hover()
        page.get_by_test_id("flow-node-run").filter(visible=True).click()
        page.get_by_test_id("flow-run-node-input").first.fill("用一句话介绍你自己")
        page.get_by_test_id("flow-run-node-submit").click()
        page.get_by_test_id("flow-run-node-results").wait_for(timeout=RUN_TIMEOUT_MS)
        page.keyboard.press("Escape")
    with ui.step("保存"):
        # A finished save remounts the canvas, which closes a preview opened meanwhile: wait for the save.
        with page.expect_response(_is_save) as saved:
            page.get_by_test_id("flow-save").click()
        body = saved.value.json() if saved.value.ok else {}
        if body.get("status_code") != 200:
            raise CaseFailed(f"保存工作流失败: {body.get('status_message') or f'HTTP {saved.value.status}'}")
    with ui.step("整体运行"):
        page.get_by_test_id("flow-run").click()
        preview = page.get_by_test_id("flow-preview")
        preview.wait_for()
        messages = preview.get_by_test_id("flow-preview-messages")
        before = messages.inner_text() if messages.count() else ""
        preview.get_by_test_id("chat-composer-input").fill("你好")
        preview.get_by_test_id("chat-composer-send").click()
        wait_reply(page, messages, before, REPLY_TIMEOUT)
        page.get_by_test_id("flow-preview-close").click()
    with ui.step("上线"):
        page.get_by_test_id("flow-online").click()
        page.get_by_test_id("flow-online").wait_for(state="hidden", timeout=30_000)
    with ui.step("在应用列表找到工作流"):
        find_in_build_list(page, ui, name)
    return None
