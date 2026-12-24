"""Size and age policy for opt-in, process-owned Loguru files."""

import os
import re
import socket
import stat
import sys
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

if os.name == "posix":
    import fcntl


def _open_writer(path, flags):
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.name == "posix":
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd)
        raise


@contextmanager
def _prune_lock(directory):
    if os.name != "posix":
        yield
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _remove_closed(path, snapshot):
    # All writers hold this lock until Loguru closes their file. Windows denies
    # deletion of an open file. Never follow a replacement between scan and prune.
    with path.open("rb") as stream:
        if os.name == "posix":
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = os.fstat(stream.fileno())
        if (
            not os.path.samestat(snapshot, path.lstat())
            or not os.path.samestat(snapshot, current)
            or snapshot.st_mtime_ns != current.st_mtime_ns
        ):
            return False
        if os.name == "posix":
            path.unlink()
            return True
    path.unlink()
    return True


class LogFilePolicy:
    def __init__(self, path: Path, *, rotation_mb: int, retention_days: int, max_total_mb: int):
        if min(rotation_mb, retention_days, max_total_mb) <= 0 or path.suffix != ".log":
            raise ValueError("Managed logs require a .log sink and positive rotation, retention and budget")
        self.directory = path.parent
        service = os.getenv("BISHENG_LOG_SERVICE", "backend")
        owner = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{service}-{socket.gethostname()}")
        self.path = path.with_name(f"{path.stem}.proc-{owner}-{os.getpid()}.log")
        self.pattern = re.compile(
            re.escape(path.stem) + r"\.proc-[a-zA-Z0-9_-]+-\d+"
            r"(?P<rotated>\.\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_\d{6}(?:\.\d+)?)?\.log(?:\.gz)?"
        )
        self.max_bytes = max_total_mb * 1_000_000
        self.max_age = retention_days * 86400
        self.rotation_bytes = rotation_mb * 1_000_000
        self.day = None

    def rotate(self, message, stream):
        if self.day is None:
            self.day = date.fromtimestamp(os.fstat(stream.fileno()).st_mtime)
        today = message.record["time"].date()
        new_day = today > self.day
        if new_day:
            self.day = today
        return new_day or stream.tell() + len(message.encode("utf-8")) > self.rotation_bytes

    def prune(self, _paths=None):
        # Loguru supplies only this PID's paths. Account for the whole family,
        # including closed files left by restarted processes in the shared mount.
        try:
            with _prune_lock(self.directory):
                self._prune_closed(time.time())
        except OSError as exc:
            # Logging recursively from a Loguru retention callback deadlocks.
            print(f"Log retention failed for {self.path.name}: {exc}", file=sys.stderr)

    def _prune_closed(self, now):
        files = []
        for path in self.directory.iterdir():
            match = self.pattern.fullmatch(path.name)
            if not match:
                continue
            try:
                snapshot = path.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(snapshot.st_mode):
                continue
            # gzip is still being written until Loguru removes its source.
            if path.suffix == ".gz" and path.with_suffix("").exists():
                continue
            files.append((snapshot.st_mtime, path, snapshot, match["rotated"]))

        total = sum(snapshot.st_size for _, _, snapshot, _ in files)
        for mtime, path, snapshot, rotated in sorted(files):
            if now - mtime < self.max_age and total <= self.max_bytes:
                break
            # Allow the close -> rename -> compression sequence to finish.
            if path.suffix == ".log" and now - mtime < (self.max_age if rotated else 60):
                continue
            try:
                if _remove_closed(path, snapshot):
                    total -= snapshot.st_size
            except (FileNotFoundError, BlockingIOError):
                continue  # Another writer rotated it or still owns it.

    def configure(self, handler):
        if handler.get("compression", "gz") != "gz" or "rotation" in handler or "retention" in handler:
            raise ValueError("Managed logs use rotation_mb, retention_days and gz compression")
        self.prune()
        handler.setdefault("compression", "gz")
        handler.update(sink=self.path, rotation=self.rotate, retention=self.prune, opener=_open_writer)
