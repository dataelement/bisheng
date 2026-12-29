"""Verify the managed MCP transport against a real loopback TLS peer, without enterprise credentials."""

import ipaddress
import json
import secrets
import ssl
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from bisheng.open_api.domain.services.qwenwork_exchange_service import QwenworkExchangeService
from test.open_api import test_managed_mcp as mcp

employees = mcp.employees
sso = mcp.sso
managed = mcp.managed
_real_client = QwenworkExchangeService._http_client


def _tls_context(directory):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test-iam")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .issuer_name(subject)
        .subject_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    trust = directory / "iam-test.pem"
    trust.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    password = secrets.token_hex(16).encode()
    encrypted = directory / "iam-encrypted.pem"
    encrypted.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password),
        )
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(trust, encrypted, password)
    return ctx, trust


@pytest.fixture
def tls_iam(tmp_path, monkeypatch):
    calls = []

    class UserInfo(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            calls.append(self.path)
            accepted = self.path == "/userinfo" and self.headers.get_all("Authorization") == ["Bearer synthetic-ticket"]
            self.send_response(200 if accepted else 401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"userid": "E2002"} if accepted else {}).encode())

    ctx, trust = _tls_context(tmp_path)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    with HTTPServer(("127.0.0.1", 0), UserInfo) as peer:
        peer.socket = ctx.wrap_socket(peer.socket, server_side=True)
        thread = Thread(target=peer.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"https://127.0.0.1:{peer.server_port}/userinfo", trust, calls
        finally:
            peer.shutdown()
            thread.join(timeout=3)


async def test_managed_mcp_tls(managed, employees, tls_iam, monkeypatch):
    url, trust, calls = tls_iam
    monkeypatch.setattr(QwenworkExchangeService, "_http_client", staticmethod(_real_client))
    headers = {mcp.HEADER: "synthetic-ticket", "X-Bisheng-Scope-Limit": "knowledge:read"}
    async with managed() as (client, conf, audits):
        monkeypatch.setattr(conf, "user_id_field", "userid")
        monkeypatch.setattr(conf, "user_source", "wecom")
        monkeypatch.setattr(conf, "userinfo_url", url.replace("https:", "http:"))
        assert (await client.post(mcp.MCP_PATH, headers=headers, json=mcp.LIST)).status_code == 403
        monkeypatch.setattr(conf, "userinfo_url", url)
        assert (await client.post(mcp.MCP_PATH, headers=headers, json=mcp.LIST)).status_code == 503
        assert calls == []
        monkeypatch.setenv("SSL_CERT_FILE", str(trust))
        listed = await client.post(mcp.MCP_PATH, headers=headers, json=mcp.LIST)
        assert listed.status_code == 200
        names = {tool["name"] for tool in listed.json()["result"]["tools"]}
        assert "bisheng_knowledge_list" in names and "bisheng_knowledge_create" not in names
        write = {**mcp.LIST, "method": "tools/call", "params": {"name": "bisheng_knowledge_create"}}
        denied = await client.post(mcp.MCP_PATH, headers=headers, json=write)
        assert "PERMISSION_DENIED" in denied.text
        assert audits[-1].operator_id == employees["ids"]["bob"]
        assert (
            await client.post(
                mcp.MCP_PATH, headers={mcp.HEADER: "invalid", "X-Bisheng-Scope-Limit": "knowledge:read"}, json=mcp.LIST
            )
        ).status_code == 401
        assert calls == ["/userinfo"] * 3
        assert "synthetic-ticket" not in repr(audits) + denied.text + listed.text
