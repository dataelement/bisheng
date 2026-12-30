"""Run each shipped entrypoint with recording executables, without services."""

import os
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ROOT / "docker/bisheng/entrypoint.sh"
IMAGE = ROOT / "src/backend/entrypoint.sh"
API = "uvicorn bisheng.main:app --host 0.0.0.0 --port 7860 --no-access-log --workers 2"
WORKER = "celery -A bisheng.worker.main worker -l info -c"
BEAT = "celery -A bisheng.worker.main beat -l info"
LINSIGHT = "python bisheng/linsight/worker.py --worker_num 1 --max_concurrency 5"


@pytest.fixture(params=[COMPOSE, IMAGE], ids=["compose", "image"])
def entrypoint(tmp_path, request):
    script = request.param
    for name in ("python", "uvicorn", "alembic", "celery"):
        executable = tmp_path / name
        executable.write_text(
            "#!/bin/sh\n"
            'command="${0##*/} $*"\n'
            'printf "%s|%s\\n" "${BISHENG_LOG_SERVICE:-}" "$command" >> "$RECORD"\n'
            'if [ "$command" = "$FAIL" ]; then exit 19; fi\n'
        )
        executable.chmod(0o755)

    def run(mode, *, fail="", status=0, **extra):
        record = tmp_path / "commands"
        env = {
            "PATH": str(tmp_path) + os.pathsep + os.defpath,
            "RECORD": str(record),
            "FAIL": fail,
            **extra,
        }
        result = subprocess.run(
            ["sh", str(script), mode],
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=10,
            env=env,
        )
        assert result.returncode == status, result.stderr
        lines = record.read_text().splitlines() if record.exists() else []
        service = extra.get("BISHENG_LOG_SERVICE", mode if script == COMPOSE else "")
        assert all(line.startswith(service + "|") for line in lines)
        return [line.split("|", 1)[1] for line in lines]

    return script, run


@pytest.mark.parametrize("fail", [False, True])
def test_api_initialization_order_and_migration_failure(entrypoint, fail):
    script, run = entrypoint
    commands = [
        "python scripts/initialize_installation.py --apply",
        "alembic upgrade head",
    ]
    if fail:
        assert run("api", fail=commands[1], status=1) == commands
        return
    if script == IMAGE:
        commands.append(
            "python -m bisheng.app_runtime.domain.services.system_profile_service"
        )
    assert run("api") == commands + [API]


def test_managed_api_uses_external_bootstrap_only_in_image(entrypoint):
    script, run = entrypoint
    if script == COMPOSE:
        assert run("api-managed", status=1) == []
    else:
        assert run("api-managed", BISHENG_API_PORT="9000", BISHENG_API_WORKERS="3") == [
            API.replace("7860", "9000").replace("workers 2", "workers 3")
        ]


@pytest.mark.parametrize("fail", [False, True])
def test_min_worker_processes_and_foreground_beat_status(entrypoint, fail):
    script, run = entrypoint
    commands = [
        f"{WORKER} 100 -P threads -Q knowledge_celery,ocr_celery,workflow_celery,celery -n min_worker@%h",
        BEAT,
    ]
    if script == COMPOSE:
        commands.append(LINSIGHT)
    observed = run("worker", fail=BEAT if fail else "", status=19 if fail else 0)
    assert sorted(observed) == sorted(commands)


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("knowledge", f"{WORKER} 50 -P threads -Q knowledge_celery -n knowledge@%h"),
        ("knowledge_ocr", f"{WORKER} 5 -P threads -Q ocr_celery -n knowledge_ocr@%h"),
        ("workflow", f"{WORKER} 100 -P threads -Q workflow_celery -n workflow@%h"),
        ("default", f"{WORKER} 100 -P threads -Q celery -n celery@%h"),
        ("linsight", LINSIGHT),
        ("beat", BEAT),
    ],
)
def test_single_role(entrypoint, mode, expected):
    _, run = entrypoint
    assert run(mode, BISHENG_LOG_SERVICE="custom") == [expected]
