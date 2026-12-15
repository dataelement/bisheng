# ruff: noqa: RUF001
"""Per-call disposable execution views over the fenced workspace backend."""

import asyncio
import copy
import shutil
import tempfile
import threading
from hashlib import sha256
from pathlib import Path
from threading import RLock

from pydantic import BaseModel, Field, PrivateAttr

from bisheng_langchain.gpts.tools.code_interpreter.tool import CodeInterpreterTool

NO_EXECUTOR_NOTICE = "本次没有可用的代码执行器，技能脚本未执行，结果可能不完整。"


class AssistantCodeArguments(BaseModel):
    python_code: str
    skill_id: int | None = Field(default=None, description="Configured skill ID; required when skill names collide")


class AssistantCodeTool(CodeInterpreterTool):
    name: str = "bisheng_code_interpreter"
    description: str = "Execute Python in the current assistant workspace. Use relative paths; skill and input files are read-only. Save changed files under output/."
    args_schema: type[BaseModel] = AssistantCodeArguments
    executor: object = Field(exclude=True)
    bridge: object = Field(exclude=True)
    _call_lock: object = PrivateAttr(default_factory=threading.Lock)

    def _run(self, python_code: str, skill_id: int | None = None, timeout_s: int | None = None):
        try:
            with self._call_lock:
                bridge = self.bridge.for_skill(skill_id)
                if self.executor is None:
                    return {"exitcode": 1, "log": NO_EXECUTOR_NOTICE, "file_list": []}
                self.executor.workspace_io = bridge
                try:
                    return self.executor.run(python_code, **self._run_options(timeout_s))
                finally:
                    self.executor.close()
        except Exception as exc:
            from bisheng.common.services.failure_context import FailureContextAdapter

            return {"exitcode": 1, "log": FailureContextAdapter.safe_detail(exc), "file_list": []}

    async def _arun(self, python_code: str, skill_id: int | None = None, timeout_s: int | None = None):
        return await asyncio.to_thread(self._run, python_code, skill_id, timeout_s)


def bind_assistant_executor(tool, backend):
    target = getattr(tool, "tool_instance", tool)
    executor = getattr(target, "executor", None)
    if executor is not None:
        # Keep stop-confirmation state across calls, with a disposable lease/view
        # for each call. Billing stays on the owning ToolExecutor wrapper.
        executor = copy.copy(executor)
        executor.local_sync_path = None
        executor.workspace_prefix = f"assistant-workspace/{backend.run.tenant_id}/{backend.run.workspace_id}"
        executor._run_entry = None
        executor._run_lock = threading.Lock()
        for flag in ("keep_run_dir", "keep_session", "keep_sandbox", "collect_deliverables"):
            setattr(executor, flag, False)
        if hasattr(executor, "sandbox"):
            executor.sandbox = None
            executor._pushed_md5 = {}
        if hasattr(executor, "_forget_lease"):
            executor._forget_lease()
            executor._md5_index = {}
    replacement = AssistantCodeTool(
        executor=executor,
        bridge=ExecutorBridge(backend),
        max_runtime_s=getattr(target, "max_runtime_s", None),
    )
    environment = getattr(replacement.executor, "description", "")
    if isinstance(environment, str) and environment:
        replacement.description = environment + "\n\n" + replacement.description
    if target is tool:
        return replacement
    return tool.model_copy(
        update={
            "tool_instance": replacement,
            "args_schema": replacement.args_schema,
            "description": replacement.description,
        }
    )


class ExecutorBridge:
    def __init__(self, backend, *, skill_id=None):
        self.backend, self.skill_id = backend, skill_id
        self.active_calls = {}
        self._lock = RLock()

    def for_skill(self, skill_id):
        ids = {int(path.split("/")[2]) for path in self.backend.skill_files if path.startswith("skills/by-id/")}
        if skill_id is not None and (type(skill_id) is not int or skill_id not in ids):
            raise ValueError("skill_id must identify a configured skill")
        return ExecutorBridge(self.backend, skill_id=skill_id)

    def prepare(self, call_id):
        self.backend.check_live()
        unresolved = [ids for ids in self.backend.ambiguous_skills.values() if self.skill_id not in ids]
        if unresolved:
            raise ValueError("Same-named skills require an explicit skill_id for this code call")
        root = Path(tempfile.mkdtemp(prefix="bisheng-assistant-exec-"))
        state = {"root": root, "staged": {}, "previous": {}, "failed": False}
        with self._lock:
            if call_id in self.active_calls:
                shutil.rmtree(root)
                raise ValueError("Execution call already prepared")
            self.active_calls[call_id] = state
        try:
            for path in {**self.backend.committed, **self.backend.writes}:
                data = self.backend._materialize(path)
                if data is None:
                    raise FileNotFoundError(path)
                self._copy(root, path, data, readonly=self.backend._readonly(path))
            # Code alone may read skill secrets. The model's file tools continue
            # to use the backend's secret guard, never this disposable directory.
            for path, source in self.backend.skill_files.items():
                data = source.read_bytes() if isinstance(source, Path) else source
                self._copy(root, path, data, readonly=True)
            aliases = dict(self.backend.skill_aliases)
            for name, ids in self.backend.ambiguous_skills.items():
                if self.skill_id in ids:
                    aliases[f"skills/{name}"] = f"skills/by-id/{self.skill_id}/{name}"
            for alias, target in aliases.items():
                for path, source in self.backend.skill_files.items():
                    if path.startswith(target + "/"):
                        data = source.read_bytes() if isinstance(source, Path) else source
                        self._copy(root, alias + path[len(target) :], data, readonly=True)
            self.backend.check_live()
            return str(root)
        except Exception:
            self.release(call_id)
            raise

    @staticmethod
    def _copy(root, path, data, *, readonly):
        target = root / path
        if not target.resolve().is_relative_to(root.resolve()):
            raise ValueError("Invalid workspace path")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if readonly:
            target.chmod(0o444)

    def stage_file(self, relative_path, content, call_id):
        state = self.active_calls[call_id]
        try:
            path = self.backend._ws_rel(relative_path)
            if self.backend._readonly(path):
                raise ValueError("Input and skill files are read-only; save a new output file")
            with self.backend._write_lock:
                state["previous"].setdefault(path, self.backend.writes.get(path))
                record = self.backend.put_file(path, content)
                state["staged"][path] = record
            return {"path": path, "content_hash": sha256(content).hexdigest(), "size": len(content)}
        except Exception:
            state["failed"] = True
            raise

    def release(self, call_id):
        with self._lock:
            state = self.active_calls.pop(call_id, None)
        if state is None:
            return
        if state["failed"]:
            with self.backend._write_lock:
                for path, record in state["staged"].items():
                    if self.backend.writes.get(path) is record:
                        old = state["previous"][path]
                        if old is None:
                            self.backend.writes.pop(path, None)
                        else:
                            self.backend.writes[path] = old
        shutil.rmtree(state["root"], ignore_errors=True)
