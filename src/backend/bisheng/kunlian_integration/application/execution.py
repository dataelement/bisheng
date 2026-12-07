"""Certificate/intent-bound admission into the existing durable run engine."""

import hashlib
import hmac
import json
import re
import time
from dataclasses import replace
from ipaddress import ip_address, ip_network

from bisheng.kunlian_integration.application.business import ManagedWorkflowPolicy, connection_key
from bisheng.kunlian_integration.domain.clients.execution import introspect_execution
from bisheng.kunlian_integration.domain.clients.redis_v1 import environment_secret
from bisheng.kunlian_integration.domain.repositories.redis_v1 import RedisIntegrationRepository
from bisheng.kunlian_integration.domain.schemas.protocol import ExecutionActive, ProtocolError


def canonical_strings(value) -> bytes:
    """RFC8785 for the supported string-only Workflow argument subset.

    No float/int conversion occurs. Property ordering uses UTF-16 code units,
    including supplementary Unicode keys; lone surrogates are rejected.
    """
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        keys = sorted(value, key=lambda s: s.encode("utf-16be"))
        return b"{" + b",".join(canonical_strings(k) + b":" + canonical_strings(value[k]) for k in keys) + b"}"
    raise ProtocolError("INVALID_EVENT")


def request_digest(resource_id, version_id, operation_id, arguments):
    if not isinstance(arguments, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in arguments.items()
    ):
        raise ProtocolError("INVALID_EVENT")
    try:
        raw = canonical_strings(
            {
                "resource_type": "WORKFLOW",
                "resource_id": resource_id,
                "version_id": version_id,
                "operation_id": operation_id,
                "arguments": arguments,
            }
        )
    except UnicodeError:
        raise ProtocolError("INVALID_EVENT") from None
    return hashlib.sha256(raw).hexdigest()


def verify_gateway_peer(request, token, config, *, now, secret_reader=environment_secret):
    """Gateway attestation of VERIFIED mTLS, never an untrusted forwarded header.

    A separately provisioned HMAC secret authenticates the internal assertion.
    Sender certificate fingerprints are compared with OAuth cnf after introspection.
    """
    try:
        peer = ip_address(request.scope["client"][0])
        if not any(peer in ip_network(n) for n in config.gateway_networks):
            raise ValueError()
        names = ("X-Kunlian-Peer-Timestamp", "X-Kunlian-Peer-Thumbprint", "X-Kunlian-Peer-Signature")
        if any(len(request.headers.getlist(name)) != 1 for name in (*names, "X-Kunlian-Execution-Token")):
            raise ValueError()
        ts, thumbprint, signature = [request.headers[name] for name in names]
        if not re.fullmatch(r"[0-9]{10}", ts) or abs(now - int(ts)) > 30:
            raise ValueError()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", thumbprint) or not re.fullmatch(r"[a-f0-9]{64}", signature):
            raise ValueError()
        path = request.scope.get("raw_path", request.url.path.encode()).decode("ascii")
        if request.scope.get("query_string"):
            path += "?" + request.scope["query_string"].decode("ascii")
        message = "\n".join((ts, request.method.upper(), path, hashlib.sha256(token.encode()).hexdigest(), thumbprint))
        secret = secret_reader(config.gateway_proof_secret_reference).encode()
        if len(secret) < 32 or not hmac.compare_digest(
            signature, hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()
        ):
            raise ValueError()
        return thumbprint
    except (KeyError, ValueError, TypeError, UnicodeError):
        raise ProtocolError("PERMISSION_DENIED") from None


