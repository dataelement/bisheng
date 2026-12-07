"""Probe the registered Kunlian interfaces without consuming shared Redis messages.

Run from src/backend. The default preflight never publishes, claims or acknowledges
messages. The run command requires a private, explicit workflow test manifest.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import stat
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
import redis

APPLICATION = "bisheng-workflow"
PROTOCOL = "kunlian-workflow-candidate-v1"
STREAM_PREFIX = "kl:integration:v1:test:"


class IntegrationInputError(ValueError):
    """A fixed diagnostic; never embeds a private input or upstream response."""


def private_bytes(path: str | Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise IntegrationInputError("PRIVATE_FILE_REQUIRED")
        raw = source.read(65537)
    if len(raw) > 65536:
        raise IntegrationInputError("PRIVATE_FILE_TOO_LARGE")
    return raw


def private_json(path: str | Path) -> dict:
    try:
        data = json.loads(private_bytes(path))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise IntegrationInputError("INVALID_PRIVATE_JSON") from exc
    if not isinstance(data, dict):
        raise IntegrationInputError("INVALID_PRIVATE_JSON")
    return data


def exact_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise IntegrationInputError("INVALID_ORIGIN")
    return value.rstrip("/")


def check(name: str, status: str, **facts) -> dict:
    return {"check": name, "status": status, **facts}


def response_data(response: httpx.Response) -> dict | None:
    try:
        body = response.json()
    except (ValueError, UnicodeError):
        return None
    if not isinstance(body, dict):
        return None
    return body.get("data") if isinstance(body.get("data"), dict) else body


def redis_preflight(credentials: dict) -> list[dict]:
    allowed = {
        "host",
        "port",
        "db",
        "username",
        "password",
        "ssl_ca_certs",
        "ssl_certfile",
        "ssl_keyfile",
        "inbound_stream",
        "outbound_stream",
        "group",
    }
    required = {"host", "port", "username", "password", "ssl_ca_certs", "ssl_certfile", "ssl_keyfile"}
    if not required <= credentials.keys() or credentials.keys() - allowed:
        raise IntegrationInputError("INVALID_REDIS_CREDENTIAL_FIELDS")
    conf = dict(credentials)
    incoming = conf.pop("inbound_stream", STREAM_PREFIX + APPLICATION + ":to-partner")
    outgoing = conf.pop("outbound_stream", STREAM_PREFIX + APPLICATION + ":to-kunlian")
    group = conf.pop("group", "partner-v1")
    if (
        incoming != STREAM_PREFIX + APPLICATION + ":to-partner"
        or outgoing != STREAM_PREFIX + APPLICATION + ":to-kunlian"
        or group != "partner-v1"
        or conf.get("db", 0) != 0
        or conf["username"] != "kl-int-bisheng-workflow"
    ):
        raise IntegrationInputError("WORKFLOW_TEST_STREAM_REQUIRED")
    client = redis.Redis(
        **conf,
        ssl=True,
        ssl_cert_reqs="required",
        ssl_check_hostname=True,
        socket_connect_timeout=8,
        socket_timeout=8,
        decode_responses=True,
    )
    results = []
    try:
        results.append(check("redis_mtls_auth_ping", "PASS" if client.ping() is True else "FAIL"))
        pending = client.xpending(incoming, group)
        results.append(check("redis_inbound_group", "PASS", pending_count=pending["pending"]))
        for name, stream in (
            ("redis_cross_application_acl", STREAM_PREFIX + "bisheng-modelith:to-partner"),
            ("redis_reverse_direction_acl", outgoing),
        ):
            try:
                client.xpending(stream, group)
            except redis.exceptions.NoPermissionError:
                results.append(check(name, "PASS", outcome="NOPERM"))
            except redis.exceptions.RedisError:
                results.append(check(name, "FAIL", outcome="ACL_CHECK_INCONCLUSIVE"))
            else:
                results.append(check(name, "FAIL", outcome="UNEXPECTED_READ_ALLOWED"))
    except redis.exceptions.AuthenticationError:
        results.append(check("redis_connection", "BLOCKED", outcome="AUTHENTICATION_FAILED"))
    except (redis.exceptions.RedisError, OSError, ValueError):
        results.append(check("redis_connection", "BLOCKED", outcome="REDIS_OR_TLS_UNAVAILABLE"))
    finally:
        client.close()
    return results


async def http_preflight(client: httpx.AsyncClient, *, idp_origin: str, gateway_origin: str, workflow_origin: str):
    idp, gateway, workflow = map(exact_origin, (idp_origin, gateway_origin, workflow_origin))
    targets = [
        ("oidc_discovery", idp + "/.well-known/openid-configuration", 200),
        ("oidc_jwks", idp + "/oidc/jwks", 200),
        ("user_directory_without_key", idp + "/api/v1/integrations/user-sync/users?page_size=1", 400),
        ("workflow_capabilities", workflow + "/api/v2/workflow/capabilities", 200),
        ("workflow_health", workflow + "/health", 200),
        ("workflow_lookup_without_token", workflow + "/api/v2/workflow/invocations/e2e-kunlian-preflight", 401),
        ("workflow_session_without_token", workflow + "/api/v2/workflow/sessions/" + "0" * 32, 401),
        ("redis_v1_identity_query", idp + "/api/v1/integrations/redis/platform", 200),
        ("redis_v1_gateway_query", gateway + "/api/v1/integrations/redis/platform", 200),
    ]

    async def probe(name, url, expected):
        try:
            response = await client.get(url)
        except httpx.HTTPError:
            return check(name, "BLOCKED", outcome="HTTP_UNAVAILABLE")
        if name.startswith("redis_v1_"):
            if response.status_code == 404:
                return check(name, "BLOCKED", http_status=404, outcome="NOT_DEPLOYED")
            # These endpoints need a separate directory key. A 401/403 proves only routing.
            if response.status_code in {401, 403}:
                return check(name, "BLOCKED", http_status=response.status_code, outcome="DIRECTORY_KEY_REQUIRED")
        good = response.status_code == expected
        data = response_data(response)
        if name == "oidc_discovery":
            good = good and data is not None and data.get("issuer") == idp
        elif name == "oidc_jwks":
            good = good and data is not None and isinstance(data.get("keys"), list) and bool(data["keys"])
        elif name == "workflow_capabilities":
            good = (
                good
                and data is not None
                and (
                    data.get("protocol_version") == PROTOCOL
                    and data.get("fixed_workflow_version") is True
                    and data.get("operation_lookup") is True
                )
            )
        return check(name, "PASS" if good else "FAIL", http_status=response.status_code)

    return list(await asyncio.gather(*(probe(*target) for target in targets)))


def workflow_manifest(data: dict) -> dict:
    required = {"workflow_origin", "token_file", "workflow_id", "workflow_version_id", "input", "operation_key"}
    if data.keys() != required:
        raise IntegrationInputError("INVALID_WORKFLOW_MANIFEST_FIELDS")
    value = dict(data)
    value["workflow_origin"] = exact_origin(value["workflow_origin"])
    if not re.fullmatch(r"[0-9a-f]{32}", str(value["workflow_id"])):
        raise IntegrationInputError("INVALID_WORKFLOW_ID")
    version = value["workflow_version_id"]
    if type(version) is not int or not 0 < version <= 2**63 - 1:
        raise IntegrationInputError("FIXED_WORKFLOW_VERSION_REQUIRED")
    if not re.fullmatch(r"e2e-kunlian-[A-Za-z0-9_-]{1,100}", str(value["operation_key"])):
        raise IntegrationInputError("EXPLICIT_TEST_OPERATION_KEY_REQUIRED")
    if not isinstance(value["input"], dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in value["input"].items()
    ):
        raise IntegrationInputError("TEXT_WORKFLOW_INPUT_REQUIRED")
    return value


def verify_run(data: dict | None, manifest: dict, session_id: str | None = None) -> bool:
    if not isinstance(data, dict):
        return False
    return (
        data.get("workflow_id") == manifest["workflow_id"]
        and str(data.get("workflow_version_id")) == str(manifest["workflow_version_id"])
        and isinstance(data.get("session_id"), str)
        and re.fullmatch(r"[0-9a-f]{32}", data["session_id"]) is not None
        and (session_id is None or data["session_id"] == session_id)
    )


async def run_workflow(client: httpx.AsyncClient, manifest: dict, token: str, *, wait_seconds: float = 30):
    """Use one caller-provided operation key; never echo token, inputs or outputs."""
    value = workflow_manifest(manifest)
    base = value["workflow_origin"] + "/api/v2/workflow"
    headers = {"Authorization": "Bearer " + token}
    lookup = base + "/invocations/" + quote(value["operation_key"], safe="")
    results = []
    try:
        response = await client.get(lookup, headers=headers)
    except httpx.HTTPError:
        return [check("workflow_original_lookup", "BLOCKED", outcome="HTTP_UNAVAILABLE")]
    if response.status_code == 200 and not verify_run(response_data(response), value):
        return [check("workflow_start", "FAIL", outcome="RUN_IDENTITY_OR_VERSION_MISMATCH")]
    if response.status_code not in {200, 404}:
        return [check("workflow_original_lookup", "BLOCKED", http_status=response.status_code)]
    # A lookup has no input digest. Re-submit the same stable key so the server
    # can reject an existing operation whose parameters differ from this intent.
    payload = {k: value[k] for k in ("workflow_id", "workflow_version_id", "input")}
    try:
        response = await client.post(
            base + "/invoke", json=payload, headers=headers | {"X-Idempotency-Key": value["operation_key"]}
        )
    except httpx.HTTPError:
        # Locate the original operation, but do not mistake its existence for
        # proof that this request's parameters passed the server digest check.
        try:
            recovered = await client.get(lookup, headers=headers)
        except httpx.HTTPError:
            return [check("workflow_start", "PENDING", outcome="UNKNOWN_RESULT_QUERY_ORIGINAL_KEY")]
        if recovered.status_code == 200 and verify_run(response_data(recovered), value):
            return [check("workflow_start", "PENDING", outcome="ORIGINAL_FOUND_REPLAY_CHECK_REQUIRED")]
        return [check("workflow_start", "PENDING", outcome="UNKNOWN_RESULT_QUERY_ORIGINAL_KEY")]
    if response.status_code not in {200, 202}:
        return [check("workflow_start", "BLOCKED", http_status=response.status_code)]
    data = response_data(response)
    if not verify_run(data, value):
        return [check("workflow_start", "FAIL", outcome="RUN_IDENTITY_OR_VERSION_MISMATCH")]
    session_id = data["session_id"]
    results.append(
        check("workflow_start_or_recover", "PASS", session_id=session_id, operation_key=value["operation_key"])
    )
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            found = await client.get(lookup, headers=headers)
        except httpx.HTTPError:
            results.append(check("workflow_original_lookup", "PENDING", outcome="HTTP_UNAVAILABLE"))
            return results
        data = response_data(found)
        if found.status_code != 200 or not verify_run(data, value, session_id):
            results.append(check("workflow_original_lookup", "FAIL", http_status=found.status_code))
            return results
        state = data.get("status")
        if state == "succeeded":
            results.append(check("workflow_execution", "PASS", session_id=session_id, outcome="SUCCEEDED"))
            return results
        if state in {"failed", "cancelled"}:
            results.append(check("workflow_execution", "FAIL", session_id=session_id, outcome=state.upper()))
            return results
        if state == "waiting_input" or time.monotonic() >= deadline:
            results.append(check("workflow_execution", "PENDING", session_id=session_id, outcome="WAITING_OR_RUNNING"))
            return results
        if state not in {"queued", "running", "resume_queued", "resuming", "cancel_requested"}:
            results.append(check("workflow_execution", "FAIL", outcome="UNKNOWN_RUN_STATE"))
            return results
        await asyncio.sleep(min(1, max(0, deadline - time.monotonic())))


def save_evidence(path: Path, results: list[dict]) -> int:
    report = {"checked_at": datetime.now(UTC).isoformat(), "application": APPLICATION, "checks": results}
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w") as output:
        os.fchmod(output.fileno(), 0o600)
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")
    for result in results:
        print(json.dumps(result, ensure_ascii=False))
    if any(r["status"] == "FAIL" for r in results):
        return 1
    return 2 if any(r["status"] in {"BLOCKED", "PENDING"} for r in results) else 0


async def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    sub = parser.add_subparsers(dest="mode", required=True)
    probe = sub.add_parser("preflight", help="Read-only HTTP and Redis readiness checks")
    probe.add_argument("--redis-credentials-file", required=True, type=Path)
    probe.add_argument("--idp-origin", required=True)
    probe.add_argument("--gateway-origin", required=True)
    probe.add_argument("--workflow-origin", required=True)
    run = sub.add_parser("run", help="Execute the explicit test workflow using its stable operation key")
    run.add_argument("--manifest", required=True, type=Path)
    run.add_argument("--wait-seconds", type=float, default=30)
    args = parser.parse_args(argv)
    if args.mode == "run" and not 0 <= args.wait_seconds <= 60:
        parser.error("--wait-seconds must be between 0 and 60")
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            if args.mode == "preflight":
                credentials = private_json(args.redis_credentials_file)
                http_results, redis_results = await asyncio.gather(
                    http_preflight(
                        client,
                        idp_origin=args.idp_origin,
                        gateway_origin=args.gateway_origin,
                        workflow_origin=args.workflow_origin,
                    ),
                    asyncio.to_thread(redis_preflight, credentials),
                )
                results = http_results + redis_results
            else:
                manifest = workflow_manifest(private_json(args.manifest))
                token = private_bytes(manifest["token_file"]).decode("utf-8").strip()
                if not token or any(c.isspace() for c in token):
                    raise IntegrationInputError("INVALID_TOKEN_FILE")
                results = await run_workflow(client, manifest, token, wait_seconds=args.wait_seconds)
    except (OSError, IntegrationInputError, UnicodeError):
        # Do not print exceptions: their strings can include private file contents.
        results = [check("integration_input", "BLOCKED", outcome="INVALID_OR_UNREADABLE_PRIVATE_INPUT")]
    return save_evidence(args.output, results)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
