"""The MCP tool layer depends on the facade signatures by keyword.

The facade is not frozen by the REST contract test, so a missing keyword
argument in a tool handler would only surface at runtime as a TypeError,
which the MCP server turns into a generic -32603. These tests pin the
contract between the two layers.
"""

import ast
import inspect
from pathlib import Path

import pytest

from bisheng.open_mcp import application
from bisheng.open_mcp.tools import file as file_tools
from bisheng.open_mcp.tools import knowledge as knowledge_tools

TOOLS_DIR = Path(file_tools.__file__).parent


def _facade_calls():
    """Yield (module, function name, call node) for every application.* call."""
    for path in sorted(TOOLS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            if not isinstance(func.value, ast.Name) or func.value.id != "application":
                continue
            yield path.name, func.attr, node


def _required_keywords(func):
    return {
        name
        for name, param in inspect.signature(func).parameters.items()
        if param.kind is inspect.Parameter.KEYWORD_ONLY and param.default is inspect.Parameter.empty
    }


def test_every_tool_call_passes_all_required_facade_keywords():
    mismatches = []
    for module, name, node in _facade_calls():
        facade = getattr(application, name, None)
        if facade is None or not inspect.isfunction(facade):
            continue
        provided = {keyword.arg for keyword in node.keywords if keyword.arg}
        missing = _required_keywords(facade) - provided
        if missing:
            mismatches.append(f"{module}: {name}() missing {sorted(missing)}")
    assert not mismatches, mismatches


def test_the_tool_layer_only_calls_facade_functions():
    unknown = []
    for module, name, _node in _facade_calls():
        if not hasattr(application, name):
            unknown.append(f"{module}: {name}")
    assert not unknown, unknown


@pytest.mark.parametrize("name", sorted(n for n in dir(application) if not n.startswith("_")))
def test_facade_functions_keep_their_keyword_only_signature(name):
    """The facade is called by keyword only; a positional parameter would be a
    silent trap for the tool layer."""
    func = getattr(application, name)
    if not inspect.isfunction(func) or func.__module__ != application.__name__:
        return
    for param in inspect.signature(func).parameters.values():
        assert param.kind is not inspect.Parameter.POSITIONAL_ONLY, name
