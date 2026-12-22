"""Code that is not valid Python goes back to the model as a SyntaxError and never runs.

The container executor used to hand it to ``sh`` (the model saw ``import: not found``)
and the local one raised ``NotImplementedError: unknown not recognized in code execution``.
"""

from __future__ import annotations

import pytest
from fake_runner import FakeRunnerClient

from bisheng_langchain.gpts.tools.code_interpreter.container_executor import ContainerExecutor
from bisheng_langchain.gpts.tools.code_interpreter.local_executor import LocalExecutor

# The matplotlib import makes the font hook insert lines; the reported line must not move.
BROKEN = 'import matplotlib\nimport os\nprint("a"'


@pytest.fixture(params=["container", "local"])
def executor(request, tmp_path):
    if request.param == "local":
        return LocalExecutor(minio={}, local_sync_path=str(tmp_path))
    fake = FakeRunnerClient()
    fake.add_replica("http://runner-a:8080")
    return ContainerExecutor(
        minio={}, endpoints=["http://runner-a:8080"], token="test-token", client=fake, local_sync_path=str(tmp_path)
    )


def test_syntax_error_is_returned_with_its_line(executor):
    result = executor.run(BROKEN)

    assert result["exitcode"] == 1
    assert 'File "main.py", line 3' in result["log"]
    assert "SyntaxError: '(' was never closed" in result["log"]
    if isinstance(executor, ContainerExecutor):
        assert executor.client.calls == []


def test_shell_command_points_to_subprocess(executor):
    result = executor.run("ls -la output/")

    assert result["exitcode"] == 1
    assert "subprocess.run" in result["log"]
