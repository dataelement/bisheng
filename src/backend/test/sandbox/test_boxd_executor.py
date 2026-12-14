"""boxd code executor against a fake boxd client: lifecycle, exec, copy-in / copy-out."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from boxd.errors import NotFoundError

from bisheng_langchain.gpts.tools.code_interpreter import boxd_executor
from bisheng_langchain.gpts.tools.code_interpreter.boxd_executor import SIZE_AUTOPUSH, BoxdCodeExecutor
from bisheng_langchain.gpts.tools.code_interpreter.factory import build_code_executor

WORK = "/home/boxd/workspace"


class FakeMachines:
    """Mimics ``Boxd().machines``: one in-memory filesystem per created machine."""

    def __init__(self, on_run=None):
        self.calls: list[tuple] = []
        self.fs: dict[str, bytes] = {}
        self.mtime: dict[str, float] = {}
        self.deleted: list[str] = []
        self.workspace_made = False
        self.raw_names: list[bytes] = []  # extra raw listing entries, e.g. a non-UTF-8 name
        self.on_run = on_run or (lambda fs, script: (0, "", ""))
        self.files = SimpleNamespace(upload=self._upload, download=self._download)
        self._clock = 0.0

    def _touch(self, path: str, data: bytes):
        self._clock += 1
        self.fs[path] = data
        self.mtime[path] = self._clock

    def create(self, name, **kwargs):
        self.calls.append(("create", name, kwargs))
        return SimpleNamespace(id="m-1", name=name)

    def wait_until_ready(self, machine_id):
        self.calls.append(("ready", machine_id))

    def set_delete_after(self, machine_id, seconds):
        self.calls.append(("delete_after", machine_id, seconds))
        if machine_id in self.deleted:
            raise NotFoundError("not found")

    def delete(self, machine_id):
        self.calls.append(("delete", machine_id))
        if machine_id in self.deleted:
            raise NotFoundError("not found")
        self.deleted.append(machine_id)

    def _upload(self, machine_id, path, data):
        self.calls.append(("upload", machine_id, path))
        self._touch(path, data.encode() if isinstance(data, str) else data)
        return len(data)

    def _download(self, machine_id, path):
        self.calls.append(("download", machine_id, path))
        return self.fs[path]

    def exec(self, machine_id, command, *, cwd=None, env=None, timeout=None, encoding="utf-8"):
        self.calls.append(("exec", machine_id, command, cwd, env, timeout))
        if cwd == WORK and not any(p.startswith(WORK + "/") for p in self.fs) and not self.workspace_made:
            return SimpleNamespace(exit_code=2, stdout="", stderr=f"cd: can't cd to {WORK}")
        if command[0] == "bash" and command[2].startswith("mkdir -p"):
            self.workspace_made = True
            return SimpleNamespace(exit_code=0, stdout="", stderr="")
        if command[0] == "find":
            lines = []
            for path, data in self.fs.items():
                if not path.startswith(WORK + "/"):
                    continue
                rel = path[len(WORK) + 1 :]
                if any(part.startswith(".") or part == "__pycache__" for part in rel.split("/")):
                    continue
                lines.append(f"{rel}\0{len(data)}\0{self.mtime[path]}\0")
            listing = "".join(lines).encode("utf-8") + b"".join(self.raw_names)
            return SimpleNamespace(exit_code=0, stdout=listing if encoding == "buffer" else listing.decode(), stderr="")
        assert command[:2] == ["bash", "-c"]
        script = next(p for p in self.fs if p.startswith("/home/boxd/.bisheng/run-"))
        exit_code, stdout, stderr = self.on_run(self, self.fs.pop(script).decode())
        return SimpleNamespace(exit_code=exit_code, stdout=stdout, stderr=stderr)


def _executor(machines: FakeMachines, **kwargs) -> BoxdCodeExecutor:
    executor = BoxdCodeExecutor(minio={}, api_key="k", **kwargs)
    executor._client = SimpleNamespace(machines=machines)
    return executor


def test_missing_api_key_raises_before_any_client_exists():
    with pytest.raises(ValueError, match="api_key"):
        BoxdCodeExecutor(minio={}, api_key="")


def test_machine_is_isolated_labelled_and_ready_before_first_exec():
    machines = FakeMachines()
    executor = _executor(machines, region="fra", snapshot="py-data", labels={"team": "a"})
    executor.execute_code(code="print(1)")
    kind, name, kwargs = machines.calls[0]
    assert kind == "create"
    assert name.startswith("bisheng-code-")
    assert kwargs["isolated"] is True
    assert kwargs["from_snapshot"] == "py-data"
    assert kwargs["region"] == "fra"
    assert kwargs["labels"] == {"app": "bisheng", "team": "a"}
    assert kwargs["delete_after"] == 300 + boxd_executor._TIMEOUT_GRACE_S + boxd_executor._DEFAULT_IDLE_LIFETIME_S
    assert machines.calls[1] == ("ready", "m-1")


def test_execute_code_returns_stdout_and_deletes_the_machine():
    machines = FakeMachines(on_run=lambda fs, script: (0, "hello\n", "warn"))
    executor = _executor(machines)
    exitcode, logs, stderr = executor.execute_code(code="print('hello')", work_dir="/app")
    assert (exitcode, logs, stderr) == (0, "hello\n", "warn")
    assert machines.deleted == ["m-1"]
    assert executor.machine_id is None


def test_execute_code_failure_puts_stderr_in_logs():
    machines = FakeMachines(on_run=lambda fs, script: (1, "partial", "ValueError: bad"))
    exitcode, logs, stderr = _executor(machines).execute_code(code="raise ValueError('bad')")
    assert exitcode == 1
    assert logs == "ValueError: bad"
    assert stderr == "ValueError: bad"


def test_code_runs_in_the_workspace_with_env_and_a_bounded_timeout():
    seen = {}

    def on_run(fs, script):
        seen["script"] = script
        return 0, "", ""

    machines = FakeMachines(on_run=on_run)
    _executor(machines, timeout=42).execute_code(code="print(2)")
    _, machine_id, command, cwd, env, timeout = next(
        c for c in machines.calls if c[0] == "exec" and c[2][0] == "bash" and "python3 /home" in c[2][2]
    )
    assert machine_id == "m-1"
    assert cwd == WORK
    assert env["MPLBACKEND"] == "Agg"
    assert command[2].startswith("timeout -k 5 42 python3 /home/boxd/.bisheng/run-")
    assert timeout == 42 + boxd_executor._TIMEOUT_GRACE_S
    assert seen["script"] == "print(2)"


def test_timeout_is_reported_as_timeout_error():
    machines = FakeMachines(on_run=lambda fs, script: (124, "", ""))
    executor = _executor(machines, keep_sandbox=False)
    result = executor.run("import time; time.sleep(999)")
    assert result["error"]["name"] == "TimeoutError"
    assert "stopped after 300 seconds" in result["stderr"][0]


def test_file_list_is_uploaded_into_the_workspace(tmp_path):
    source = tmp_path / "a.csv"
    source.write_text("x,y\n1,2\n")
    machines = FakeMachines()
    executor = BoxdCodeExecutor(
        minio={}, api_key="k", file_list=[SimpleNamespace(path="./uploads/a.csv", data=str(source))]
    )
    executor._client = SimpleNamespace(machines=machines)
    executor.init_sandbox()
    assert machines.fs[f"{WORK}/uploads/a.csv"] == b"x,y\n1,2\n"


def test_run_reports_new_files_and_writes_products_back(tmp_path):
    def on_run(fs, script):
        fs._touch(f"{WORK}/output/report.md", b"# done")
        fs._touch(f"{WORK}/scratch/tmp.txt", b"t")
        fs._touch(f"{WORK}/.cache/x", b"hidden")
        return 0, "ok\n", ""

    written = {}
    backend = SimpleNamespace(write=lambda path, content: written.__setitem__(path, content))
    machines = FakeMachines(on_run=on_run)
    executor = _executor(machines, workspace_backend=backend, local_sync_path=str(tmp_path))
    result = executor.run("...")
    assert result["error"] is None
    assert result["stdout"] == ["ok\n"]
    assert sorted(result["new_files"], key=lambda f: f["path"]) == [
        {"path": "output/report.md", "size": 6, "is_product": True},
        {"path": "scratch/tmp.txt", "size": 1, "is_product": False},
    ]
    assert written == {"output/report.md": b"# done", "scratch/tmp.txt": b"t"}
    assert (tmp_path / "output" / "report.md").read_bytes() == b"# done"
    assert not (tmp_path / ".cache").exists()


def test_keep_sandbox_reuses_one_machine_and_close_deletes_it():
    machines = FakeMachines(on_run=lambda fs, script: (0, "", ""))
    executor = _executor(machines)
    executor.keep_sandbox = True
    executor.run("a = 1")
    executor.run("a = 2")
    assert [c for c in machines.calls if c[0] == "create"].__len__() == 1
    assert machines.deleted == []
    executor.close()
    assert machines.deleted == ["m-1"]


def test_close_tolerates_a_machine_that_is_already_gone():
    machines = FakeMachines()
    executor = _executor(machines)
    executor.init_sandbox()
    machines.deleted.append("m-1")
    executor.close()
    assert executor.machine_id is None


def test_failed_setup_deletes_the_new_machine():
    machines = FakeMachines()

    def not_ready(machine_id):
        raise TimeoutError("not ready")

    machines.wait_until_ready = not_ready
    executor = _executor(machines)
    with pytest.raises(TimeoutError):
        executor.init_sandbox()
    assert machines.deleted == ["m-1"]


def test_large_undeclared_files_are_not_pushed():
    machines = FakeMachines()
    executor = _executor(machines)
    executor._materialize_working_set = lambda: {"uploads/big.bin": b"x" * (SIZE_AUTOPUSH + 1), "uploads/s.txt": "s"}
    result = executor.run("pass")
    assert "uploads/big.bin" in result["copy_in_hint"]
    assert f"{WORK}/uploads/s.txt" in machines.fs
    assert f"{WORK}/uploads/big.bin" not in machines.fs


def test_new_images_are_uploaded_to_minio(monkeypatch: pytest.MonkeyPatch):
    def on_run(fs, script):
        fs._touch(f"{WORK}/output/chart.png", b"\x89PNG")
        return 0, "", ""

    uploaded = []
    machines = FakeMachines(on_run=on_run)
    executor = _executor(machines)
    executor.minio = {"endpoint": "minio:9000"}
    monkeypatch.setattr(
        executor, "upload_minio", lambda name, path: uploaded.append(open(path, "rb").read()) or f"url/{name}"
    )
    result = executor.run("...")
    assert uploaded == [b"\x89PNG"]
    assert result["file_list"][0].startswith("url/")


def test_factory_builds_the_boxd_executor():
    executor = build_code_executor("boxd", minio={}, config={"boxd": {"api_key": "k", "region": "nyc"}})
    assert isinstance(executor, BoxdCodeExecutor)
    assert executor.region == "nyc"
    assert executor.machine_id is None


def test_workspace_is_created_outside_itself_before_anything_runs_in_it():
    machines = FakeMachines()
    executor = _executor(machines)
    executor.init_sandbox()
    prepare = next(c for c in machines.calls if c[0] == "exec" and c[2][2].startswith("mkdir -p"))
    assert prepare[3] == "/"
    assert prepare[2][2] == f'mkdir -p {WORK}/output /home/boxd/.bisheng "$(python3 -m site --user-site)"'


def test_file_names_cannot_escape_the_sync_dir(tmp_path):
    def on_run(fs, script):
        # A directory named "q\n.." makes a newline-split listing read "../evil".
        fs._touch(f"{WORK}/q\n../evil", b"pwned")
        fs._touch(f"{WORK}/output/tab\tname.txt", b"ok")
        return 0, "", ""

    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    written = {}
    backend = SimpleNamespace(write=lambda path, content: written.__setitem__(path, content))
    executor = _executor(FakeMachines(on_run=on_run), workspace_backend=backend, local_sync_path=str(sync_dir))
    result = executor.run("...")
    assert not (tmp_path / "evil").exists()
    assert [f["path"] for f in result["new_files"]] == ["output/tab\tname.txt"]
    assert set(written) == {"output/tab\tname.txt"}
    assert (sync_dir / "output" / "tab\tname.txt").read_bytes() == b"ok"


def test_unsafe_paths_are_rejected():
    for bad in ("../x", "/etc/passwd", "a/../../x", "a\n..", "./a", ""):
        assert boxd_executor._safe_rel_path(bad) is None
    assert boxd_executor._safe_rel_path("output/a b.txt") == "output/a b.txt"


def test_a_failed_delete_does_not_hide_the_result():
    from boxd.errors import APIConnectionError

    machines = FakeMachines(on_run=lambda fs, script: (0, "done\n", ""))

    def broken_delete(machine_id):
        raise APIConnectionError("connection reset")

    machines.delete = broken_delete
    exitcode, logs, _ = _executor(machines).execute_code(code="print('done')")
    assert (exitcode, logs) == (0, "done\n")


def test_only_images_under_output_are_uploaded(monkeypatch: pytest.MonkeyPatch):
    def on_run(fs, script):
        fs._touch(f"{WORK}/scratch/tmp.png", b"\x89PNG")
        return 0, "", ""

    executor = _executor(FakeMachines(on_run=on_run))
    executor.minio = {"endpoint": "minio:9000"}
    monkeypatch.setattr(executor, "upload_minio", lambda name, path: pytest.fail("uploaded a scratch image"))
    assert executor.run("...")["file_list"] == []


def test_kept_machine_renews_its_delete_timer_on_every_run():
    machines = FakeMachines()
    executor = _executor(machines, timeout=60, idle_lifetime=600)
    executor.keep_sandbox = True
    executor.run("a = 1")
    executor.run("a = 2")
    lease = 60 + boxd_executor._TIMEOUT_GRACE_S + 600
    assert machines.calls[0][2]["delete_after"] == lease
    # Each run ends with the idle timer; the next run first restores the full one.
    assert [c for c in machines.calls if c[0] == "delete_after"] == [
        ("delete_after", "m-1", 600),
        ("delete_after", "m-1", lease),
        ("delete_after", "m-1", 600),
    ]


def test_kept_machine_whose_timer_fired_is_replaced():
    machines = FakeMachines(on_run=lambda fs, script: (0, "again\n", ""))
    executor = _executor(machines)
    executor.keep_sandbox = True
    executor.run("a = 1")
    machines.deleted.append("m-1")
    machines.create = lambda name, **kwargs: (
        machines.calls.append(("create", name, kwargs)) or SimpleNamespace(id="m-2", name=name)
    )
    result = executor.run("print('again')")
    assert executor.machine_id == "m-2"
    assert result["stdout"] == ["again\n"]


# --- deliverables (same contract as the E2B executor) ---------------------------


def _collecting(machines: FakeMachines, monkeypatch: pytest.MonkeyPatch, collect: bool = True):
    uploaded: list[tuple[str, bytes]] = []

    def upload(name, path):
        with open(path, "rb") as f:
            uploaded.append((name, f.read()))
        return f"http://h/tmp-dir/{name}"

    executor = _executor(machines)
    executor.keep_sandbox = True
    executor.minio = {"endpoint": "minio:9000"}
    executor.collect_deliverables = collect
    monkeypatch.setattr(executor, "upload_minio", upload)
    return executor, uploaded


def _writes(files: dict, exit_code: int = 0):
    def on_run(fs, script):
        for rel, data in on_run.files.items():
            fs._touch(f"{WORK}/{rel}", data)
        return exit_code, "", "Traceback" if exit_code else ""

    on_run.files = files
    return on_run


def test_nested_output_file_is_published(monkeypatch: pytest.MonkeyPatch):
    executor, uploaded = _collecting(FakeMachines(on_run=_writes({"output/reports/w.docx": b"DOCX"})), monkeypatch)
    result = executor.run("save()")
    (entry,) = executor.published_deliverables
    assert (entry["path"], entry["name"], entry["size"]) == ("output/reports/w.docx", "w.docx", 4)
    assert result["file_list"] == [entry["url"]]
    ((name, content),) = uploaded
    assert name.endswith(".docx") and content == b"DOCX"


def test_rewritten_output_is_published_again_and_unchanged_is_not(monkeypatch: pytest.MonkeyPatch):
    on_run = _writes({"output/a.xlsx": b"v1"})
    executor, uploaded = _collecting(FakeMachines(on_run=on_run), monkeypatch)
    executor.run("save()")
    on_run.files = {}
    executor.run("print(1)")
    on_run.files = {"output/a.xlsx": b"v2-longer"}
    result = executor.run("save()")
    assert [c for _, c in uploaded] == [b"v1", b"v2-longer"]
    assert result["new_files"] == [{"path": "output/a.xlsx", "size": 9, "is_product": True}]


def test_scratch_files_are_not_published(monkeypatch: pytest.MonkeyPatch):
    on_run = _writes({"scratch/t.csv": b"t", "output/r.pdf": b"p"})
    executor, _ = _collecting(FakeMachines(on_run=on_run), monkeypatch)
    result = executor.run("save()")
    assert [e["path"] for e in executor.published_deliverables] == ["output/r.pdf"]
    assert {f["path"] for f in result["new_files"]} == {"scratch/t.csv", "output/r.pdf"}


def test_failed_run_publishes_no_deliverables(monkeypatch: pytest.MonkeyPatch):
    on_run = _writes({"output/half.docx": b"h"}, exit_code=1)
    executor, uploaded = _collecting(FakeMachines(on_run=on_run), monkeypatch)
    executor.run("boom()")
    assert uploaded == []
    assert executor.published_deliverables == []


def test_collection_off_uploads_only_chart_images(monkeypatch: pytest.MonkeyPatch):
    on_run = _writes({"output/a.docx": b"a", "output/c.png": b"\x89PNG"})
    executor, uploaded = _collecting(FakeMachines(on_run=on_run), monkeypatch, collect=False)
    result = executor.run("save()")
    assert [c for _, c in uploaded] == [b"\x89PNG"]
    assert len(result["file_list"]) == 1
    assert executor.published_deliverables == []


def test_parallel_runs_on_a_kept_machine_are_serialised():
    import threading

    inside = []
    overlap = []

    def on_run(fs, script):
        inside.append(1)
        if len(inside) > 1:
            overlap.append(True)
        threading.Event().wait(0.05)
        inside.pop()
        return 0, "", ""

    machines = FakeMachines(on_run=on_run)
    executor = _executor(machines)
    executor.keep_sandbox = True
    threads = [threading.Thread(target=executor.run, args=("x",)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlap == []
    assert len([c for c in machines.calls if c[0] == "create"]) == 1


def test_changed_files_are_mirrored_into_the_session_workspace(tmp_path, monkeypatch: pytest.MonkeyPatch):
    on_run = _writes({"output/r.csv": b"n,square"})
    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    executor = _executor(FakeMachines(on_run=on_run), local_sync_path=str(sync_dir), workspace_prefix="workspace/c-1")
    executor.keep_sandbox = True
    mirrored: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(executor, "sync_to_workspace", lambda d, paths: mirrored.append((d, list(paths))) or len(paths))
    executor.run("save()")
    on_run.files = {}
    executor.run("print(1)")
    assert mirrored == [(str(sync_dir), ["output/r.csv"]), (str(sync_dir), [])]
    assert (sync_dir / "output" / "r.csv").read_bytes() == b"n,square"


def test_a_failed_idle_timer_update_does_not_hide_the_result():
    from boxd.errors import APIConnectionError

    machines = FakeMachines(on_run=lambda fs, script: (0, "ok\n", ""))

    def broken(machine_id, seconds):
        raise APIConnectionError("connection reset")

    executor = _executor(machines)
    executor.keep_sandbox = True
    executor.init_sandbox()
    machines.set_delete_after = broken
    assert executor.run("print('ok')")["stdout"] == ["ok\n"]


# --- review fixes ----------------------------------------------------------------


def test_a_file_that_cannot_be_read_does_not_break_this_or_later_runs(tmp_path):
    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    machines = FakeMachines(on_run=_writes({"output/ok.txt": b"ok", "output/gone.txt": b"x"}))
    real_download = machines._download

    def download(machine_id, path):
        if path.endswith("gone.txt"):
            raise NotFoundError("no such file")
        return real_download(machine_id, path)

    machines.files.download = download
    written = {}
    backend = SimpleNamespace(write=lambda path, content: written.__setitem__(path, content))
    executor = _executor(machines, workspace_backend=backend, local_sync_path=str(sync_dir))
    executor.keep_sandbox = True
    results = [executor.run(f"print({k})") for k in range(3)]
    assert all(r["error"] is None for r in results)
    assert written == {"output/ok.txt": b"ok"}
    assert (sync_dir / "output" / "ok.txt").read_bytes() == b"ok"
    assert "output/gone.txt" not in executor.sandbox_file_cache


def test_non_utf8_file_names_are_skipped():
    def on_run(fs, script):
        fs.raw_names.append(b"output/\xb2\xe2.txt\x003\x009.0\x00")
        fs._touch(f"{WORK}/output/fine.txt", b"ok")
        return 0, "", ""

    result = _executor(FakeMachines(on_run=on_run)).run("...")
    assert [f["path"] for f in result["new_files"]] == ["output/fine.txt"]


def test_pycache_is_not_copied_out():
    on_run = _writes({"helpers/__pycache__/m.cpython-312.pyc": b"pyc", "output/r.txt": b"r"})
    machines = FakeMachines(on_run=on_run)
    result = _executor(machines).run("...")
    assert [f["path"] for f in result["new_files"]] == ["output/r.txt"]
    find = next(c[2] for c in machines.calls if c[0] == "exec" and c[2][0] == "find")
    assert "*/__pycache__/*" in find


def test_a_prewarmed_machine_gets_only_the_idle_timer():
    machines = FakeMachines()
    executor = BoxdCodeExecutor(minio={}, api_key="k", idle_lifetime=120)
    executor._client = SimpleNamespace(machines=machines)
    executor.keep_sandbox = True
    executor.init_sandbox()
    assert machines.calls[0][2]["delete_after"] == 120


def test_a_replacement_machine_gets_the_synced_files_back(tmp_path):
    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    on_run = _writes({"scratch/step1.csv": b"a,b"})
    machines = FakeMachines(on_run=on_run)
    executor = _executor(machines, local_sync_path=str(sync_dir))
    executor.keep_sandbox = True
    executor.run("step1()")
    machines.deleted.append("m-1")
    machines.fs.clear()
    machines.create = lambda name, **kwargs: SimpleNamespace(id="m-2", name=name)
    on_run.files = {}
    executor.run("step2()")
    assert executor.machine_id == "m-2"
    assert machines.fs[f"{WORK}/scratch/step1.csv"] == b"a,b"


def test_a_failed_run_is_not_mirrored_into_the_session_workspace(tmp_path, monkeypatch: pytest.MonkeyPatch):
    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    executor = _executor(
        FakeMachines(on_run=_writes({"output/half.csv": b"h"}, exit_code=1)), local_sync_path=str(sync_dir)
    )
    monkeypatch.setattr(executor, "sync_to_workspace", lambda d, paths: pytest.fail("mirrored a failed run"))
    assert executor.run("boom()")["error"]["name"] == "ExitCode"
