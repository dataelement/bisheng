"""Strict wire types from the 2026-12-03 Redis v1 contract (no credentials)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Literal, Union
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, model_validator

MAX_BYTES = 64 * 1024
MAX_REVISION = 2**63 - 1
ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/@~-]*$"
Id = Annotated[str, Field(min_length=1, max_length=128, pattern=ID_PATTERN)]
ResourceId = Annotated[str, Field(min_length=1, max_length=255, pattern=ID_PATTERN)]
Code = Annotated[str, Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")]
EventId = Annotated[str, Field(pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")]
Revision = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]
Baseline = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,18})$")]
DisplayName = Annotated[str, Field(min_length=1, max_length=200)]
Action = Literal["VIEW", "EDIT", "EXECUTE", "DISTRIBUTE"]
Mode = Literal["USER", "AGENT"]
Status = Literal["ACTIVE", "DISABLED", "DELETED"]
Domain = Literal["IDENTITY", "CATALOG"]
ResultCode = Literal[
    "OK",
    "DEPENDENCY_UNAVAILABLE",
    "TENANT_MAPPING_REQUIRED",
    "USER_MAPPING_REQUIRED",
    "ROLE_MAPPING_REQUIRED",
    "RESOURCE_MAPPING_REQUIRED",
    "PERMISSION_DENIED",
    "TENANT_NOT_ALLOWED",
    "RESOURCE_UNAVAILABLE",
    "UNSUPPORTED_PERMISSION",
    "INVALID_DATA_SCOPE",
    "EXECUTION_MODE_UNSUPPORTED",
    "INVALID_EVENT",
    "UNSUPPORTED_SCHEMA_VERSION",
    "EVENT_CONFLICT",
    "REVISION_CONFLICT",
    "SEQUENCE_GAP",
    "SNAPSHOT_INVALID",
    "STALE_REVISION",
    "INTERNAL_ERROR",
]


class ProtocolError(ValueError):
    """Only a stable code may cross the worker/API boundary."""


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    @model_validator(mode="after")
    def revision_bounds(self):
        for key in (
            "revision",
            "sequence",
            "effective_revision",
            "result_revision",
            "grant_revision",
            "baseline_sequence",
            "received_through",
        ):
            value = getattr(self, key, None)
            if isinstance(value, str) and int(value) > MAX_REVISION:
                raise ValueError("Revision exceeds signed int64")
        return self


def unique(values):
    keys = [
        json.dumps(v.model_dump() if isinstance(v, BaseModel) else v, sort_keys=True, ensure_ascii=False)
        for v in values
    ]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate array element")
    return values


class User(Wire):
    iss: str = Field(min_length=1, max_length=2048, pattern=r"^https?://")
    sub: str = Field(min_length=1, max_length=255)

    @field_validator("iss")
    @classmethod
    def issuer_uri(cls, value):
        parsed = urlsplit(value)
        if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Invalid issuer")
        return value


class UserGrantee(Wire):
    kind: Literal["USER"]
    user: User


class AgentGrantee(Wire):
    kind: Literal["AGENT"]
    agent_id: Id
    agent_version_id: Id
    audience_policy_id: Id


Grantee = Annotated[Union[UserGrantee, AgentGrantee], Field(discriminator="kind")]


class NoData(Wire):
    kind: Literal["NONE"]


class ProfileData(Wire):
    kind: Literal["PROFILE"]
    scope_id: Id


DataScope = Annotated[Union[NoData, ProfileData], Field(discriminator="kind")]


class Permission(Wire):
    actions: list[Action] = Field(min_length=1, max_length=4)
    data_scope: DataScope
    execution_operation_ids: list[Id] = Field(max_length=100)
    _unique = field_validator("actions", "execution_operation_ids")(unique)

    @model_validator(mode="after")
    def execution_operations(self):
        if ("EXECUTE" in self.actions) != bool(self.execution_operation_ids):
            raise ValueError("EXECUTE must have registered operations")
        return self


class ResourceRef(Wire):
    resource_type: Literal["ONTOLOGY", "WORKFLOW", "MODELITH"]
    resource_id: ResourceId
    version_id: Id


class TenantChanged(Wire):
    revision: Revision
    code: Code
    display_name: DisplayName
    status: Status


class UserChanged(Wire):
    user: User
    revision: Revision
    display_name: DisplayName | None
    status: Status


class RoleChanged(TenantChanged):
    role_id: Id
    permission_codes: list[Code] = Field(max_length=512)
    _unique = field_validator("permission_codes")(unique)


class MemberChanged(Wire):
    user: User
    revision: Revision
    status: Status
    role_ids: list[Id] = Field(max_length=128)
    _unique = field_validator("role_ids")(unique)

    @model_validator(mode="after")
    def disabled_roles(self):
        if self.status != "ACTIVE" and self.role_ids:
            raise ValueError("Inactive member must have no roles")
        return self


class IdentityMapping(Wire):
    mapping_type: Literal["TENANT", "USER"]
    revision: Revision
    external_tenant_id: Id
    user: User | None
    external_user_id: Id | None
    status: Literal["ACTIVE", "REMOVED"]

    @model_validator(mode="after")
    def mapping_fields(self):
        if self.mapping_type == "TENANT":
            if self.user is not None or self.external_user_id is not None:
                raise ValueError("Tenant mapping cannot have a user")
        elif self.user is None or self.external_user_id is None:
            raise ValueError("User mapping requires both user fields")
        return self


class ResourceOperation(Wire):
    operation_id: Id
    effect: Literal["READ_ONLY", "WRITE"]
    execution_modes: list[Mode] = Field(min_length=1, max_length=2)
    _unique = field_validator("execution_modes")(unique)

    @model_validator(mode="after")
    def write_mode(self):
        if self.effect == "WRITE" and self.execution_modes != ["USER"]:
            raise ValueError("WRITE only supports USER")
        return self


class DataScopeProfile(Wire):
    scope_id: Id
    display_name: DisplayName


class ResourceChanged(Wire):
    resource_type: Literal["ONTOLOGY", "WORKFLOW", "MODELITH"]
    resource_id: ResourceId
    revision: Revision
    display_name: DisplayName
    status: Literal["DRAFT", "PUBLISHED", "OFFLINE", "DELETED"]
    version_id: Id | None
    supported_actions: list[Action] = Field(max_length=4)
    operations: list[ResourceOperation] = Field(max_length=100)
    data_mode: Literal["NONE", "SCOPED"]
    data_scopes: list[DataScopeProfile] = Field(max_length=100)
    _unique = field_validator("supported_actions", "operations", "data_scopes")(unique)

    @model_validator(mode="after")
    def capabilities(self):
        if self.status == "PUBLISHED" and "EXECUTE" in self.supported_actions:
            if self.version_id is None or not self.operations:
                raise ValueError("Published execution requires a fixed version and operations")
        elif self.operations:
            raise ValueError("Unavailable resource cannot advertise operations")
        if (self.data_mode == "NONE" and self.data_scopes) or (self.data_mode == "SCOPED" and not self.data_scopes):
            raise ValueError("Invalid data mode scopes")
        if len({o.operation_id for o in self.operations}) != len(self.operations):
            raise ValueError("Duplicate operation ID")
        if len({s.scope_id for s in self.data_scopes}) != len(self.data_scopes):
            raise ValueError("Duplicate scope ID")
        return self


class GrantChanged(Wire):
    grant_id: Id
    revision: Revision
    operation: Literal["SET", "REVOKE"]
    actor: User
    grantee: Grantee
    resource: ResourceRef
    permission: Permission | None
    decision_id: EventId

    @model_validator(mode="after")
    def grant_permission(self):
        if (self.operation == "SET") != (self.permission is not None):
            raise ValueError("Only SET carries permission")
        if self.grantee.kind == "AGENT" and self.permission and self.permission.actions != ["EXECUTE"]:
            raise ValueError("Agent grant only supports EXECUTE")
        return self


class GrantEffective(Wire):
    grant_id: Id
    revision: Revision
    effective_revision: Revision
    status: Literal["APPLIED", "REVOKED", "SUSPENDED"]
    reason_code: ResultCode


class ResultReferences(Wire):
    external_tenant_id: Id | None = None
    external_user_id: Id | None = None
    grant_id: Id | None = None
    grant_revision: Revision | None = None

    @model_validator(mode="before")
    @classmethod
    def no_explicit_null(cls, value):
        if isinstance(value, dict) and any(v is None for v in value.values()):
            raise ValueError("Optional references must be omitted, not null")
        return value


class ProcessingResult(Wire):
    request_event_id: EventId
    result_revision: Revision
    status: Literal["RECEIVED", "WAITING_MAPPING", "APPLIED", "REJECTED", "SUPERSEDED"]
    code: ResultCode
    references: ResultReferences


class SnapshotRequested(Wire):
    snapshot_id: EventId
    domain: Domain


class SnapshotStarted(SnapshotRequested):
    baseline_sequence: Baseline


OBJECT_PAYLOADS = {
    "identity.tenant.changed": TenantChanged,
    "identity.user.changed": UserChanged,
    "identity.role.changed": RoleChanged,
    "identity.member.changed": MemberChanged,
    "catalog.resource.changed": ResourceChanged,
}


class SnapshotRecord(Wire):
    event_type: Literal[
        "identity.tenant.changed",
        "identity.user.changed",
        "identity.role.changed",
        "identity.member.changed",
        "catalog.resource.changed",
    ]
    payload: dict

    @model_validator(mode="after")
    def record_payload(self):
        OBJECT_PAYLOADS[self.event_type].model_validate(self.payload)
        return self


class SnapshotPage(SnapshotRequested):
    page_number: int = Field(ge=1, le=2**31 - 1)
    records: list[SnapshotRecord] = Field(min_length=1, max_length=100)
    _unique = field_validator("records")(unique)

    @model_validator(mode="after")
    def record_domain(self):
        if any((r.event_type.startswith("identity.")) != (self.domain == "IDENTITY") for r in self.records):
            raise ValueError("Snapshot domain mismatch")
        return self


class SnapshotCompleted(SnapshotRequested):
    page_count: int = Field(ge=0, le=2**31 - 1)
    record_count: int = Field(ge=0, le=2**31 - 1)


class Checkpoint(Wire):
    received_through: Baseline


PAYLOADS = {
    **OBJECT_PAYLOADS,
    "identity.mapping.changed": IdentityMapping,
    "access.grant.changed": GrantChanged,
    "access.grant.effective.changed": GrantEffective,
    "processing.result": ProcessingResult,
    "sync.snapshot.requested": SnapshotRequested,
    "sync.snapshot.started": SnapshotStarted,
    "sync.snapshot.page": SnapshotPage,
    "sync.snapshot.completed": SnapshotCompleted,
    "sync.checkpoint": Checkpoint,
}
RECEIPT_TYPES = frozenset(
    {*OBJECT_PAYLOADS, "access.grant.changed", "sync.snapshot.requested", "sync.snapshot.completed"}
)


class Event(Wire):
    schema_version: Literal["1.0"]
    event_id: EventId
    event_type: str
    integration_id: Literal["zhongshu-ontology", "bisheng-workflow", "bisheng-modelith"]
    producer: Literal["kunlian", "zhongshu-ontology", "bisheng-workflow", "bisheng-modelith"]
    recipient: Literal["kunlian", "zhongshu-ontology", "bisheng-workflow", "bisheng-modelith"]
    tenant_id: Id
    sequence: Revision
    occurred_at: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$")
    correlation_id: EventId
    causation_id: EventId | None
    payload: dict

    @model_validator(mode="after")
    def content(self):
        datetime.strptime(self.occurred_at, "%Y-%m-%dT%H:%M:%S.%fZ")
        if self.event_type not in PAYLOADS:
            raise ValueError("Unknown event type")
        PAYLOADS[self.event_type].model_validate(self.payload)
        inbound = self.producer == "kunlian" and self.recipient == self.integration_id
        outbound = self.producer == self.integration_id and self.recipient == "kunlian"
        if not inbound and not outbound:
            raise ValueError("Invalid producer or recipient")
        if self.event_type.startswith("identity.") and (self.event_type == "identity.mapping.changed") == inbound:
            raise ValueError("Invalid identity direction")
        if self.event_type == "catalog.resource.changed" and inbound:
            raise ValueError("Invalid catalog direction")
        if self.event_type == "access.grant.changed" and not inbound:
            raise ValueError("Invalid grant direction")
        if self.event_type == "access.grant.effective.changed" and inbound:
            raise ValueError("Invalid effective direction")
        if self.event_type in {"sync.snapshot.started", "sync.snapshot.page", "sync.snapshot.completed"}:
            if (self.payload["domain"] == "IDENTITY") != inbound:
                raise ValueError("Snapshot authority mismatch")
        if "resource_type" in self.payload:
            expected = {"bisheng-workflow": "WORKFLOW", "zhongshu-ontology": "ONTOLOGY", "bisheng-modelith": "MODELITH"}
            if self.payload["resource_type"] != expected[self.integration_id]:
                raise ValueError("Resource integration mismatch")
        if self.event_type == "access.grant.changed":
            expected = {"bisheng-workflow": "WORKFLOW", "zhongshu-ontology": "ONTOLOGY", "bisheng-modelith": "MODELITH"}
            if self.payload["resource"]["resource_type"] != expected[self.integration_id]:
                raise ValueError("Grant resource integration mismatch")
        return self


def _pairs(values):
    result = {}
    for key, value in values:
        if key in result:
            raise ProtocolError("INVALID_EVENT")
        result[key] = value
    return result


def parse_json(raw: bytes, *, limit=MAX_BYTES):
    if not isinstance(raw, bytes) or len(raw) > limit:
        raise ProtocolError("INVALID_EVENT")
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError())
        )
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                item.encode("utf-8")
            elif isinstance(item, dict):
                stack.extend(item)
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError("INVALID_EVENT") from None


def parse_event(raw: bytes, *, inbound: bool, tenants: set[str]) -> Event:
    value = parse_json(raw)
    if isinstance(value, dict) and value.get("schema_version") != "1.0":
        raise ProtocolError("UNSUPPORTED_SCHEMA_VERSION")
    try:
        event = Event.model_validate(value)
    except (ValueError, ValidationError):
        raise ProtocolError("INVALID_EVENT") from None
    if event.integration_id != "bisheng-workflow" or (event.producer == "kunlian") != inbound:
        raise ProtocolError("INVALID_EVENT")
    if event.tenant_id not in tenants:
        raise ProtocolError("TENANT_NOT_ALLOWED")
    return event


def encode_event(event: Event) -> bytes:
    raw = json.dumps(event.model_dump(), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ProtocolError("INVALID_EVENT")
    return raw


def object_key(event_type: str, payload: dict) -> str:
    if event_type == "identity.tenant.changed":
        return "tenant"
    if event_type in {"identity.user.changed", "identity.member.changed"}:
        return event_type + ":" + json.dumps(payload["user"], sort_keys=True, separators=(",", ":"))
    if event_type == "identity.role.changed":
        return "role:" + payload["role_id"]
    if event_type == "catalog.resource.changed":
        return "resource:" + payload["resource_id"]
    if event_type == "access.grant.changed":
        return "grant:" + payload["grant_id"]
    raise ProtocolError("INVALID_EVENT")


class ExecutionActive(Wire):
    active: Literal[True]
    token_kind: Literal["integration_execution"]
    purpose: Literal["INVOKE"]
    iss: str = Field(min_length=1, max_length=2048, pattern=r"^https?://")
    aud: Id
    iat: int = Field(ge=0, le=2**53 - 1)
    exp: int = Field(ge=0, le=2**53 - 1)
    integration_id: Literal["bisheng-workflow"]
    tenant_id: Id
    sender_client_id: Id
    cnf: dict[Literal["x5t#S256"], Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]]
    actor: User
    principal: Grantee
    mode: Mode
    agent_id: Id
    agent_version_id: Id
    run_id: Id
    call_id: Id
    resource_type: Literal["WORKFLOW"]
    resource_id: ResourceId
    version_id: Id
    operation_id: Id
    action: Literal["EXECUTE"]
    grant_id: Id
    grant_revision: Revision
    data_scope: DataScope
    approval_id: Id | None
    request_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def principal_binding(self):
        if set(self.cnf) != {"x5t#S256"} or not 0 < self.exp - self.iat <= 120:
            raise ValueError("Invalid execution lifetime or certificate")
        if self.mode == "USER" and (self.principal.kind != "USER" or self.principal.user != self.actor):
            raise ValueError("USER principal must match actor")
        if self.mode == "AGENT" and (
            self.principal.kind != "AGENT"
            or self.principal.agent_id != self.agent_id
            or self.principal.agent_version_id != self.agent_version_id
        ):
            raise ValueError("AGENT principal mismatch")
        return self


EXECUTION_ADAPTER = TypeAdapter(ExecutionActive)
