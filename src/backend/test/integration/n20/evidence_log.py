"""Append-only safe evidence: no SQL text/parameters, credentials or raw exception bodies."""

import hashlib
import json
import secrets
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest


class EvidenceLog:
    def __init__(self, backend):
        self.backend = backend
        directory = backend.parents[1] / ".scratch-backup"
        directory.mkdir(exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.path = directory / ("n20-stable-red-" + stamp + "-" + secrets.token_hex(4) + ".jsonl")
        self.handle = self.path.open("x", encoding="utf-8")
        self.counts = {"passed": 0, "failed": 0, "skipped": 0, "setup_errors": 0, "teardown_errors": 0}

    def write(self, event):
        self.handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        self.handle.flush()

    def pytest_configure(self, config):
        config._n20_evidence = self
        root = self.backend.parents[1]
        paths = [Path(__file__), *Path(__file__).parent.glob("*.py")]
        hashes = {
            str(path.relative_to(root)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in set(paths)
        }
        production_diff = subprocess.check_output(
            ["git", "-C", str(root), "diff", "--name-only", "--", "src/backend/bisheng"], text=True
        )
        self.write(
            {
                "event": "session_start",
                "head": subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip(),
                "production_source_unchanged": not production_diff.strip(),
                "test_source_sha256": hashes,
            }
        )

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        report = outcome.get_result()
        error_type = call.excinfo.type.__name__ if call.excinfo else None
        self.write(
            {
                "event": "test_result",
                "test": report.nodeid,
                "phase": report.when,
                "outcome": report.outcome,
                "exception_type": error_type,
            }
        )
        if report.when == "call":
            self.counts[report.outcome] += 1
        elif report.failed and report.when in ("setup", "teardown"):
            self.counts[report.when + "_errors"] += 1

    def pytest_sessionfinish(self, session, exitstatus):
        self.write({"event": "session_finish", "exit_code": int(exitstatus), **self.counts})

    def close(self):
        self.handle.close()
