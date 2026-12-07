"""Opt-in registration for the dedicated Kunlian integration Redis, never the broker."""

from ipaddress import ip_network
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RedisUserBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tenant_id: str
    issuer: str
    subject: str
    local_user_id: int = Field(gt=0)


class RedisWorkflowBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tenant_id: str
    workflow_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    # No implicit capability declaration for graphs containing tools/code/data.
    operation_id: str = Field(
        default="invoke", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@~-]*$"
    )
    grant_models: dict[str, str] = Field(default_factory=dict)
    # Dedicated local executor for trusted Kunlian decisions, never the run user.
    projection_user_id: int | None = Field(default=None, gt=0)


class KunlianRedisConf(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    enabled: bool = False
    mode: Literal["shadow", "managed"] = "shadow"
    host: str = ""
    port: int = Field(default=30000, ge=1, le=65535)
    username: str = ""
    password_reference: str = Field(default="", repr=False)
    ca_file: str = ""
    cert_file: str = ""
    key_file: str = Field(default="", repr=False)
    stream_prefix: str = "kl:integration:v1:test:"
    control_tenant_id: str = ""
    tenant_bindings: dict[str, int] = Field(default_factory=dict)
    user_bindings: list[RedisUserBinding] = Field(default_factory=list)
    # Registration is explicit; an unmapped role cannot convey admission.
    role_bindings: dict[str, list[str]] = Field(default_factory=dict)
    workflows: list[RedisWorkflowBinding] = Field(default_factory=list)
    # Activation is an operator cutover, never inferred from message arrival.
    legacy_identity_writes_frozen: bool = False
    execution_enabled: bool = False
    native_audience: str = ""
    execution_audience: str = ""
    execution_sender_thumbprints: dict[str, list[str]] = Field(default_factory=dict)
    gateway_networks: list[str] = Field(default_factory=list)
    gateway_proof_secret_reference: str = Field(default="", repr=False)

    @model_validator(mode="after")
    def registered(self):
        if not self.enabled:
            return self
        if any(
            not getattr(self, k)
            for k in ("host", "username", "password_reference", "ca_file", "cert_file", "key_file", "control_tenant_id")
        ):
            raise ValueError("Redis v1 registration incomplete")
        if ":" in self.host or "/" in self.host or "@" in self.host:
            raise ValueError("Redis host must be a DNS hostname")
        if not self.password_reference.startswith("env:"):
            raise ValueError("Redis password must use an env reference")
        if not self.stream_prefix.endswith(":") or not self.stream_prefix.startswith("kl:integration:v1:"):
            raise ValueError("Redis v1 stream prefix invalid")
        if self.control_tenant_id not in self.tenant_bindings or any(v <= 0 for v in self.tenant_bindings.values()):
            raise ValueError("Redis v1 control tenant not registered")
        if len(set(self.tenant_bindings.values())) != len(self.tenant_bindings):
            raise ValueError("Redis tenant mapping must be unambiguous")
        keys = [(b.tenant_id, b.issuer, b.subject) for b in self.user_bindings]
        if len(keys) != len(set(keys)) or any(b.tenant_id not in self.tenant_bindings for b in self.user_bindings):
            raise ValueError("Redis user mapping invalid")
        resources = [(b.tenant_id, b.workflow_id) for b in self.workflows]
        if len({b.workflow_id for b in self.workflows}) != len(self.workflows):
            raise ValueError("Workflow IDs must have one unambiguous tenant binding")
        if len(resources) != len(set(resources)) or any(
            b.tenant_id not in self.tenant_bindings for b in self.workflows
        ):
            raise ValueError("Redis workflow registration invalid")
        if self.mode == "managed" and not self.legacy_identity_writes_frozen:
            raise ValueError("Managed Redis requires explicit legacy identity write cutover")
        if self.mode == "managed" and any(t <= 1 for t in self.tenant_bindings.values()):
            raise ValueError("Managed external tenants cannot map into the control/root tenant")
        if self.mode == "managed" and any(w.projection_user_id is None for w in self.workflows):
            raise ValueError("Managed workflow requires a registered local permission executor")
        for network in self.gateway_networks:
            ip_network(network, strict=True)
        if self.execution_enabled and (
            self.mode != "managed"
            or not self.execution_audience
            or not self.execution_sender_thumbprints
            or not self.gateway_networks
            or not self.gateway_proof_secret_reference.startswith("env:")
        ):
            raise ValueError("Execution credential registration incomplete")
        return self

    @property
    def inbound_stream(self) -> str:
        return self.stream_prefix + "bisheng-workflow:to-partner"

    @property
    def outbound_stream(self) -> str:
        return self.stream_prefix + "bisheng-workflow:to-kunlian"
