"""F027: every module this feature adds must have resolvable `bisheng.*` imports.

Why a static check and not just unit tests: the submit-time quota pre-check
imports its collaborators *inside* the function, and the application suites stub
that whole function out — so a wrong module path there was invisible to every
test and only surfaced as a 500 when a viewer pressed "申请上传".

This walks the F027 modules, resolves each `from bisheng… import X` the way the
interpreter would at call time, and fails if the module or the name is missing.
Cheap, and it covers the lazy-import branches that no single test happens to hit.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]  # …/src/backend

F027_MODULES = (
    "bisheng/knowledge/domain/models/knowledge_upload_approval.py",
    "bisheng/knowledge/domain/repositories/upload_approval_repository.py",
    "bisheng/knowledge/application/upload_approval_staging.py",
    "bisheng/knowledge/application/upload_approval_submit.py",
    "bisheng/knowledge/application/upload_approval_execution.py",
    "bisheng/knowledge/api/endpoints/knowledge_upload_request.py",
    "bisheng/approval/domain/services/knowledge_space_upload_scenario_handler.py",
    "bisheng/worker/knowledge/upload_approval_cleanup.py",
)


def _bisheng_imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("bisheng"):
            yield node.lineno, node.module, [alias.name for alias in node.names]
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("bisheng"):
                    yield node.lineno, alias.name, []


def _resolves(module: str, name: str) -> bool:
    try:
        resolved = importlib.import_module(module)
    except Exception:
        return False
    if name == "*":
        return True
    if hasattr(resolved, name):
        return True
    # `from pkg import submodule` also works when only the submodule exists.
    try:
        importlib.import_module(f"{module}.{name}")
    except Exception:
        return False
    return True


@pytest.mark.parametrize("relative", F027_MODULES)
def test_every_bisheng_import_resolves(relative: str):
    path = BACKEND / relative
    assert path.is_file(), f"{relative} is listed but does not exist"

    broken = [
        f"{relative}:{lineno} -> from {module} import {name!r}"
        for lineno, module, names in _bisheng_imports(path)
        for name in (names or [None])
        if not _resolves(module, name or "*")
    ]

    assert broken == [], "unresolvable imports:\n" + "\n".join(broken)


def test_a_nonexistent_module_would_be_caught():
    """Sanity check on the guard itself — a green test must mean something."""
    assert _resolves("bisheng.knowledge.domain.services.knowledge_space_quota", "*") is False
