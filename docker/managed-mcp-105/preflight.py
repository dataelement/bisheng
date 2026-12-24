"""Validate deployment input shape without printing values or changing the host."""

import base64
import binascii
import ipaddress
import os
import re
import sys
from pathlib import Path, PurePosixPath

try:
    import yaml
except ImportError:  # the backend config check then falls back to a textual one
    yaml = None

# The only UserInfo address the enable window may use: the loopback TLS proxy.
EXPECTED_USERINFO_URL = "https://127.0.0.1:19102/auth/oauth2/userinfo"

IMAGE_KEYS = ("MCP_TLS_PROXY_IMAGE", "MCP_GATEWAY_IMAGE")
DEPENDENCY_IMAGE_KEYS = ("MCP_TEST_REDIS_IMAGE", "MCP_TEST_MYSQL_IMAGE")
# 105 cannot query Docker Hub. These two official images are transferred offline
# and identified by their image config content ID; nothing else may use a bare ID.
APPROVED_OFFLINE_IMAGES = {
    "MCP_TLS_PROXY_IMAGE": "sha256:f603a61590af41c726dca7900c169a4c4768f834e540170da73e295f6726ba9b",
    "MCP_TEST_MYSQL_IMAGE": "sha256:6cd09145362dfe6831b14545de3d5fd6cc75c37cfd6ef8561429c1fc73518b39",
}
HOST_KEYS = ("MCP_BACKEND_TLS_HOST", "MCP_TEST_REDIS_HOST")
DIR_KEYS = ("MCP_BACKEND_PROXY_PKI", "MCP_IAM_PROXY_PKI", "MCP_GATEWAY_PKI")
FILE_KEYS = (
    "MCP_IAM_ALLOW_FILE",
    "MCP_GATEWAY_BASE_CONFIG",
    "MCP_BACKEND_CA_BUNDLE",
    "MCP_TEST_REDIS_CONFIG",
    "MCP_TEST_MYSQL_USER_FILE",
    "MCP_TEST_MYSQL_ROOT_FILE",
    "MCP_BACKEND_TEST_CONFIG",
)
REQUIRED = (
    *IMAGE_KEYS,
    *DEPENDENCY_IMAGE_KEYS,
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
    "MCP_TEST_GATEWAY_LICENSE",
    "MCP_BACKEND_CONFIG_TARGET",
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


def read_database_secret(path):
    """Read a secret the way the MySQL entrypoint does: only trailing newlines go."""
    return Path(path).read_bytes().rstrip(b"\n")


def database_secret_errors(env):
    errors = []
    secrets = {}
    for key in ("MCP_TEST_MYSQL_USER_FILE", "MCP_TEST_MYSQL_ROOT_FILE"):
        try:
            raw = read_database_secret(env[key])
        except (OSError, UnicodeError):
            errors.append(f"{key}: unreadable database secret")
            continue
        if not raw:
            errors.append(f"{key}: empty database secret")
        elif b"\r" in raw or raw != raw.strip():
            # The entrypoint keeps CR and surrounding blanks, so the database
            # would receive a different password than the gateway uses.
            errors.append(f"{key}: must not contain CR or surrounding whitespace")
        secrets[key] = raw
    if (
        len(secrets) == 2
        and secrets["MCP_TEST_MYSQL_USER_FILE"] == secrets["MCP_TEST_MYSQL_ROOT_FILE"]
    ):
        errors.append("MCP_TEST_MYSQL_USER_FILE: must differ from the root secret")
    if "MCP_TEST_MYSQL_USER_FILE" in secrets:
        try:
            expected = env["MCP_TEST_DATASOURCE_PASSWORD"].encode("utf-8")
        except UnicodeError:
            # A traceback here would print the offending character.
            errors.append("MCP_TEST_DATASOURCE_PASSWORD: not valid UTF-8")
        else:
            if secrets["MCP_TEST_MYSQL_USER_FILE"] != expected:
                errors.append(
                    "MCP_TEST_DATASOURCE_PASSWORD: must match the database user secret file"
                )
    return errors


def redis_config_errors(env):
    try:
        lines = (
            Path(env["MCP_TEST_REDIS_CONFIG"]).read_text(encoding="utf-8").splitlines()
        )
    except (OSError, UnicodeError):
        return ["MCP_TEST_REDIS_CONFIG: unreadable Redis config"]
    # Redis rebuilds its address list from every bind line and keeps the last
    # password directive, so only the last occurrence of each is what it uses.
    directives = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(None, 1)
        directives[parts[0].lower()] = parts[1].strip() if len(parts) > 1 else ""
    errors = []
    # Redis 7 listens on loopback only unless told otherwise, and the gateway
    # reaches this instance from another container on the internal network.
    if "0.0.0.0" not in directives.get("bind", "").split():
        errors.append("MCP_TEST_REDIS_CONFIG: bind must allow the gateway network")
    requirepass = directives.get("requirepass")
    if (
        requirepass
        and len(requirepass) >= 2
        and requirepass[0] == requirepass[-1]
        and requirepass[0] in "\"'"
    ):
        requirepass = requirepass[1:-1]
    if requirepass != env["MCP_TEST_REDIS_PASSWORD"]:
        errors.append(
            "MCP_TEST_REDIS_CONFIG: requirepass must match MCP_TEST_REDIS_PASSWORD"
        )
    return errors


def tolerant_load(text):
    """Parse YAML without constructing objects from unknown tags such as !env."""

    class Loader(yaml.SafeLoader):
        pass

    def unknown(loader, tag_suffix, node):
        if isinstance(node, yaml.ScalarNode):
            return loader.construct_scalar(node)
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node)
        return loader.construct_mapping(node)

    Loader.add_multi_constructor(None, unknown)
    return yaml.load(text, Loader=Loader)


