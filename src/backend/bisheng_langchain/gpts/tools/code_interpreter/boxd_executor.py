import hashlib
import os
import posixpath
import shlex
import tempfile
import threading
import uuid

from loguru import logger

from bisheng_langchain.gpts.tools.code_interpreter.base_executor import (
    EXECUTION_BOUNDARY_RULES,
    OUTPUT_DIR_NAME,
    BaseExecutor,
    clip_middle,
    path_namespace_rules,
)

# Same copy-in threshold as the E2B executor: working-set files at or under this
# size are pushed before each run, larger ones only when declared.
SIZE_AUTOPUSH = 5 * 1024 * 1024  # 5 MB

# The code's cwd on the machine. Scripts live in a hidden directory next to it,
# so they never show up as products of the run.
_WORK_DIR = "/home/boxd/workspace"
_SCRIPT_DIR = "/home/boxd/.bisheng"
# Extra seconds the client waits after the in-machine `timeout` has fired.
_TIMEOUT_GRACE_S = 15
# `timeout` exits 124 when it stopped the command.
_TIMEOUT_EXIT_CODE = 124
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
# A machine deletes itself this long after its last run, even if close() never runs
# (a crashed worker, or a caller that keeps the machine and never closes it).
# Each run renews the timer; a kept machine whose timer fired is replaced on the next run.
_DEFAULT_IDLE_LIFETIME_S = 600
# Headless charts, and `pip install` works from inside the code.
_RUN_ENV = {"MPLBACKEND": "Agg", "PIP_BREAK_SYSTEM_PACKAGES": "1", "PIP_NO_WARN_SCRIPT_LOCATION": "1"}


