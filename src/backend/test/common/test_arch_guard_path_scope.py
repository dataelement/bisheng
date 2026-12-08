"""C1 protects infrastructure roots; workflow/common is business code."""

import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("module,violation", [("common", True), ("core", True), ("workflow/common", False)])
def test_infrastructure_guard_uses_module_roots(tmp_path, module, violation):
    source = tmp_path / "bisheng" / module / "example.py"
    source.parent.mkdir(parents=True)
    source.write_text("from bisheng.knowledge.domain.models.knowledge import Knowledge\n")
    guard = Path(__file__).resolve().parents[4] / "scripts" / "arch-guard.sh"
    result = subprocess.run(["bash", str(guard), str(source)], capture_output=True, text=True, check=True)
    assert ("RULE-1 VIOLATION" in result.stdout) is violation
