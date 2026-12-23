"""Validate deployment input shape without printing values or changing the host."""

import base64
import binascii
import ipaddress
import os
import re
import sys
from pathlib import Path

IMAGE_KEYS = ("MCP_TLS_PROXY_IMAGE", "MCP_GATEWAY_IMAGE")
HOST_KEYS = ("MCP_BACKEND_TLS_HOST", "MCP_TEST_REDIS_HOST")
DIR_KEYS = ("MCP_BACKEND_PROXY_PKI", "MCP_IAM_PROXY_PKI", "MCP_GATEWAY_PKI")
FILE_KEYS = ("MCP_IAM_ALLOW_FILE", "MCP_GATEWAY_BASE_CONFIG", "MCP_BACKEND_CA_BUNDLE")
REQUIRED = (
    *IMAGE_KEYS,
    *HOST_KEYS,
    *DIR_KEYS,
    *FILE_KEYS,
    "MCP_BACKEND_CONTAINER",
    "MCP_IAM_CONTAINER",
    "MCP_BACKEND_NETWORK",
    "MCP_TEST_REDIS_PORT",
    "MCP_TEST_REDIS_PASSWORD",
    "MCP_TEST_DATASOURCE_URL",
    "MCP_TEST_DATASOURCE_USERNAME",
    "MCP_TEST_DATASOURCE_PASSWORD",
    "MCP_SERVER_STORE_PASSWORD",
    "MCP_TEST_CLIENT_TRUST_PASSWORD",
    "MCP_BACKEND_CLIENT_STORE_PASSWORD",
    "MCP_TEST_PAT_ENCRYPTION_KEY",
)


def dns_name(value):
    labels = value.split(".")
    return (
        0 < len(value) <= 253
        and value.lower() != "localhost"
        and not all(label.isdigit() for label in labels)
        and all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in labels
        )
    )


def validate(env):
    errors = [f"{key}: missing" for key in REQUIRED if not env.get(key, "").strip()]
    if errors:
        return errors
    for key in IMAGE_KEYS:
        if not re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", env[key]):
            errors.append(f"{key}: image must be pinned by digest")
    for key in HOST_KEYS:
        if not dns_name(env[key]):
            errors.append(f"{key}: private DNS name required, no IP, scheme or port")
    for key in ("MCP_BACKEND_CONTAINER", "MCP_IAM_CONTAINER", "MCP_BACKEND_NETWORK"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", env[key]):
            errors.append(f"{key}: invalid name")
    if env["MCP_BACKEND_CONTAINER"] == env["MCP_IAM_CONTAINER"]:
        errors.append("MCP_IAM_CONTAINER: must differ from backend container")
    for key in DIR_KEYS + FILE_KEYS:
        try:
            path = Path(env[key])
            exists = path.is_absolute() and (
                path.is_dir() if key in DIR_KEYS else path.is_file()
            )
        except (OSError, ValueError):
            exists = False
        if not exists:
            errors.append(f"{key}: required absolute runtime path not found")
    try:
        if not 1 <= int(env["MCP_TEST_REDIS_PORT"]) <= 65535:
            raise ValueError
    except ValueError:
        errors.append("MCP_TEST_REDIS_PORT: invalid port")
    if not env["MCP_TEST_DATASOURCE_URL"].startswith("jdbc:"):
        errors.append("MCP_TEST_DATASOURCE_URL: JDBC URL required")
    try:
        if (
            len(base64.b64decode(env["MCP_TEST_PAT_ENCRYPTION_KEY"], validate=True))
            != 32
        ):
            raise ValueError
    except (ValueError, binascii.Error):
        errors.append("MCP_TEST_PAT_ENCRYPTION_KEY: expected 32-byte Base64 value")
    if not any(error.startswith("MCP_IAM_ALLOW_FILE:") for error in errors):
        try:
            for line in (
                Path(env["MCP_IAM_ALLOW_FILE"]).read_text(encoding="utf-8").splitlines()
            ):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                match = re.fullmatch(r"allow\s+([^\s;]+);", line)
                if not match or "%" in match[1]:
                    raise ValueError
                addr = ipaddress.ip_address(match[1])
                if (
                    addr.is_unspecified
                    or addr.is_multicast
                    or (addr.is_reserved and not addr.is_loopback)
                ):
                    raise ValueError
        except (OSError, UnicodeError, ValueError):
            errors.append(
                "MCP_IAM_ALLOW_FILE: only exact IP allow entries or comments are permitted"
            )
    return errors


def main():
    violations = validate(os.environ)
    if violations:
        print("Input validation failed:", file=sys.stderr)
        for violation in violations:
            print(violation, file=sys.stderr)
        return 1
    print(
        "Input shape OK; actual DNS, certificate trust, isolation and runtime approval still required."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
