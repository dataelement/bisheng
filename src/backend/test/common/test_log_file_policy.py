"""Real Loguru files, independent process writers and cross-process retention."""

import gzip
import os
import subprocess
import sys
import time
from pathlib import Path

from bisheng.core.log_files import LogFilePolicy, _open_writer


def test_concurrent_writers_rotate_shipped_config_without_losing_events(tmp_path):
    script = """
import os, sys, pathlib
from loguru import logger
from ruamel.yaml import YAML
from bisheng.core.logger import LoggerConf, set_logger_config

root, role = sys.argv[1:]
os.environ["BISHENG_LOG_SERVICE"] = role
source = pathlib.Path("../../docker/bisheng/config/config.yaml").read_text()
section = source.split("\\nlogger_conf:",1)[1].split("\\n# ═",1)[0]
config = LoggerConf(**YAML(typ="safe").load(section))
assert config.level == "INFO"
config.level = "ERROR"
for h in config.handlers:
    assert h["level"]=="INFO" and h["rotation_mb"]==100 and h["retention_days"]==3
    h["sink"] = str(pathlib.Path(root) / pathlib.Path(h["sink"]).name)
    h["rotation_mb"] = 0.016
set_logger_config(config)
set_logger_config(config)
for i in range(300):
    logger.info("{} event={}-{} {}", "k=s" if i%2 else "ordinary", role, i, "x"*256)
logger.complete()
logger.remove()
"""
    roles = ["api", "worker", "knowledge"]
    children = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(tmp_path), role],
            cwd=Path(__file__).parents[2],
            stderr=subprocess.PIPE,
            text=True,
        )
        for role in roles
    ]
    for child in children:
        _, errors = child.communicate(timeout=30)
        assert child.returncode == 0 and not errors, errors
    for stem in ("bisheng", "statistic"):
        rows = []
        assert len(list(tmp_path.glob(f"{stem}.proc-*.log"))) == len(roles)
        for role in roles:
            assert list(tmp_path.glob(f"{stem}.proc-{role}-*.log.gz"))
        for file in tmp_path.glob(f"{stem}.proc-*"):
            with gzip.open(file, "rt") if file.suffix == ".gz" else file.open() as log:
                rows.extend(line.split(" event=")[1].split()[0] for line in log)
        assert sorted(rows) == sorted(f"{role}-{i}" for role in roles for i in range(300) if stem == "bisheng" or i % 2)


def test_retention_protects_live_unrelated_and_legacy_files(tmp_path):
    def make(name, age, size=100):
        path = tmp_path / name
        path.write_bytes(b"x" * size)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    policy = LogFilePolicy(tmp_path / "bisheng.log", rotation_mb=1, retention_days=3, max_total_mb=1)
    legacy = make("bisheng.log", 400000)
    foreign = make("statistic.proc-worker-host-1.log", 400000)
    link = tmp_path / "bisheng.proc-worker-host-123.log"
    link.symlink_to(legacy)
    expired = make("bisheng.proc-api-old-11.log", 400000)
    oldest = make("bisheng.proc-worker-host-12.2026-12-21_12-00-00_000001.log.gz", 3600, 650000)
    recent = make("bisheng.proc-api-host-13.2026-12-21_12-00-00_000002.log.gz", 600, 650000)
    active = make("bisheng.proc-api-host-14.log", 400000)
    with open(active, "a", opener=_open_writer):
        policy.prune()
        assert active.exists()
    assert not expired.exists() and not oldest.exists()
    assert recent.exists() and legacy.exists() and foreign.exists() and link.is_symlink()
    policy.prune()
    assert not active.exists()


def test_rollover_after_midnight_and_restart(tmp_path):
    from loguru import logger

    policy = LogFilePolicy(tmp_path / "bisheng.log", rotation_mb=1, retention_days=3, max_total_mb=2)
    policy.path.write_text("yesterday\n")
    yesterday = time.time() - 86400
    os.utime(policy.path, (yesterday, yesterday))
    handler = {}
    policy.configure(handler)
    sink = logger.add(**handler, format="{message}")
    try:
        logger.info("today")
    finally:
        logger.remove(sink)
    (archive,) = tmp_path.glob("bisheng.proc-*.log.gz")
    assert gzip.decompress(archive.read_bytes()) == b"yesterday\n"
    assert policy.path.read_text() == "today\n"