class BoxdCodeExecutor(BaseExecutor):
    """Run code in a boxd machine (https://boxd.sh?ref=bisheng).

    One isolated machine per executor. It is created on the first run and
    deleted on ``close()``; ``keep_sandbox`` keeps it across runs. A machine
    that is never closed deletes itself ``idle_lifetime`` seconds after its last run.
    """

    def __init__(
        self,
        minio: dict,
        api_key: str | None = None,
        region: str | None = None,
        snapshot: str | None = None,
        timeout: int = 300,
        file_list: list | None = None,
        keep_sandbox: bool = False,
        name_prefix: str = "bisheng-code-",
        labels: dict | None = None,
        idle_lifetime: int = _DEFAULT_IDLE_LIFETIME_S,
        **kwargs,
    ):
        """
        api_key: boxd API key. Required; the executor never falls back to another credential.
        region: boxd region, e.g. ``fra`` or ``nyc``. Empty uses ``BOXD_REGION`` or the account default.
        snapshot: create the machine from this snapshot (for example one with pandas preinstalled).
        timeout: longest a single run may take, in seconds.
        idle_lifetime: the machine deletes itself this many seconds after its last run, even if
            ``close()`` never runs.
        """
        super().__init__(minio, **kwargs)
        if not api_key:
            raise ValueError("boxd code executor needs an api_key")
        self.minio = minio
        self.api_key = api_key
        self.region = region or None
        self.snapshot = snapshot or None
        self.timeout = timeout
        self.keep_sandbox = keep_sandbox
        self.name_prefix = name_prefix
        self.labels = {"app": "bisheng", **(labels or {})}
        self.idle_lifetime = idle_lifetime
        self.workspace_backend = kwargs.get("workspace_backend")
        self._pushed_md5: set[str] = set()
        self.sandbox_file_cache: dict[str, tuple[int, float]] = {}
        self.machine_id: str | None = None
        self._client = None
        # A kept machine is shared by every call of this executor; parallel tool calls
        # would otherwise race on the lazy init and on each other's copy-out diff.
        self._run_lock = threading.Lock()

        self.file_list = []
        for one in file_list or []:
            with open(one.data, "rb") as f:
                self.file_list.append({"path": one.path, "data": f.read()})

        if self.keep_sandbox:
            # Pre-warm, but let run() retry when the service is not reachable yet.
            try:
                self.init_sandbox()
            except Exception:
                logger.opt(exception=True).warning("boxd machine pre-warm failed; will init on run()")

    @property
    def description(self) -> str:
        return (
            "A code interpreter that can execute python code. Input should be valid python code. "
            "Write final deliverables to the RELATIVE directory `output/` (e.g. `output/report.pdf`) "
            "and intermediate files to `scratch/`. NEVER use an absolute path with a leading slash "
            "such as `/output/...` or `/scratch/...` — files written outside the current working "
            "directory are DISCARDED and will NOT be delivered to the user. "
            "Python 3 runs on Ubuntu; if a package is missing, install it from the code with "
            "`subprocess.run(['pip', 'install', '<package>'])`. "
            "Only printed output is returned, so use print() for results, and save charts with "
            "`plt.savefig('output/<name>.png')` instead of plt.show(). "
            + path_namespace_rules(include_skills=False)
            + EXECUTION_BOUNDARY_RULES
        )

    # ------------------------------------------------------------------
    # Machine lifecycle
    # ------------------------------------------------------------------
    def _boxd(self):
        if self._client is None:
            try:
                from boxd import Boxd
            except ImportError as e:
                raise ImportError("The boxd code executor needs the boxd package: pip install boxd") from e
            self._client = Boxd(api_key=self.api_key, region=self.region)
        return self._client

    def init_sandbox(self, delete_after: int | None = None):
        """Create the machine. It deletes itself after ``delete_after`` seconds (default ``idle_lifetime``)."""
        if self.machine_id:
            return
        machines = self._boxd().machines
        machine = machines.create(
            f"{self.name_prefix}{uuid.uuid4().hex[:12]}",
            isolated=True,
            from_snapshot=self.snapshot,
            labels=self.labels,
            region=self.region,
            delete_after=int(delete_after or self.idle_lifetime),
        )
        self.machine_id = machine.id
        try:
            machines.wait_until_ready(machine.id)
            # The user site-packages must exist before Python starts, or a
            # `pip install` from inside the code is not importable in that run.
            prepare = f'mkdir -p {_WORK_DIR}/output {_SCRIPT_DIR} "$(python3 -m site --user-site)"'
            made = self._exec(["bash", "-c", prepare], timeout=60, cwd="/")
            if made.exit_code:
                raise RuntimeError(f"preparing the boxd workspace failed: {made.stderr}")
            for one in self.file_list:
                machines.files.upload(machine.id, self._machine_path(one["path"]), one["data"])
            self.sandbox_file_cache = self._list_files()
        except Exception:
            self.close()
            raise

    def close(self):
        machine_id, self.machine_id = self.machine_id, None
        if not machine_id:
            return
        from boxd.errors import BoxdError, NotFoundError

        try:
            self._boxd().machines.delete(machine_id)
        except NotFoundError:
            # Already gone: nothing left to clean up.
            logger.info("boxd machine {} was already deleted", machine_id)
        except BoxdError:
            # Must not hide the run's own result or error; its delete timer removes the machine later.
            logger.opt(exception=True).warning("deleting boxd machine {} failed", machine_id)

    def _lease_seconds(self, timeout: int | None = None) -> int:
        """Seconds until the machine deletes itself: one full run, then ``idle_lifetime``."""
        return int(timeout or self.timeout) + _TIMEOUT_GRACE_S + int(self.idle_lifetime)

    def _ensure_machine(self, timeout: int | None = None):
        """Make sure a machine exists whose delete timer covers one run.

        A kept machine whose timer already fired is replaced by a new one, seeded
        with the files already synced to ``local_sync_path``.
        """
        lease = self._lease_seconds(timeout)
        if self.machine_id is not None:
            from boxd.errors import BoxdError, NotFoundError

            try:
                self._boxd().machines.set_delete_after(self.machine_id, lease)
                return
            except NotFoundError:
                logger.warning("boxd machine {} is gone; creating a new one", self.machine_id)
                self.machine_id = None
                self._pushed_md5.clear()
                self.init_sandbox(delete_after=lease)
                self._reseed_from_local()
                return
            except BoxdError:
                # The timer set after the previous run still holds; run on that machine.
                logger.opt(exception=True).warning(
                    "renewing the delete timer of boxd machine {} failed", self.machine_id
                )
                return
        self.init_sandbox(delete_after=lease)

    def _reseed_from_local(self):
        """Upload the files in ``local_sync_path`` (up to ``SIZE_AUTOPUSH`` each) to a replacement machine."""
        if not self.local_sync_path or not os.path.isdir(self.local_sync_path):
            return
        machines = self._boxd().machines
        for root, dirs, names in os.walk(self.local_sync_path):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                path = os.path.join(root, name)
                if name.startswith(".") or os.path.islink(path) or os.path.getsize(path) > SIZE_AUTOPUSH:
                    continue
                rel_path = os.path.relpath(path, self.local_sync_path).replace(os.sep, "/")
                with open(path, "rb") as f:
                    machines.files.upload(self.machine_id, self._machine_path(rel_path), f.read())
        self.sandbox_file_cache = self._list_files()

    def _exec(self, command: list[str], timeout: float, env: dict | None = None, cwd: str = _WORK_DIR):
        return self._boxd().machines.exec(self.machine_id, command, cwd=cwd, env=env, timeout=timeout)

    # ------------------------------------------------------------------
    # Running code
    # ------------------------------------------------------------------
    def _run_python(self, code: str, timeout: int | None = None) -> tuple[int, str, str]:
        limit = int(timeout or self.timeout)
        script = f"{_SCRIPT_DIR}/run-{uuid.uuid4().hex}.py"
        self._boxd().machines.files.upload(self.machine_id, script, code)
        command = f"timeout -k 5 {limit} python3 {shlex.quote(script)}; rc=$?; rm -f {shlex.quote(script)}; exit $rc"
        result = self._exec(["bash", "-c", command], timeout=limit + _TIMEOUT_GRACE_S, env=_RUN_ENV)
        stdout = result.stdout or ""
        stderr = result.stderr or ""
        if result.exit_code == _TIMEOUT_EXIT_CODE:
            stderr = f"{stderr}\nTimeoutError: the run was stopped after {limit} seconds".lstrip("\n")
        return result.exit_code, stdout, stderr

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
        self._ensure_machine(timeout)
        try:
            exit_code, stdout, stderr = self._run_python(code, timeout)
        finally:
            if not self.keep_sandbox:
                self.close()
        if exit_code:
            return exit_code, stderr or stdout or f"exit code {exit_code}", stderr
        return 0, stdout, stderr

    def run(self, code: str, required_files: list[str] | None = None):
        """Execute code in the boxd machine, with workspace copy-in and copy-out.

        :param code: The code to execute.
        :param required_files: workspace paths over ``SIZE_AUTOPUSH`` the script needs.
        :return: dict with ``results``/``stdout``/``stderr``/``error``/``file_list``/``new_files``
            (and ``copy_in_hint`` when a large file was used but not declared).
        """
        with self._run_lock:
            return self._run_locked(code, required_files or [])

    def _run_locked(self, code: str, required_files: list[str]) -> dict:
        self._ensure_machine()
        try:
            copy_in_hint = self._copy_in(required_files)
            # Listed AFTER copy-in so staged inputs are not mistaken for products.
            pre_files = self._list_files()

            exit_code, stdout, stderr = self._run_python(code)

            after = self._list_files()
            changed = [path for path, meta in after.items() if pre_files.get(path) != meta]
            file_list: list[str] = []
            fetched: dict[str, bytes | None] = {}
            new_files = self._copy_out(changed, after, not exit_code, file_list, fetched)
            if self.local_sync_path and os.path.exists(self.local_sync_path):
                self._sync_to_local(after, fetched)
                if not exit_code:
                    # Like the local and container executors: the session workspace in object
                    # storage is what the file tools and the next turn read.
                    self.sync_to_workspace(self.local_sync_path, [p for p in changed if fetched.get(p) is not None])

            result = {
                "results": [],
                "stdout": [clip_middle(stdout)] if stdout else [],
                "stderr": [clip_middle(stderr)] if stderr else [],
                "error": self._error(exit_code, stderr),
                "file_list": file_list,
                "new_files": new_files,
            }
            if copy_in_hint:
                result["copy_in_hint"] = copy_in_hint
            return result
        finally:
            if not self.keep_sandbox:
                self.close()
            else:
                self._idle_lease()

    def _idle_lease(self):
        """After a run, a kept machine deletes itself ``idle_lifetime`` seconds from now unless used again."""
        if self.machine_id is None:
            return
        from boxd.errors import BoxdError

        try:
            self._boxd().machines.set_delete_after(self.machine_id, int(self.idle_lifetime))
        except BoxdError:
            # The longer timer set before the run still holds.
            logger.opt(exception=True).warning("shortening the delete timer of boxd machine {} failed", self.machine_id)

    def run_code_with_one_sandbox(self, code: str) -> dict:
        if self.machine_id is None:
            raise RuntimeError("Sandbox is destroyed.")
        self._ensure_machine()
        exit_code, stdout, stderr = self._run_python(code)
        return {
            "results": [],
            "stdout": [clip_middle(stdout)] if stdout else [],
            "stderr": [clip_middle(stderr)] if stderr else [],
            "error": self._error(exit_code, stderr),
            "file_list": [],
        }

    @staticmethod
    def _error(exit_code: int, stderr: str) -> dict | None:
        if not exit_code:
            return None
        name = "TimeoutError" if exit_code == _TIMEOUT_EXIT_CODE else "ExitCode"
        return {"name": name, "value": str(exit_code), "traceback": clip_middle(stderr)}

    # ------------------------------------------------------------------
    # Workspace copy-in / copy-out
    # ------------------------------------------------------------------
    def _materialize_working_set(self) -> dict:
        """Workspace files to stage as ``{workspace_rel_path: bytes}``. Empty by default, as in E2B."""
        return {}

    def _copy_in(self, required_files: list[str]) -> str | None:
        working_set = self._materialize_working_set()
        undeclared_large: list[str] = []
        for path, content in working_set.items():
            if not isinstance(content, bytes):
                content = content.encode("utf-8")
            md5 = hashlib.md5(content).hexdigest()
            if md5 in self._pushed_md5:
                continue
            if len(content) > SIZE_AUTOPUSH and path not in required_files:
                undeclared_large.append(path)
                continue
            self._boxd().machines.files.upload(self.machine_id, self._machine_path(path), content)
            self._pushed_md5.add(md5)
        if undeclared_large:
            return (
                "Some files exceed the auto-push size limit and were not staged. "
                f"Declare them in required_files to use them: {undeclared_large}"
            )
        return None

    def _list_files(self) -> dict[str, tuple[int, float]]:
        """``{workspace_rel_path: (size, mtime)}`` for every non-hidden file in the workspace.

        Fields are NUL-separated, since file names may contain tabs and newlines.
        Names that are not UTF-8 and paths that would leave the workspace are dropped.
        """
        result = self._boxd().machines.exec(
            self.machine_id,
            [
                "find",
                ".",
                "-type",
                "f",
                "-not",
                "-path",
                "*/.*",
                "-not",
                "-path",
                "*/__pycache__/*",
                "-printf",
                "%P\\0%s\\0%T@\\0",
            ],
            cwd=_WORK_DIR,
            timeout=60,
            encoding="buffer",
        )
        if result.exit_code:
            raise RuntimeError(f"listing the boxd workspace failed: {result.stderr!r}")
        fields = (result.stdout or b"").split(b"\0")
        files: dict[str, tuple[int, float]] = {}
        for k in range(0, len(fields) - 2, 3):
            raw_path, size, mtime = fields[k : k + 3]
            try:
                rel_path = raw_path.decode("utf-8")
            except UnicodeDecodeError:
                logger.warning("skipping boxd workspace file with a non-UTF-8 name {!r}", raw_path)
                continue
            if _safe_rel_path(rel_path) is None:
                logger.warning("skipping boxd workspace file with an unsafe path {!r}", rel_path)
                continue
            files[rel_path] = (int(size), float(mtime))
        return files

    def _read(self, rel_path: str) -> bytes:
        return self._boxd().machines.files.download(self.machine_id, self._machine_path(rel_path))

    def _fetch(self, rel_path: str, fetched: dict) -> bytes | None:
        """Download a file once per run. None when it can't be read (gone already, say); later files still sync."""
        if rel_path not in fetched:
            from boxd.errors import BoxdError

            try:
                fetched[rel_path] = self._read(rel_path)
            except BoxdError:
                logger.opt(exception=True).warning("boxd: reading {!r} failed; skipped", rel_path)
                fetched[rel_path] = None
        return fetched[rel_path]

    def _copy_out(
        self, changed: list[str], files: dict, publish: bool, file_list: list[str], fetched: dict
    ) -> list[dict]:
        """Write new and changed files to the workspace and publish the products.

        ``output/`` prefix => product (delivered); anything else => intermediate.
        With ``publish`` (the run succeeded) and ``collect_deliverables`` on, every
        product is uploaded and recorded as a deliverable. Otherwise only images
        under ``output/`` are uploaded, as chart previews. URLs go to ``file_list``.
        Returns ``[{path, size, is_product}]`` for each such file.
        """
        new_files: list[dict] = []
        for rel_path in changed:
            is_product = rel_path.startswith(f"{OUTPUT_DIR_NAME}/")
            new_files.append({"path": rel_path, "size": files[rel_path][0], "is_product": is_product})
            if self.workspace_backend is not None:
                content = self._fetch(rel_path, fetched)
                if content is not None:
                    self.workspace_backend.write(rel_path, content)
            if not is_product or not self.minio:
                continue
            deliver = publish and self.collect_deliverables
            if not deliver and os.path.splitext(rel_path)[1].lower() not in _IMAGE_SUFFIXES:
                continue
            content = self._fetch(rel_path, fetched)
            url = self._publish(rel_path, content, deliver) if content is not None else ""
            if url:
                file_list.append(url)
        return new_files

    def _publish(self, rel_path: str, content: bytes, record: bool) -> str:
        """Upload one machine file to object storage; ``record`` lists it as a deliverable."""
        suffix = os.path.splitext(rel_path)[1]
        with tempfile.TemporaryDirectory() as tmp_dir:
            local_path = os.path.join(tmp_dir, f"{uuid.uuid4().hex}{suffix}")
            with open(local_path, "wb") as f:
                f.write(content)
            try:
                url = self.upload_minio(os.path.basename(local_path), local_path)
            except Exception:
                logger.opt(exception=True).warning("boxd: uploading {} failed", rel_path)
                return ""
            if record:
                self._record_deliverable(rel_path, local_path, url)
            return url

    def _sync_to_local(self, files: dict, fetched: dict):
        """Download new and changed workspace files into ``local_sync_path``. Unreadable ones retry next run."""
        cache = dict(files)
        for rel_path, (_size, mtime) in files.items():
            if self.sandbox_file_cache.get(rel_path, (None, None))[1] == mtime:
                continue
            content = self._fetch(rel_path, fetched)
            if content is None:
                cache.pop(rel_path)
                continue
            local_path = _inside(self.local_sync_path, rel_path)
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "wb") as f:
                f.write(content)
        self.sandbox_file_cache = cache

    @staticmethod
    def _machine_path(workspace_rel_path: str) -> str:
        return posixpath.normpath(posixpath.join(_WORK_DIR, workspace_rel_path.lstrip("/")))


def _safe_rel_path(rel_path: str) -> str | None:
    """``rel_path`` if it is a plain relative path inside the workspace, else None."""
    if not rel_path or "\n" in rel_path or rel_path.startswith("/"):
        return None
    normal = posixpath.normpath(rel_path)
    if normal == ".." or normal.startswith("../") or normal != rel_path:
        return None
    return rel_path


def _inside(root: str, rel_path: str) -> str:
    """Join ``rel_path`` onto ``root``, refusing anything that resolves outside it."""
    base = os.path.realpath(root)
    target = os.path.realpath(os.path.join(base, rel_path))
    if os.path.commonpath([base, target]) != base:
        raise ValueError(f"refusing to write outside {root!r}: {rel_path!r}")
    return target