def backend_copy_errors(env):
    try:
        text = Path(env["MCP_BACKEND_TEST_CONFIG"]).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ["MCP_BACKEND_TEST_CONFIG: unreadable backend config copy"]
    if yaml is not None:
        try:
            sso = tolerant_load(text)["open_api"]["qwenwork_sso"]
            enabled = sso["mcp_enabled"] is True
            url = sso["userinfo_url"]
        except (AttributeError, KeyError, TypeError, yaml.YAMLError):
            return [
                "MCP_BACKEND_TEST_CONFIG: open_api.qwenwork_sso.mcp_enabled and userinfo_url are required"
            ]
        errors = []
        if not enabled:
            errors.append(
                "MCP_BACKEND_TEST_CONFIG: open_api.qwenwork_sso.mcp_enabled must be true"
            )
        # Any other address, including the plain relay on 9102 or a shared SSO
        # endpoint, would make the backend's host port an entry for real tokens.
        if url != EXPECTED_USERINFO_URL:
            errors.append(
                "MCP_BACKEND_TEST_CONFIG: open_api.qwenwork_sso.userinfo_url must be the loopback TLS proxy URL"
            )
        return errors
    # Without PyYAML the check is textual and cannot prove where the keys sit.
    errors = []
    if not re.search(r"^\s*mcp_enabled:\s*true\s*(#.*)?$", text, re.M):
        errors.append(
            "MCP_BACKEND_TEST_CONFIG: mcp_enabled must be true in the protected copy"
        )
    if not re.search(
        r"^\s*userinfo_url:\s*" + re.escape(EXPECTED_USERINFO_URL) + r"\s*(#.*)?$",
        text,
        re.M,
    ):
        errors.append(
            "MCP_BACKEND_TEST_CONFIG: userinfo_url must be the loopback TLS proxy URL"
        )
    return errors


def validate(env):
    errors = [f"{key}: missing" for key in REQUIRED if not env.get(key, "").strip()]
    if errors:
        return errors
    for key in IMAGE_KEYS + DEPENDENCY_IMAGE_KEYS:
        if env[key] == APPROVED_OFFLINE_IMAGES.get(key):
            continue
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
    for key in ("MCP_ORDINARY_GATEWAY_STRIP_FRAGMENT", "MCP_FRONTEND_STRIP_CONF"):
        value = env.get(key, "").strip()
        if not value:
            continue
        try:
            exists = Path(value).is_absolute() and Path(value).is_file()
        except (OSError, ValueError):
            exists = False
        if not exists:
            errors.append(f"{key}: absolute runtime path not found")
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
    # The target is a path inside the Linux container, so it is judged as POSIX
    # regardless of the machine running this check. Compose replaces a mount that
    # has the same target, so the value must be the backend's real config file.
    target = PurePosixPath(env["MCP_BACKEND_CONFIG_TARGET"])
    if (
        not target.is_absolute()
        or not target.name
        or ".." in target.parts
        or env["MCP_BACKEND_CONFIG_TARGET"].endswith("/")
        or target.suffix not in (".yaml", ".yml")
    ):
        errors.append("MCP_BACKEND_CONFIG_TARGET: absolute .yaml file path required")
    errors.extend(database_secret_errors(env))
    errors.extend(redis_config_errors(env))
    errors.extend(backend_copy_errors(env))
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
