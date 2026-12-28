import base64
import hashlib
import os
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from e2b.api import ApiClient, handle_api_exception
from e2b.api.client.api.sandboxes import post_sandboxes
from e2b.api.client.models import NewSandbox
from e2b.connection_config import ConnectionConfig
from e2b.exceptions import NotFoundException, TimeoutException
from e2b.sandbox.filesystem.filesystem import EntryInfo, FileType, WriteEntry
from e2b_code_interpreter import Result, Sandbox
from httpx import Client as HttpxClient
from loguru import logger

from bisheng.common.errcode.sandbox import SandboxExecTimeoutError, SandboxTerminationUnknownError
from bisheng_langchain.gpts.tools.code_interpreter.base_executor import (
    EXECUTION_BOUNDARY_RULES,
    MAX_SUCCESS_LOG_CHARS,
    BaseExecutor,
    clip_middle,
    path_namespace_rules,
)

# F035 TC-4: copy-in/copy-out thresholds. The sandbox cannot reach MinIO, so the
# worker mediates all file transfer (design §9.3.9).
#  - SIZE_AUTOPUSH: working-set files at/under this size are auto-pushed into the
#    sandbox before each run (delta by md5). Larger files must be explicitly
#    declared in ``run(required_files=...)`` to avoid silent bulk transfer.
#  - SIZE_INLINE: copy-out products at/under this size may be inlined; larger
#    products are pointer-tracked (manifest) by the workspace backend.
SIZE_AUTOPUSH = 5 * 1024 * 1024  # 5 MB
SIZE_INLINE = 1 * 1024 * 1024  # 1 MB

_SANDBOX_ROOT = "/home/user/"
# files.list depth for the copy-out walk; output/<sub>/<file> needs more than the default 1.
_WALK_DEPTH = 10
_LIFETIME_MARGIN_S = 60
_RENEW_MARGIN_S = 30
_STOP_WAIT_S = 10


def _log_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "".join(str(part) for part in value)
    return str(value)


def _error_text(error) -> str:
    if not error:
        return ""
    if isinstance(error, dict):
        parts = (error.get("name"), error.get("value"), error.get("traceback"))
    else:
        parts = (getattr(error, "name", None), getattr(error, "value", None), getattr(error, "traceback", None))
    return "\n".join(str(part) for part in parts if part)


def _clip_log_lines(lines):
    """Cap an E2B ``logs.stdout`` / ``logs.stderr`` list, preserving its type.

    E2B hands these back as ``List[str]`` and, unlike LocalExecutor's failure path,
    nothing here bounds them at all. An unbounded log crosses the deepagents eviction
    threshold and lands the run in the offload path whose preview is effectively
    unreadable — see ``base_executor.MAX_SUCCESS_LOG_CHARS`` for the full story.
    Over the limit the list collapses to a single clipped entry; the list type is kept
    so callers that iterate keep working.
    """
    if not isinstance(lines, list):
        return clip_middle(lines) if isinstance(lines, str) else lines
    if sum(len(str(x)) for x in lines) <= MAX_SUCCESS_LOG_CHARS:
        return lines
    return [clip_middle("".join(str(x) for x in lines))]


_DEFAULT_SANDBOX_CLS = Sandbox


