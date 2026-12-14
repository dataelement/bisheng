import asyncio
import itertools
import os
import sys
from typing import Any

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field, create_model

from bisheng.common.errcode.sandbox import SandboxExecTimeoutError, SandboxTerminationUnknownError

CODE_BLOCK_PATTERN = r"```(\w*)\n(.*?)\n```"
DEFAULT_TIMEOUT = 600
WIN32 = sys.platform == "win32"
PATH_SEPARATOR = (WIN32 and "\\") or "/"
WORKING_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "extensions")
TIMEOUT_MSG = "Timeout"
UNKNOWN = "unknown"


def infer_lang(code):
    """infer the language for the code.
    TODO: make it robust.
    """
    if code.startswith("python ") or code.startswith("pip") or code.startswith("python3 "):
        return "sh"

    # check if code is a valid python code
    try:
        compile(code, "test", "exec")
        return "python"
    except SyntaxError:
        # not a valid python code
        return UNKNOWN


def head_file(path: str, n: int) -> list[str]:
    """Get the first n lines of a file."""
    try:
        with open(path) as f:
            return [str(line) for line in itertools.islice(f, n)]
    except Exception:
        return []


class CodeInterpreterToolArguments(BaseModel):
    """Arguments for the BearlyInterpreterTool."""

    python_code: str = Field(
        ...,
        examples=["print('Hello World')"],
        description=(
            "The pure python script to be evaluated. "
            "The contents will be in main.py. "
            "It should not be in markdown format."
        ),
    )


class CodeInterpreterTool(BaseTool):
    """Tool for evaluating python code in native environment."""

    name: str = "bisheng_code_interpreter"
    description: str = "code interpreter"
    args_schema: type[BaseModel] = CodeInterpreterToolArguments
    executor: Any = None
    max_runtime_s: int | None = None

    def model_post_init(self, context: Any) -> None:
        super().model_post_init(context)
        if self.max_runtime_s is not None:
            self.args_schema = create_model(
                CodeInterpreterToolArguments.__name__,
                __base__=CodeInterpreterToolArguments,
                timeout_s=(
                    int | None,
                    Field(
                        default=None,
                        strict=True,
                        gt=0,
                        description=f"Script time limit in seconds. At most {self.max_runtime_s} seconds. "
                        "Omit to use that limit. You may request a shorter time.",
                    ),
                ),
            )

    def _run_options(self, timeout_s: int | None) -> dict:
        if self.max_runtime_s is None:
            return {}
        return {"timeout": min(timeout_s or self.max_runtime_s, self.max_runtime_s)}

    def _run(self, python_code: str, timeout_s: int | None = None) -> dict:
        try:
            return self.executor.run(python_code, **self._run_options(timeout_s))
        except (SandboxExecTimeoutError, SandboxTerminationUnknownError) as exc:
            return {"exitcode": 1, "log": str(exc), "file_list": []}

    async def _arun(self, python_code: str, timeout_s: int | None = None) -> dict:
        # Serialization of calls on one workspace lives in the executor, not on
        # this object: deep agents shallow-copy tools and share the executor.
        arun = getattr(self.executor, "arun", None)
        if arun is None:
            return await asyncio.to_thread(self._run, python_code, timeout_s)
        try:
            return await arun(python_code, **self._run_options(timeout_s))
        except (SandboxExecTimeoutError, SandboxTerminationUnknownError) as exc:
            return {"exitcode": 1, "log": str(exc), "file_list": []}

    def close(self) -> None:
        self.executor.close()