class ExecutionAdmission:
    def __init__(
        self,
        sso_config,
        repository,
        *,
        introspector=introspect_execution,
        peer_verifier=verify_gateway_peer,
        clock=time.time,
    ):
        self.sso_config, self.config, self.repository = sso_config, sso_config.redis_v1, repository
        self.policy = ManagedWorkflowPolicy(self.config, repository)
        self.introspector, self.peer_verifier, self.clock = introspector, peer_verifier, clock

    async def admit(self, request, native_subject, body, operation_key, credentials):
        conf = self.config
        if not conf.enabled or conf.mode != "managed" or not conf.execution_enabled:
            raise ProtocolError("PERMISSION_DENIED")
        token = request.headers.get("X-Kunlian-Execution-Token", "")
        thumbprint = self.peer_verifier(request, token, conf, now=int(self.clock()))
        claims = await self.introspector(token, credentials, timeout=self.sso_config.introspection_timeout_seconds)
        now = int(self.clock())
        if (
            claims.iss != self.sso_config.issuer
            or claims.aud != conf.execution_audience
            or claims.exp <= now
            or claims.iat > now + 5
        ):
            raise ProtocolError("PERMISSION_DENIED")
        if thumbprint != claims.cnf["x5t#S256"] or thumbprint not in conf.execution_sender_thumbprints.get(
            claims.sender_client_id, []
        ):
            raise ProtocolError("PERMISSION_DENIED")
        if claims.mode != "USER":
            raise ProtocolError("EXECUTION_MODE_UNSUPPORTED")
        if claims.data_scope.kind != "NONE":
            raise ProtocolError("INVALID_DATA_SCOPE")
        if not isinstance(body, dict) or set(body) != {"workflow_id", "workflow_version_id", "input"}:
            raise ProtocolError("INVALID_EVENT")
        binding = self.policy.workflow(claims.tenant_id, body["workflow_id"])
        if binding is None or (claims.resource_id, claims.version_id, claims.operation_id) != (
            body["workflow_id"],
            str(body["workflow_version_id"]),
            binding.operation_id,
        ):
            raise ProtocolError("PERMISSION_DENIED")
        if claims.request_sha256 != request_digest(
            claims.resource_id, claims.version_id, claims.operation_id, body["input"]
        ):
            raise ProtocolError("EVENT_CONFLICT")
        if operation_key and operation_key != claims.call_id:
            raise ProtocolError("EVENT_CONFLICT")
        user = claims.actor.model_dump()
        uid = await self.policy.identity(claims.tenant_id, user)
        if (native_subject.user_id, native_subject.tenant_id) != (uid, conf.tenant_bindings[claims.tenant_id]):
            raise ProtocolError("PERMISSION_DENIED")
        await self.policy.require_grant(
            claims.tenant_id,
            user,
            claims.resource_id,
            "EXECUTE",
            grant_id=claims.grant_id,
            revision=claims.grant_revision,
            version=claims.version_id,
            operation=claims.operation_id,
        )
        # Rotating the short-lived transport token does not change the original
        # call; changing actor, approval, grant, target or data scope DOES.
        intent = claims.model_dump(exclude={"active", "iat", "exp", "cnf"})
        intent.update({"local_user_id": uid, "local_tenant_id": native_subject.tenant_id})
        cid, session_id, result = await self.repository.reserve_call(claims.tenant_id, claims.call_id, intent)
        return claims, cid, session_id, result


def execution_admission(sso_config=None):
    if sso_config is None:
        from bisheng.common.services.config_service import settings

        sso_config = settings.sso_sync.kunlian
    repo = RedisIntegrationRepository(connection_key(sso_config))
    return ExecutionAdmission(sso_config, repo)


def v1_run_subject(subject):
    admission = execution_admission()
    return replace(subject, connection_id="kunlian-v1-" + admission.repository.connection_key[:48])


async def candidate_lookup_subject(subject, operation_key):
    """A v1 tombstone owns its call namespace even after runtime data expires."""
    admission = execution_admission()
    if not admission.config.enabled or admission.config.mode != "managed":
        return subject
    tenant = next((k for k, value in admission.config.tenant_bindings.items() if value == subject.tenant_id), None)
    if tenant is None:
        return subject
    call = await admission.repository.get_call(tenant, operation_key)
    if call is None:
        return subject
    if call.intent.get("local_user_id") != subject.user_id or call.intent.get("local_tenant_id") != subject.tenant_id:
        from bisheng.workflow.domain.schemas.kunlian_workflow_invocation import RunError

        raise RunError("SESSION_NOT_FOUND")
    return v1_run_subject(subject)


async def revalidate_execution_material(material, *, require_unexpired=False):
    payload = material.get("kunlian_execution_v1") if isinstance(material, dict) else None
    if payload is None:
        return
    from bisheng.common.services.config_service import settings

    sso_config = settings.sso_sync.kunlian
    conf = sso_config.redis_v1
    claims = ExecutionActive.model_validate(payload)
    if (
        not conf.enabled
        or conf.mode != "managed"
        or not conf.execution_enabled
        or claims.aud != conf.execution_audience
        or claims.iss != sso_config.issuer
        or claims.mode != "USER"
        or claims.data_scope.kind != "NONE"
        or claims.cnf["x5t#S256"] not in conf.execution_sender_thumbprints.get(claims.sender_client_id, [])
    ):
        raise ProtocolError("PERMISSION_DENIED")
    if require_unexpired and claims.exp <= int(time.time()):
        raise ProtocolError("PERMISSION_DENIED")
    admission = execution_admission()
    await admission.policy.require_grant(
        claims.tenant_id,
        claims.actor.model_dump(),
        claims.resource_id,
        "EXECUTE",
        grant_id=claims.grant_id,
        revision=claims.grant_revision,
        version=claims.version_id,
        operation=claims.operation_id,
    )