class _TrafficTokenSandbox(Sandbox):
    """Capture ``trafficAccessToken`` from ``POST /sandboxes`` for ``e2b-code-interpreter==1.5.2``.

    E2B-compatible services with private sandbox ports enabled (including LumiCage)
    return ``trafficAccessToken`` on sandbox creation and require the
    ``e2b-traffic-access-token`` header on requests to the code-interpreter port.
    ``e2b==1.11.1`` discards this field and constructs ``_client`` without headers;
    forwarding it here preserves port authentication without upgrading the SDK.
    """

    def __init__(self, *, domain=None, api_key=None, timeout=None, template=None, **kwargs):
        config = ConnectionConfig(api_key=api_key, domain=domain)
        with ApiClient(config, limits=self._limits) as api_client:
            res = post_sandboxes.sync_detailed(
                body=NewSandbox(
                    template_id=template or self.default_template,
                    timeout=timeout or self.default_sandbox_timeout,
                    secure=False,
                ),
                client=api_client,
            )
            if res.status_code >= 300:
                raise handle_api_exception(res)
            created = res.parsed
            if created is None:
                raise RuntimeError("Empty response body from sandbox creation")
        self._traffic_access_token = (getattr(created, "additional_properties", None) or {}).get("trafficAccessToken")
        try:
            super().__init__(sandbox_id=created.sandbox_id, domain=domain, api_key=api_key, **kwargs)
        except Exception:
            try:
                self._cls_kill(created.sandbox_id, api_key=api_key, domain=domain)
            except Exception:
                pass
            raise

    @property
    def _client(self) -> HttpxClient:
        headers = {"e2b-traffic-access-token": self._traffic_access_token} if self._traffic_access_token else None
        return HttpxClient(transport=self._transport, headers=headers)


