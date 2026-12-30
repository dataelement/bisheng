from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng.workflow.graph.graph_state import GraphState
from bisheng_langchain.gpts.tools.image_generation.tool import ImageGenerationError


def _node():
    return SimpleNamespace(
        graph_state=GraphState(),
        id="tool_1",
        workflow_id="flow",
        current_step=0,
        user_id=42,
        callback_manager=SimpleNamespace(unique_id="exec"),
        node_params={"image_refs": ["input_b.dialog_image_files", "input_a.dialog_image_files"]},
    )


def test_workflow_preserves_variable_and_member_order_and_rejects_empty(monkeypatch):
    from bisheng.workflow.nodes.tool import image_files

    node = _node()
    node.graph_state.set_variable("input_b", "dialog_image_files", ["b1.png", "b2.png"])
    node.graph_state.set_variable("input_a", "dialog_image_files", ["a1.png"])
    for key in node.node_params["image_refs"]:
        node.graph_state._file_outputs[key] = (image_files.digest(node.graph_state.get_variable_by_str(key)), None)
    monkeypatch.setattr(image_files, "signed_source", lambda value: value)
    session = image_files.workflow_session(node)
    assert session.inputs == ["b1.png", "b2.png", "a1.png"]
    node.graph_state.set_variable("input_a", "dialog_image_files", [])
    with pytest.raises(ImageGenerationError):
        image_files.workflow_session(node)


def test_output_files_and_downstream_cross_run_isolation(monkeypatch):
    from bisheng.workflow.nodes.tool import image_files

    storage = Mock(tmp_bucket="tmp", get_share_link_sync=Mock(return_value="/signed"))
    monkeypatch.setattr(image_files, "get_minio_storage_sync", lambda: storage)
    node = _node()
    node.node_params = {}
    session = image_files.workflow_session(node)
    result = session.publish("op", [(b"abc", "image/png")])
    node.graph_state.set_variable("tool_1", "result_images", result)
    assert "signed" not in str(result)
    assert [f["path"] for f in image_files.result_files(node, "tool_1.result_images")] == ["/signed"]
    another = _node()
    another.graph_state.set_variable("tool_1", "result_images", result)
    with pytest.raises(ImageGenerationError):
        image_files.result_files(another, "tool_1.result_images")


def test_assistant_generated_links_are_private_and_version_pinned(monkeypatch):
    from bisheng.workflow.nodes.tool import image_files

    node = _node()
    signed = "/photos/a.png?X-Amz-Signature=secret"
    file = {"file_name": "a.png", "file_id": "photo", "content_hash": "abc"}
    safe = image_files.record_delivery(node, "out", f"a.png {signed}", [file])
    assert safe == "a.png"
    var = "tool_1.out_deliverables"
    node.graph_state.set_variable(node.id, "out_deliverables", safe)
    assert "secret" not in node.graph_state.model_dump_json()
    assert image_files.upstream_files(node, var, "one") == [{**file, "file_url": signed}]
    monkeypatch.setattr(image_files, "download_signed_reference", Mock(return_value=Mock(read=Mock(return_value=b"x"))))
    monkeypatch.setattr(image_files, "get_minio_storage_sync", Mock())
    node.node_params["image_refs"] = [var]
    session = image_files.workflow_session(node)
    with pytest.raises(ImageGenerationError, match="版本"):
        list(session._read(session.refs))
    unrelated = _node()
    unrelated.graph_state.set_variable(node.id, "out_deliverables", safe)
    with pytest.raises(ImageGenerationError):
        image_files.upstream_files(unrelated, var, "one")


def test_arbitrary_variables_cannot_be_bound_as_assistant_image_inputs():
    from bisheng.workflow.nodes.tool import image_files

    node = _node()
    node.graph_state.set_variable("input", "prompt", ["http://arbitrary.example/original.png"])
    with pytest.raises(ImageGenerationError):
        image_files.upstream_files(node, "input.prompt", "one")
