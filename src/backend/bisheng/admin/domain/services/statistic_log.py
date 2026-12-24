"""Read a bounded snapshot of the deployment's active statistics log."""

import os
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from bisheng.common.errcode.http_error import NotFoundError

STATISTIC_LOG = Path("/app/data/statistic.log")


def open_statistic_log() -> tuple[BinaryIO, int]:
    # Check the opened descriptor so rotation cannot swap in a different file.
    try:
        stream = open(
            STATISTIC_LOG, "rb", opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
        )
    except OSError:
        raise NotFoundError.http_exception() from None
    try:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise NotFoundError.http_exception()
        return stream, info.st_size
    except Exception:
        stream.close()
        raise


def read_snapshot(stream: BinaryIO, remaining: int) -> Iterator[bytes]:
    with stream:
        while remaining > 0:
            block = stream.read(min(remaining, 64 * 1024))
            if not block:
                break
            remaining -= len(block)
            yield block
