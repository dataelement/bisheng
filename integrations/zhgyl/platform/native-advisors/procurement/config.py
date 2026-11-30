"""Strict private-file configuration for the procurement bridge."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit


FUNCTION_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


class ConfigError(Exception):
    pass


def _private(path: Path, *, maximum: int) -> bytes:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise ConfigError("private file unavailable") from exc
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid not in {0, os.geteuid()}
            or not 0 < info.st_size <= maximum
        ):
            raise ConfigError("private file ownership, mode or size is invalid")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(maximum + 1)
        if not 0 < len(raw) <= maximum:
            raise ConfigError("private file size is invalid")
        return raw
    except OSError as exc:
        raise ConfigError("private file unreadable") from exc
    finally:
        os.close(descriptor)


def client(path: Path) -> tuple[dict, str]:
    try:
        value = json.loads(_private(path, maximum=16384))
    except (ValueError, TypeError) as exc:
        raise ConfigError("client json is invalid") from exc
    if not isinstance(value, dict) or set(value) != {"base_url", "functionCode", "appKey", "appSecret"}:
        raise ConfigError("client json shape is invalid")
    if not all(isinstance(value[key], str) for key in value):
        raise ConfigError("client json values must be strings")
    parsed = urlsplit(value["base_url"])
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or not FUNCTION_RE.fullmatch(value["functionCode"])
        or not 12 <= len(value["appKey"]) <= 1024
        or not 12 <= len(value["appSecret"]) <= 4096
    ):
        raise ConfigError("client json contract is invalid")
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return value, hashlib.sha256(canonical).hexdigest()


def bridge_token() -> str:
    direct = os.environ.get("PROCUREMENT_BRIDGE_TOKEN")
    filename = os.environ.get("PROCUREMENT_BRIDGE_TOKEN_FILE")
    if bool(direct) == bool(filename):
        raise ConfigError("configure exactly one bridge token source")
    if filename:
        try:
            token = _private(Path(filename), maximum=1024).decode().strip()
        except UnicodeDecodeError as exc:
            raise ConfigError("bridge token is not UTF-8") from exc
    else:
        token = direct or ""
    if not 24 <= len(token) <= 512 or any(ch.isspace() for ch in token):
        raise ConfigError("bridge token must contain 24-512 non-space characters")
    return token