class E2bCodeExecutor(BaseExecutor):
    def __init__(
        self,
        minio: dict,
        api_key: str,
        domain: str | None = None,
        timeout: int = 300,
        file_list: list[WriteEntry] | None = None,
        keep_sandbox: bool = False,
        **kwargs,
    ):
        """
        timeout: Create sandbox with and keep it running for 300 seconds
        """
        super().__init__(minio, **kwargs)
        self.minio = minio
        self.api_key = api_key
        self.domain = domain
        self.timeout = timeout
        self.max_runtime_s = kwargs.get("max_runtime_s")
        self.file_list = file_list
        self.keep_sandbox = keep_sandbox  # 是否保持一个sandbox, 默认只有在执行的时候才创建一个沙盒
        self.sandbox_file_cache = {}  # 缓存已经下载过的文件，避免重复下载

        # F035 TC-4: workspace integration. ``workspace_backend`` is injected by
        # the linsight worker; ``_pushed_md5`` tracks content already copied into
        # the sandbox so identical files are not re-pushed across runs.
        self.workspace_backend = kwargs.get("workspace_backend")
        self._pushed_md5: dict[str, str] = {}
        # A kept sandbox is shared by every call of this executor; parallel tool calls
        # would otherwise race on the lazy init and on each other's copy-out diff.
        self._run_lock = threading.Lock()

        if self.file_list:
            new_file_list = []
            for one in self.file_list:
                with open(one.data, "rb") as f:
                    new_file_list.append({"path": one.path, "data": f.read()})
            self.file_list = new_file_list

        self.sandbox = None
        self._expires_at = 0.0
        self._termination_pending = False
        if self.keep_sandbox and self.max_runtime_s is None:
            # Pre-warm the sandbox, but tolerate construction-time failures
            # (transient E2B unavailability / no network in tests): run() will
            # lazily re-init when needed.
            try:
                self.init_sandbox()
            except Exception:
                logger.warning("E2B sandbox pre-warm failed; will lazily init on run()")
                self.sandbox = None

    @property
    def description(self) -> str:
        return (
            "A code interpreter that can execute python code. Input should be valid python code. "
            "Write final deliverables to the RELATIVE directory `output/` (e.g. `output/report.pdf`) "
            "and intermediate files to `scratch/`. NEVER use an absolute path with a leading slash "
            "such as `/output/...` or `/scratch/...` — files written outside the current working "
            "directory are DISCARDED and will NOT be delivered to the user. "
            # include_skills=False: the sandbox copy-in snapshots the working dir
            # before skills are materialised, so `skills/` is genuinely absent here.
            + path_namespace_rules(include_skills=False)
            + EXECUTION_BOUNDARY_RULES
        )

    def init_sandbox(self):
        if not self.sandbox:
            lifetime = self.max_runtime_s + _LIFETIME_MARGIN_S if self.max_runtime_s else self.timeout
            started = time.monotonic()
            sandbox_cls = _TrafficTokenSandbox if Sandbox is _DEFAULT_SANDBOX_CLS else Sandbox
            self.sandbox = sandbox_cls(domain=self.domain, api_key=self.api_key, timeout=lifetime)
            self._expires_at = started + lifetime
            self.sandbox.files.make_dir("output")  # 确保output目录存在
            if self.file_list:
                self.sandbox.files.write(self.file_list)
                # 初始化缓存信息
                files_info = self.sandbox.files.list("./")
                for file in files_info:
                    self.sandbox_file_cache[file.path] = file

    def _prepare_sandbox(self) -> None:
        if self._termination_pending:
            self._terminate_sandbox()
        if self.max_runtime_s is not None and self.sandbox and self._expires_at <= time.monotonic():
            self._terminate_sandbox()
        self.init_sandbox()

    def _terminate_sandbox(self) -> None:
        self._termination_pending = True
        try:
            self.close()
        except Exception as exc:
            logger.warning("E2B did not confirm sandbox termination ({})", type(exc).__name__)
            raise SandboxTerminationUnknownError() from exc
        self._termination_pending = False

    def _execute_script(self, code: str, timeout: float | None):
        if timeout is None:
            return self.sandbox.run_code(code)
        required_lifetime = self.max_runtime_s or timeout
        lifetime = required_lifetime + _LIFETIME_MARGIN_S
        started = time.monotonic()
        if self._expires_at - started < required_lifetime + _RENEW_MARGIN_S:
            self.sandbox.set_timeout(int(lifetime), request_timeout=_STOP_WAIT_S)
            self._expires_at = started + lifetime
        # The SDK timeout measures silence between streamed lines. The whole script
        # still needs a wall-clock limit even if it continuously writes output.
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="e2b-script")
        try:
            sandbox = self.sandbox
            run = worker.submit(sandbox.run_code, code, timeout=timeout, request_timeout=_STOP_WAIT_S)
            execution = run.result(timeout=timeout)
            if self.sandbox is not sandbox:
                raise SandboxTerminationUnknownError()
            return execution
        except TimeoutError:
            self._terminate_sandbox()
            raise SandboxExecTimeoutError(
                msg=f"Script timed out after {timeout:g} seconds and was stopped. "
                "No files from this call were delivered. Try again with a smaller scope."
            ) from None
        except TimeoutException as exc:
            self._terminate_sandbox()
            raise SandboxExecTimeoutError(
                msg="The sandbox stopped responding and was stopped. No files from this call were delivered."
            ) from exc
        finally:
            worker.shutdown(wait=False, cancel_futures=True)

    def execute_code(
        self,
        code: str | None = None,
        timeout: int | None = None,
        filename: str | None = None,
        work_dir: str | None = None,
        lang: str | None = "python",
    ) -> tuple[int, str, str]:
        """Run ``code`` only. No workspace copy-in and no file harvest.

        ``work_dir`` is ignored: the code node has no workspace to mirror.
        """
        del filename, work_dir, lang
        if code is None:
            raise AssertionError("code must be provided.")
        try:
            self._prepare_sandbox()
            execution = self._execute_script(code, timeout)
        finally:
            if not self.keep_sandbox and not self._termination_pending:
                self.close()
        stdout = _log_text(getattr(getattr(execution, "logs", None), "stdout", None))
        stderr = _log_text(getattr(getattr(execution, "logs", None), "stderr", None))
        error_text = _error_text(getattr(execution, "error", None))
        if error_text:
            logs = stderr
            if error_text not in logs:
                logs = f"{logs}\n{error_text}" if logs else error_text
            return 1, logs, stderr
        return 0, stdout, stderr

    def run(self, code: str, required_files: list[str] | None = None, *, timeout: float | None = None):
        """
        Execute code in the E2B Code Interpreter sandbox.

        F035 TC-4: orchestrates workspace copy-in/copy-out around execution.
        :param code: The code to execute.
        :param required_files: workspace paths the script needs that exceed
            ``SIZE_AUTOPUSH``; they are streamed into the sandbox before the run.
            Smaller working-set files are auto-pushed (delta by md5).
        :return: dict with ``results``/``new_files`` (and ``copy_in_hint`` when a
            large file was used but not declared).
        """
        with self._run_lock:
            if self.workspace_io is None:
                return self._run_locked(code, required_files or [], timeout)
            self._assistant_call_id = uuid.uuid4().hex
            try:
                self._assistant_root = self.workspace_io.prepare(self._assistant_call_id)
                return self._run_locked(code, required_files or [], timeout)
            finally:
                self.workspace_io.release(self._assistant_call_id)
                self._assistant_root = None

    def _run_locked(self, code: str, required_files: list[str], timeout: float | None) -> dict:
        try:
            self._prepare_sandbox()
            # copy-in: stage the working set into the sandbox
            copy_in_hint = self._copy_in(required_files)
            # snapshot AFTER copy-in so staged inputs are not mistaken for products
            pre_snapshot = self._snapshot_paths()

            execution = self._execute_script(code, timeout)
            if execution.error and (timeout is not None or self.workspace_io is not None):
                results, file_list, new_files = [], [], []
            else:
                results, file_list = self.parse_results(execution.results)
                new_files = self._copy_out(pre_snapshot, publish=not execution.error, file_list=file_list)

            result = {
                "results": results,
                "stdout": _clip_log_lines(execution.logs.stdout),
                "stderr": _clip_log_lines(execution.logs.stderr),
                "error": execution.error,
                "file_list": file_list,
                "new_files": new_files,
            }
            if copy_in_hint:
                result["copy_in_hint"] = copy_in_hint
            return result
        finally:
            # keep_sandbox reuses the running sandbox across calls; otherwise tear down
            if not self.keep_sandbox and not self._termination_pending:
                self.close()

    # ------------------------------------------------------------------
    # F035 TC-4: workspace copy-in / copy-out
    # ------------------------------------------------------------------
    def _materialize_working_set(self) -> dict:
        """Read the workspace files restored by the caller and saved by earlier calls."""
        if not self.local_sync_path:
            return {}
        root = Path(self.local_sync_path)
        return {
            str(path.relative_to(root)): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
            and not path.is_symlink()
            and not any(part.startswith(".") for part in path.relative_to(root).parts)
            and path.stat().st_size <= SIZE_AUTOPUSH
        }

    def _copy_in(self, required_files: list[str]) -> str | None:
        """Push working-set files into the sandbox. Returns a hint string when a
        large file was present but not declared in ``required_files``."""
        if self.workspace_io is not None:
            from pathlib import Path

            root = Path(self._assistant_root)
            # The assistant view already applies the input policy. All selected
            # package assets must be available, including templates and secrets.
            for source in root.rglob("*"):
                if source.is_file():
                    self.sandbox.files.write(source.relative_to(root).as_posix(), source.read_bytes())
            return None
        working_set = self._materialize_working_set()
        undeclared_large: list[str] = []
        for path, content in working_set.items():
            if not isinstance(content, bytes):
                content = content.encode("utf-8")
            md5 = hashlib.md5(content).hexdigest()
            if self._pushed_md5.get(path) == md5:
                continue  # delta push: identical content already in the sandbox
            if len(content) > SIZE_AUTOPUSH and path not in required_files:
                undeclared_large.append(path)
                continue
            self.sandbox.files.write(self._sandbox_path(path), content)
            self._pushed_md5[path] = md5
        if undeclared_large:
            return (
                "Some files exceed the auto-push size limit and were not staged. "
                f"Declare them in required_files to use them: {undeclared_large}"
            )
        return None

    def _snapshot_paths(self) -> dict:
        """``{sandbox path: (size, modified_time)}`` before a run, for copy-out diffing."""
        return {entry.path: self._entry_meta(entry) for entry in self._walk_sandbox()}

    @staticmethod
    def _entry_meta(entry: EntryInfo) -> tuple:
        return getattr(entry, "size", None), getattr(entry, "modified_time", None)

    def _copy_out(self, pre_snapshot: dict, publish: bool = False, file_list: list | None = None) -> list[dict]:
        """Enumerate files created or changed by the run and write them to the workspace.

        ``output/`` prefix => product (delivered); ``scratch/`` => intermediate.
        Returns ``[{path, size, is_product}]`` for each such file. With ``publish``
        (the run succeeded) and ``collect_deliverables`` on, products are also
        uploaded and recorded, and their URLs appended to ``file_list``.
        """
        new_files: list[dict] = []
        for entry in self._walk_sandbox():
            if pre_snapshot.get(entry.path, ...) == self._entry_meta(entry):
                continue
            rel_path = self._to_workspace_rel(entry.path)
            content = self.sandbox.files.read(entry.path, format="bytes")
            if not isinstance(content, bytes):
                content = content.encode("utf-8") if isinstance(content, str) else bytes(content)
            is_product = rel_path.startswith("output/")
            new_files.append({"path": rel_path, "size": len(content), "is_product": is_product})
            if self.workspace_io is not None:
                self.workspace_io.stage_file(rel_path, content, self._assistant_call_id)
                continue
            if self.workspace_backend is not None:
                # Large products are pointer-tracked by the backend; small ones inlined.
                self.workspace_backend.write(rel_path, content)
            if publish and self.local_sync_path and self.workspace_prefix:
                root = Path(self.local_sync_path).resolve()
                target = (root / rel_path).resolve()
                if target.is_relative_to(root):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                    self.sync_to_workspace(str(root), [rel_path])
            if publish and is_product and self.collect_deliverables:
                url = self._publish_product(rel_path, content)
                if url and file_list is not None:
                    file_list.append(url)
        return new_files

    def _publish_product(self, rel_path: str, content: bytes) -> str:
        """Upload one sandbox product to object storage and record it as a deliverable."""
        ext = os.path.splitext(rel_path)[-1]
        fd, tmp_path = tempfile.mkstemp(suffix=ext)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(content)
            url = self.upload_minio(f"{uuid.uuid4().hex}{ext}", tmp_path)
            self._record_deliverable(rel_path, tmp_path, url)
            return url
        except Exception:
            logger.exception("e2b: publishing {} failed", rel_path)
            return ""
        finally:
            os.unlink(tmp_path)

    def _walk_sandbox(self) -> list[EntryInfo]:
        """Flat list of all (non-hidden) file entries in the sandbox, subdirectories included."""
        files: list[EntryInfo] = []
        for entry in self.sandbox.files.list("./", depth=_WALK_DEPTH):
            rel_parts = self._to_workspace_rel(entry.path).split("/")
            if any(part.startswith(".") for part in rel_parts):
                continue
            if getattr(entry, "type", FileType.FILE) == FileType.FILE or entry.type == "file":
                files.append(entry)
        return files

    @staticmethod
    def _sandbox_path(workspace_rel_path: str) -> str:
        return workspace_rel_path.lstrip("/")

    @staticmethod
    def _to_workspace_rel(sandbox_path: str) -> str:
        return sandbox_path.replace(_SANDBOX_ROOT, "").lstrip("/")

    def run_code_with_one_sandbox(self, code: str) -> dict:
        """
        Execute code in the E2B Code Interpreter sandbox.
        :param code: The code to execute.
        :return: The result of the dict.
        """
        if self.sandbox is None:
            raise RuntimeError("Sandbox is destroyed.")
        execution = self.sandbox.run_code(code)
        results, file_list = self.parse_results(execution.results)
        return {
            "results": results,
            "stdout": _clip_log_lines(execution.logs.stdout),
            "stderr": _clip_log_lines(execution.logs.stderr),
            "error": execution.error,
            "file_list": file_list,
        }

    def parse_results(self, results: list[Result], *, allow_artifacts=True):
        """
        Parse the results from the E2B Code Interpreter.
        :param results: The results from the code execution.
        :return: Parsed results.
        """
        parsed_results = []
        file_list = []
        for result in results:
            if result.text:
                parsed_results.append({"text": result.text})
            if result.html:
                parsed_results.append({"html": result.html})
            if result.markdown:
                parsed_results.append({"markdown": result.markdown})
            if result.svg:
                parsed_results.append({"svg": result.svg})
            if result.png and allow_artifacts:
                if self.workspace_io is not None:
                    self.workspace_io.stage_file(
                        f"output/{uuid.uuid4().hex}.png", base64.b64decode(result.png), self._assistant_call_id
                    )
                else:
                    self._publish_inline_image(result.png, ".png", file_list)
            if result.jpeg and allow_artifacts:
                if self.workspace_io is not None:
                    self.workspace_io.stage_file(
                        f"output/{uuid.uuid4().hex}.jpeg", base64.b64decode(result.jpeg), self._assistant_call_id
                    )
                else:
                    self._publish_inline_image(result.jpeg, ".jpeg", file_list)
            if result.json:
                parsed_results.append({"json": result.json})
            if result.data:
                parsed_results.append({"data": result.data})
        if self.workspace_io is None and self.local_sync_path and os.path.exists(self.local_sync_path) and self.sandbox:
            files_info = self.sandbox.files.list("./")
            self.sync_files_to_local(files_info)

        return parsed_results, file_list

    def _publish_inline_image(self, encoded, suffix, file_list):
        """Legacy image publication for callers without an assistant I/O port."""
        tmp_dir = tempfile.gettempdir()
        file_path = os.path.join(tmp_dir, uuid.uuid4().hex + suffix)
        with open(file_path, "wb") as f:
            f.write(base64.b64decode(encoded))
        file_list.append(self.upload_minio(f"{uuid.uuid4().hex}{suffix}", file_path))

    def sync_files_to_local(self, files_info: list[EntryInfo]):
        if not files_info:
            return
        for file in files_info:
            # ignore hidden files
            if file.name.startswith("."):
                continue
            if file.type == FileType.FILE:
                if file.path not in self.sandbox_file_cache:
                    self.sandbox_file_cache[file.path] = file
                    self.download_file(file)
                # only download modified files
                if self.sandbox_file_cache[file.path].modified_time < file.modified_time:
                    self.download_file(file)
            else:
                new_files_info = self.sandbox.files.list(file.path)
                self.sync_files_to_local(new_files_info)

    def download_file(self, file_info: EntryInfo):
        relative_path = file_info.path.replace("/home/user/", "")
        local_path = os.path.join(self.local_sync_path, relative_path)
        local_dir = os.path.dirname(local_path)
        os.makedirs(local_dir, exist_ok=True)
        with open(local_path, "wb") as f:
            f.write(self.sandbox.files.read(file_info.path, format="bytes"))

    def close(self):
        if self.sandbox:
            if self.max_runtime_s is None:
                self.sandbox.kill()
            else:
                try:
                    self.sandbox.kill(request_timeout=_STOP_WAIT_S)
                except NotFoundException:
                    logger.debug("E2B sandbox was already gone at shutdown")
            self.sandbox = None
            self.sandbox_file_cache.clear()
            self._pushed_md5.clear()


