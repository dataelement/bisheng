"""boxd code executor against the real boxd API.

Skipped unless BOXD_E2E=1 and BOXD_API_KEY are set. Every test deletes the
machine it created. Optional: BOXD_REGION, BOXD_E2E_NAME_PREFIX, and
BOXD_E2E_LABELS ("k=v,k=v") to tag the machines.

    BOXD_E2E=1 BOXD_API_KEY=... uv run pytest test/sandbox/test_boxd_executor_live.py -v
"""

from __future__ import annotations

import hashlib
import os
import time

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("BOXD_E2E") != "1" or not os.environ.get("BOXD_API_KEY"),
    reason="set BOXD_E2E=1 and BOXD_API_KEY to run against boxd",
)


def _labels() -> dict:
    pairs = [p.split("=", 1) for p in os.environ.get("BOXD_E2E_LABELS", "").split(",") if "=" in p]
    return {k.strip(): v.strip() for k, v in pairs}


def _executor(**kwargs):
    from bisheng_langchain.gpts.tools.code_interpreter.boxd_executor import BoxdCodeExecutor

    return BoxdCodeExecutor(
        minio={},
        api_key=os.environ["BOXD_API_KEY"],
        region=os.environ.get("BOXD_REGION") or None,
        name_prefix=os.environ.get("BOXD_E2E_NAME_PREFIX", "bisheng-e2e-"),
        labels=_labels(),
        **kwargs,
    )


def _assert_deleted(executor, machine_id: str):
    from boxd.errors import NotFoundError

    with pytest.raises(NotFoundError):
        executor._boxd().machines.get(machine_id)


def test_execute_code_runs_python_and_deletes_the_machine():
    executor = _executor()
    started = time.monotonic()
    executor.init_sandbox()
    machine_id = executor.machine_id
    machine = executor._boxd().machines.get(machine_id)
    assert machine.networking.isolated is True
    assert machine.labels["app"] == "bisheng"

    exitcode, logs, stderr = executor.execute_code(code="import sys\nprint('hello from boxd', sys.version_info[0])")
    print(f"create + run + delete: {time.monotonic() - started:.1f}s")
    assert exitcode == 0
    assert logs == "hello from boxd 3\n"
    assert stderr == ""
    _assert_deleted(executor, machine_id)


def test_execute_code_failure_returns_the_traceback():
    exitcode, logs, _ = _executor().execute_code(code="raise ValueError('bad input')")
    assert exitcode == 1
    assert "ValueError: bad input" in logs


def test_a_run_over_its_timeout_is_stopped():
    executor = _executor()
    started = time.monotonic()
    exitcode, logs, _ = executor.execute_code(code="import time\ntime.sleep(60)", timeout=3)
    assert exitcode == 124
    assert "stopped after 3 seconds" in logs
    assert time.monotonic() - started < 40


def test_task_mode_keeps_files_between_runs_and_syncs_products(tmp_path):
    upload = tmp_path / "input.csv"
    upload.write_text("a,b\n1,2\n3,4\n")
    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    written: dict[str, bytes] = {}

    class _Workspace:
        def write(self, path, content):
            written[path] = content

    class _Entry:
        path = "./uploads/input.csv"
        data = str(upload)

    executor = _executor(
        keep_sandbox=True,
        timeout=600,
        file_list=[_Entry()],
        local_sync_path=str(sync_dir),
        workspace_backend=_Workspace(),
    )
    try:
        first = executor.run(
            "import csv, os\n"
            "rows = list(csv.reader(open('uploads/input.csv')))\n"
            "os.makedirs('output', exist_ok=True)\n"
            "open('output/sum.txt', 'w').write(str(sum(int(r[1]) for r in rows[1:])))\n"
            "open('scratch.bin', 'wb').write(os.urandom(5 * 1024 * 1024))\n"
            "print('rows', len(rows))"
        )
        assert first["error"] is None
        assert first["stdout"] == ["rows 3\n"]
        paths = {f["path"]: f for f in first["new_files"]}
        assert paths["output/sum.txt"]["is_product"] is True
        assert paths["scratch.bin"]["size"] == 5 * 1024 * 1024
        assert written["output/sum.txt"] == b"6"
        assert (sync_dir / "output" / "sum.txt").read_text() == "6"
        local = (sync_dir / "scratch.bin").read_bytes()
        assert hashlib.sha256(local).hexdigest() == hashlib.sha256(written["scratch.bin"]).hexdigest()

        second = executor.run(
            "import hashlib\nprint(open('output/sum.txt').read(), hashlib.sha256(open('scratch.bin','rb').read()).hexdigest())"
        )
        assert second["stdout"] == [f"6 {hashlib.sha256(local).hexdigest()}\n"]
        assert second["new_files"] == []
    finally:
        machine_id = executor.machine_id
        executor.close()
    _assert_deleted(executor, machine_id)


