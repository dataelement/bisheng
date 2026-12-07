"""External integration tooling must preserve operation identity and private data."""

import json

import httpx
import pytest
import redis

from scripts import kunlian_workflow_integration as tool

WORKFLOW = "f" * 32
SESSION = "a" * 32
TOKEN = "synthetic-private-token-do-not-print"


@pytest.fixture
def manifest():
    return {
        "workflow_origin": "http://workflow.test",
        "token_file": "/unused/private-token",
        "workflow_id": WORKFLOW,
        "workflow_version_id": 7,
        "input": {"question": "synthetic-private-input-do-not-print"},
        "operation_key": "e2e-kunlian-stable-call",
    }


def row(**changes):
    return {
        "workflow_id": WORKFLOW,
        "workflow_version_id": "7",
        "session_id": SESSION,
        "status": "succeeded",
        "output": {"result": "synthetic-private-output-do-not-print"},
        **changes,
    }


async def test_response_lost_after_commit_preserves_original_intent_on_resumption(manifest, tmp_path, capsys):
    committed, posts = False, []

    def handle(request):
        nonlocal committed
        assert request.headers["Authorization"] == "Bearer " + TOKEN
        if request.method == "POST":
            posts.append(request)
            assert request.headers["X-Idempotency-Key"] == manifest["operation_key"]
            if not committed:
                committed = True
                raise httpx.ReadTimeout("response was lost", request=request)
            return httpx.Response(200, json={"data": row()})
        assert request.url.path.endswith("/invocations/" + manifest["operation_key"])
        return httpx.Response(200, json={"data": row()}) if committed else httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        interrupted = await tool.run_workflow(client, manifest, TOKEN, wait_seconds=0)
        assert len(posts) == 1
        assert interrupted[0]["status"] == "PENDING"
        results = await tool.run_workflow(client, manifest, TOKEN, wait_seconds=0)
    assert len(posts) == 2 and posts[0].content == posts[1].content
    assert all(result["status"] == "PASS" for result in results)
    path = tmp_path / "evidence.json"
    assert tool.save_evidence(path, results) == 0
    evidence = path.read_text() + capsys.readouterr().out
    assert TOKEN not in evidence
    assert manifest["input"]["question"] not in evidence
    assert "synthetic-private-output" not in evidence
    assert path.stat().st_mode & 0o077 == 0


async def test_existing_operation_lookup_does_not_hide_changed_input_conflict(manifest):
    methods = []

    def handle(request):
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"data": row()})
        return httpx.Response(409, json={"error": "IDEMPOTENCY_CONFLICT"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        results = await tool.run_workflow(client, manifest, TOKEN, wait_seconds=0)
    assert methods == ["GET", "POST"]
    assert results[0]["status"] == "BLOCKED" and results[0]["http_status"] == 409


async def test_unknown_result_keeps_operation_pending_and_never_restarts(manifest):
    posts = []

    def handle(request):
        if request.method == "POST":
            posts.append(request)
            raise httpx.ReadTimeout("lost response", request=request)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        results = await tool.run_workflow(client, manifest, TOKEN, wait_seconds=0)
    assert len(posts) == 1
    assert results == [tool.check("workflow_start", "PENDING", outcome="UNKNOWN_RESULT_QUERY_ORIGINAL_KEY")]


@pytest.mark.parametrize("status", [401, 403, 503])
async def test_unavailable_original_lookup_never_attempts_execution(manifest, status):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(status, json={"message": TOKEN})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        results = await tool.run_workflow(client, manifest, TOKEN, wait_seconds=0)
    assert [request.method for request in requests] == ["GET"]
    assert results[0]["status"] == "BLOCKED"
    assert TOKEN not in json.dumps(results)


@pytest.mark.parametrize("changes", [{"workflow_id": "b" * 32}, {"workflow_version_id": "8"}])
async def test_reused_operation_cannot_attach_to_another_resource_or_version(manifest, changes):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": row(**changes)}))
    ) as client:
        results = await tool.run_workflow(client, manifest, TOKEN)
    assert results == [tool.check("workflow_start", "FAIL", outcome="RUN_IDENTITY_OR_VERSION_MISMATCH")]


def test_private_inputs_reject_shared_files_and_symlinks(tmp_path):
    source = tmp_path / "credentials.json"
    source.write_text('{"password":"synthetic"}')
    source.chmod(0o644)
    with pytest.raises(tool.IntegrationInputError, match="PRIVATE_FILE_REQUIRED"):
        tool.private_json(source)
    source.chmod(0o600)
    assert tool.private_json(source) == {"password": "synthetic"}
    link = tmp_path / "link.json"
    link.symlink_to(source)
    with pytest.raises(OSError):
        tool.private_json(link)


def test_redis_preflight_only_checks_pending_and_distinguishes_acl_from_network_failure(monkeypatch):
    calls = []

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["ssl_cert_reqs"] == "required" and kwargs["ssl_check_hostname"] is True

        def ping(self):
            return True

        def xpending(self, stream, group):
            calls.append((stream, group))
            if stream.endswith("bisheng-workflow:to-partner"):
                return {"pending": 2}
            if stream.endswith("bisheng-modelith:to-partner"):
                raise redis.exceptions.NoPermissionError("synthetic")
            raise redis.exceptions.ConnectionError(TOKEN)

        def close(self):
            pass

    monkeypatch.setattr(tool.redis, "Redis", Client)
    results = tool.redis_preflight(
        {
            "host": "redis.test",
            "port": 30000,
            "username": "kl-int-bisheng-workflow",
            "password": TOKEN,
            "ssl_ca_certs": "ca",
            "ssl_certfile": "crt",
            "ssl_keyfile": "key",
        }
    )
    assert len(calls) == 3
    assert results[1]["pending_count"] == 2
    assert results[2]["status"] == "PASS"
    assert results[3]["status"] == "FAIL"
    assert TOKEN not in json.dumps(results)


async def test_capability_claims_are_checked_and_future_routes_are_not_called_ready():
    def handle(request):
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"issuer": "http://identity.test"})
        if request.url.path.endswith("/oidc/jwks"):
            return httpx.Response(200, json={"keys": [{"kid": "test"}]})
        if request.url.path.endswith("/user-sync/users"):
            return httpx.Response(400)
        if request.url.path.endswith("/redis/platform"):
            return httpx.Response(404)
        return httpx.Response(200, json={"data": {"protocol_version": "other-protocol"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        results = await tool.http_preflight(
            client,
            idp_origin="http://identity.test",
            gateway_origin="http://gateway.test",
            workflow_origin="http://workflow.test",
        )
    indexed = {result["check"]: result for result in results}
    assert indexed["workflow_capabilities"]["status"] == "FAIL"
    assert indexed["redis_v1_identity_query"]["outcome"] == "NOT_DEPLOYED"


@pytest.mark.parametrize("url", ["http://user:private@identity.test", "https://identity.test/?secret=private"])
def test_credentials_cannot_be_embedded_in_origins(url):
    with pytest.raises(tool.IntegrationInputError, match="INVALID_ORIGIN"):
        tool.exact_origin(url)
