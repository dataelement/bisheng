import importlib.abc
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

root = Path.cwd()
sys.path.insert(0, str(root))
repo = subprocess.check_output(
    ["git", "rev-parse", "--show-toplevel"], text=True
).strip()
paths = subprocess.check_output(
    [
        "git",
        "-C",
        repo,
        "diff",
        "--name-only",
        "--",
        "src/backend/bisheng",
        "src/backend/bisheng_langchain",
    ],
    text=True,
).splitlines()
modules = {}
for path in paths:
    if not path.endswith(".py"):
        continue
    relative = path.removeprefix("src/backend/")
    package = relative.endswith("/__init__.py")
    name = (
        relative.removesuffix("/__init__.py").replace("/", ".")
        if package
        else relative[:-3].replace("/", ".")
    )
    modules[name] = (path, package)
modules["test.assistant.memory_support"] = (
    "src/backend/test/assistant/memory_support.py",
    False,
)
modules.pop("bisheng.common.chat", None)
for leaf in ["client", "manager", "clients.base", "clients.workflow_client", "clients"]:
    path = (
        "src/backend/bisheng/common/chat/"
        + leaf.replace(".", "/")
        + (("/__init__.py") if leaf == "clients" else ".py")
    )
    modules["bisheng.chat_session.application.chat." + leaf] = (path, leaf == "clients")


class Baseline(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in modules:
            return importlib.util.spec_from_loader(
                fullname, self, is_package=modules[fullname][1]
            )

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        path, package = modules[module.__name__]
        filename = str(root / path.removeprefix("src/backend/"))
        module.__file__ = filename
        if package:
            module.__path__ = [str(Path(filename).parent)]
        source = subprocess.check_output(
            ["git", "-C", repo, "show", "HEAD:" + path], text=True
        )
        source = (
            source.replace(
                "bisheng.common.chat.clients",
                "bisheng.chat_session.application.chat.clients",
            )
            .replace(
                "bisheng.common.chat.client",
                "bisheng.chat_session.application.chat.client",
            )
            .replace(
                "bisheng.common.chat.manager",
                "bisheng.chat_session.application.chat.manager",
            )
        )
        exec(compile(source, filename, "exec"), module.__dict__)


sys.meta_path.insert(0, Baseline())
raise SystemExit(pytest.main(sys.argv[1:]))