def test_pip_install_and_a_saved_chart(monkeypatch: pytest.MonkeyPatch):
    executor = _executor(keep_sandbox=True, timeout=600)
    executor.minio = {"endpoint": "unused"}
    uploaded: list[bytes] = []
    monkeypatch.setattr(
        executor, "upload_minio", lambda name, path: uploaded.append(open(path, "rb").read()) or f"minio/{name}"
    )
    try:
        result = executor.run(
            "import subprocess, sys\n"
            "subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'matplotlib'], check=True)\n"
            "import matplotlib.pyplot as plt\n"
            "import os\n"
            "os.makedirs('output', exist_ok=True)\n"
            "plt.plot([1, 2, 3], [1, 4, 9])\n"
            "plt.savefig('output/chart.png')\n"
            "print('saved')"
        )
        assert result["error"] is None, result
        assert result["stdout"][-1].endswith("saved\n")
        assert result["file_list"][0].startswith("minio/")
        assert uploaded[0][:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        executor.close()


def test_a_wrong_api_key_fails_with_an_authentication_error():
    from boxd.errors import AuthenticationError

    from bisheng_langchain.gpts.tools.code_interpreter.boxd_executor import BoxdCodeExecutor

    wrong_key = "not-a-boxd-key"
    executor = BoxdCodeExecutor(minio={}, api_key=wrong_key, region=os.environ.get("BOXD_REGION") or None)
    with pytest.raises(AuthenticationError):
        executor.execute_code(code="print(1)")


def test_odd_file_names_never_leave_the_sync_dir(tmp_path):
    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    executor = _executor(local_sync_path=str(sync_dir))
    result = executor.run(
        "import os\n"
        "os.makedirs('q\\n..', exist_ok=True)\n"
        "open('q\\n../evil', 'w').write('x')\n"
        "os.makedirs('output', exist_ok=True)\n"
        "open('output/tab\\tname.txt', 'w').write('ok')\n"
    )
    assert result["error"] is None, result
    assert [f["path"] for f in result["new_files"]] == ["output/tab\tname.txt"]
    assert not (tmp_path / "evil").exists()
    assert (sync_dir / "output" / "tab\tname.txt").read_text() == "ok"


def test_kept_machine_renews_its_delete_timer_and_publishes_deliverables(monkeypatch: pytest.MonkeyPatch):
    executor = _executor(keep_sandbox=True, timeout=120, idle_lifetime=600)
    executor.minio = {"endpoint": "unused"}
    executor.collect_deliverables = True
    uploaded: list[bytes] = []
    monkeypatch.setattr(
        executor, "upload_minio", lambda name, path: uploaded.append(open(path, "rb").read()) or f"minio/{name}"
    )
    try:
        first = executor.run("import os\nos.makedirs('output/reports')\nopen('output/reports/r.md', 'w').write('v1')")
        assert first["error"] is None, first
        machines = executor._boxd().machines
        deadline = machines.get(executor.machine_id).delete_at
        assert deadline is not None
        time.sleep(2)
        second = executor.run("open('output/reports/r.md', 'w').write('version 2')")
        assert second["error"] is None, second
        assert machines.get(executor.machine_id).delete_at > deadline
        assert uploaded == [b"v1", b"version 2"]
        assert [e["path"] for e in executor.published_deliverables] == ["output/reports/r.md"] * 2
        assert second["file_list"] == [executor.published_deliverables[-1]["url"]]
    finally:
        machine_id = executor.machine_id
        executor.close()
    _assert_deleted(executor, machine_id)