if __name__ == "__main__":
    e2b_api_key = os.environ.get("E2B_API_KEY")
    e2b_exec = E2bCodeExecutor(api_key=e2b_api_key, keep_sandbox=True, minio={}, local_sync_path="./e2b_output")
    result = e2b_exec.run(
        code="""import requests\nimport os
os.makedirs('./downloaded_wallpapers', exist_ok=True)
# 选定一个新的可靠高清风景图片链接
direct_image_url = 'https://images.unsplash.com/photo-1524758631624-e2822e304c36?ixid=MnwxMjA3fDB8MHxwaG90by1wYWdlfHx8fGVufDB8fHx8&ixlib=rb-1.2.1&auto=format&fit=crop&w=1050&q=80'
output_path = './downloaded_wallpapers/wallpaper_1.jpg'
try:
    response = requests.get(direct_image_url, stream=True)
    if response.status_code == 200:
        with open(output_path, 'wb') as f:
            for chunk in response.iter_content(1024):
                f.write(chunk)
        print(f'壁纸已成功下载到 {output_path}')
    else:
        print(f'请求失败，状态码: {response.status_code}')
except Exception as e:
    print(f'发生异常: {str(e)}')"""
    )
    print(result)
    print(11111)
    e2b_exec.close()

    # boxes = Sandbox.list(api_key=e2b_api_key)
    # for box in boxes:
    #     Sandbox.kill(sandbox_id=box.sandbox_id, api_key=e2b_api_key)
