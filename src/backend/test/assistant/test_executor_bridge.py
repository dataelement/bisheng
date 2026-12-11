"""All executor modes stage private bytes; none publish assistant URLs."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng.assistant.domain.schemas.runtime import WorkspaceRun
from bisheng.assistant.domain.services.executor_bridge import ExecutorBridge
from bisheng.assistant.domain.services.workspace_backend import AssistantWorkspaceBackend
from bisheng_langchain.gpts.tools.code_interpreter.container_executor import ContainerExecutor
from bisheng_langchain.gpts.tools.code_interpreter.e2b_executor import E2bCodeExecutor
from bisheng_langchain.gpts.tools.code_interpreter.local_executor import LocalExecutor


@pytest.fixture
def backend(tmp_path):
    objects = {}
    store = SimpleNamespace(put=lambda key, data: objects.__setitem__(key, data), get=objects.get)
    return AssistantWorkspaceBackend(
        run=WorkspaceRun("workspace", "run", 1, 101),
        store=store,
        committed=[],
        check_live=lambda: None,
        file_dir=tmp_path / "cache",
    )


def test_executor_binding_keeps_available_libraries_and_environment_boundary(backend):
    from bisheng.assistant.domain.services.executor_bridge import bind_assistant_executor

    original = SimpleNamespace(executor=SimpleNamespace(description="Use pandas/openpyxl; offline, no pip install."))
    bound = bind_assistant_executor(original, backend)
    assert "pandas/openpyxl" in bound.description and "no pip install" in bound.description
    assert "read-only" in bound.description and "output/" in bound.description


@pytest.mark.parametrize("kind", [LocalExecutor, ContainerExecutor])
def test_private_port_skips_root_relocation_and_all_old_publishers(kind, backend, tmp_path):
    bridge = ExecutorBridge(backend)
    executor = kind(minio=None, workspace_io=bridge)
    executor.upload_minio = Mock(side_effect=AssertionError("legacy publish"))
    executor.sync_to_workspace = Mock(side_effect=AssertionError("legacy mirror"))
    executor._relocate_root_files = Mock(side_effect=AssertionError("legacy relocation"))

    def execute(code, root, lang):
        Path(root, "report.txt").write_text("result")
        return 0, "ok", ""

    executor._execute_in_dir = execute
    code, _logs, files = executor.run_with_dir("ignored", str(tmp_path), "python")
    assert code == 0 and files[0]["path"] == "report.txt"
    assert "http" not in str(files)
    assert backend._materialize("report.txt") == b"result"
    assert not bridge.active_calls


def test_readonly_input_changes_fail_and_release_view(backend, tmp_path):
    backend.put_file("uploads/original.csv", b"original", trusted=True, role="input")
    bridge = ExecutorBridge(backend)
    executor = LocalExecutor(minio=None, workspace_io=bridge)

    def execute(code, root, lang):
        source = Path(root, "uploads/original.csv")
        source.chmod(0o600)
        source.write_bytes(b"changed")
        return 0, "", ""

    executor._execute_in_dir = execute
    with pytest.raises(ValueError, match="read-only"):
        executor.run_with_dir("ignored", str(tmp_path), "python")
    assert backend._materialize("uploads/original.csv") == b"original"
    assert not bridge.active_calls


def test_skill_view_preserves_package_bytes_and_resolves_collision_per_call(backend):
    backend.skill_files = {
        "skills/by-id/1/report/scripts/create.py": b"open('skills/report/template.xlsx', 'rb')",
        "skills/by-id/1/report/template.xlsx": b"ZIP1",
        "skills/by-id/2/report/template.xlsx": b"ZIP2",
    }
    backend.ambiguous_skills = {"report": [1, 2]}
    bridge = ExecutorBridge(backend)
    with pytest.raises(ValueError, match="skill_id"):
        bridge.prepare("missing")
    one, two = bridge.for_skill(1), bridge.for_skill(2)
    root1, root2 = Path(one.prepare("one")), Path(two.prepare("two"))
    try:
        assert (root1 / "skills/report/template.xlsx").read_bytes() == b"ZIP1"
        assert (root2 / "skills/report/template.xlsx").read_bytes() == b"ZIP2"
        assert (root1 / "skills/by-id/1/report/scripts/create.py").read_bytes() == backend.skill_files[
            "skills/by-id/1/report/scripts/create.py"
        ]
    finally:
        one.release("one")
        two.release("two")
    with pytest.raises(ValueError, match="configured"):
        bridge.for_skill(99)


def test_e2b_copy_out_uses_private_port_and_inline_images_do_not_upload(backend):
    bridge = ExecutorBridge(backend)
    executor = E2bCodeExecutor(api_key="test", minio=None, workspace_io=bridge, keep_sandbox=False)
    executor._assistant_call_id = "e2b"
    bridge.prepare("e2b")
    executor.sandbox = SimpleNamespace(files=SimpleNamespace(read=lambda *a, **k: b"result"))
    executor._walk_sandbox = lambda: [SimpleNamespace(path="output/report.txt", size=6, modified_time=1)]
    executor._publish_product = Mock(side_effect=AssertionError("legacy publish"))
    executor.upload_minio = Mock(side_effect=AssertionError("legacy image publish"))
    executor.collect_deliverables = True
    try:
        results = executor._copy_out({}, publish=True, file_list=[])
        assert results[0]["path"] == "output/report.txt"
        executor.parse_results(
            [
                SimpleNamespace(
                    text=None, html=None, markdown=None, svg=None, png="aGVsbG8=", jpeg=None, json=None, data=None
                )
            ]
        )
        assert backend._materialize("output/report.txt") == b"result"
        assert any(name.endswith(".png") for name in backend.writes)
    finally:
        bridge.release("e2b")
    assert not bridge.active_calls
