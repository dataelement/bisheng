"""Deployment settings for the Open API surfaces."""

from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr, field_validator

# How many id fields the exchange reads at most. Every candidate is looked up
# in one query, and a long list only widens the net of ids that may match.
MAX_USER_ID_FIELDS = 8


class OpenPlatformConf(BaseModel):
    enabled: bool = Field(default=False, description="Whether Open Platform extensions are deployed")


class QwenworkSsoConf(BaseModel):
    """Seamless sign-in from Qwen Office (千问办公) for enterprises sharing one SSO.

    Qwen Office keeps the access token its enterprise SSO issued at login and
    hands it to embedded pages (jsBridge ``auth.getToken``) and to the agent
    runtime (environment variable ``QWENWORK_SSO_TOKEN``). The exchange
    endpoint asks that same SSO who the token belongs to, finds the employee
    by the stable id the org sync already stored, and issues a credential of
    our own. Off by default: turning it on means trusting the SSO's userinfo
    answer as proof of identity.
    """

    enabled: bool = Field(default=False, description="Whether the exchange endpoint accepts requests")
    mcp_enabled: bool = Field(
        default=False, description="Accept employee SSO on MCP under the tenant personal access policy"
    )
    userinfo_url: str = Field(
        default="",
        description=(
            "The SSO userinfo endpoint, called with ``Authorization: Bearer <token>``. "
            "A 2xx JSON answer is taken as proof the token is live."
        ),
    )
    user_id_field: str = Field(
        default="sub",
        description=(
            "Dotted path(s) to the employee id in the userinfo JSON, e.g. ``sub`` or "
            "``data.userId``. Several candidates may be listed comma separated, and "
            "every one of them is looked up. The answer has to name exactly one "
            "account here: an answer naming two accounts is refused rather than "
            "resolved by guessing. Every candidate must be an id the org sync stored "
            "as ``external_id``."
        ),
    )
    user_source: str = Field(
        default="wecom",
        description=(
            "The ``user.source`` the org sync writes for these employees. The platform's "
            "own SSO sync writes ``wecom`` (``DEFAULT_SSO_SYNC_SOURCE``) unless the "
            "gateway names another source, and the gateway's org sync writes the same "
            "value; set it to whatever your sync writes. Leave it empty to accept any "
            "source, which needs the external id to be unique across sources."
        ),
    )
    timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    cache_seconds: int = Field(
        default=60,
        ge=0,
        le=300,
        description="How long a userinfo answer is reused for the same token. 0 disables the cache.",
    )
    pat_ttl_hours: int = Field(
        default=12,
        ge=1,
        le=24 * 7,
        description="Lifetime of a token issued by the exchange; also capped by the tenant's own TTL.",
    )
    allow_session: bool = Field(
        default=False,
        description=(
            "Whether ``grant=session`` may sign the employee in to the web UI. Off by "
            "default: userinfo proves the token is live at the SSO, not that it was "
            "minted for Qwen Office, so a full web session is an explicit opt-in."
        ),
    )
    session_ttl_minutes: int = Field(
        default=120,
        ge=5,
        le=24 * 60,
        description=(
            "Lifetime of a web session from the exchange, kept short because it is "
            "not tied to the SSO token's own expiry; the embedded page renews it. "
            "Never longer than the platform's own JWT lifetime."
        ),
    )

    @field_validator("userinfo_url")
    @classmethod
    def normalise_userinfo_url(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            return ""
        parts = urlsplit(text)
        loopback = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        # The employee's SSO bearer travels to this URL: cleartext only on loopback.
        if not parts.netloc or not (parts.scheme == "https" or (parts.scheme == "http" and loopback)):
            raise ValueError("open_api.qwenwork_sso.userinfo_url must be an absolute https URL")
        return text

    @field_validator("user_id_field")
    @classmethod
    def normalise_user_id_field(cls, value: str) -> str:
        """Keep the candidate paths in order, without blanks or repeats."""

        fields: list[str] = []
        for part in (value or "").split(","):
            candidate = part.strip()
            if candidate and candidate not in fields:
                fields.append(candidate)
        if not fields:
            # An empty list would turn every exchange into "the answer names no
            # employee". That is a deployment mistake, so it fails at boot.
            raise ValueError("open_api.qwenwork_sso.user_id_field must name at least one field")
        if len(fields) > MAX_USER_ID_FIELDS:
            # Every candidate is looked up in one query; a long list is a
            # configuration mistake, not a way to widen the net.
            raise ValueError(
                f"open_api.qwenwork_sso.user_id_field names {len(fields)} fields; at most {MAX_USER_ID_FIELDS} are read"
            )
        return ",".join(fields)

    @property
    def candidate_fields(self) -> list[str]:
        """The configured id fields, in the order they are looked up."""

        return [part.strip() for part in self.user_id_field.split(",") if part.strip()]


class OpenApiConf(BaseModel):
    credential_cache_ttl_seconds: int = Field(default=3, ge=0)
    service_account_idle_days: int = Field(default=90, ge=1)
    pat_enabled: bool = Field(
        default=True,
        description=(
            "Whether this deployment offers personal access tokens at all. This is "
            "only the deployment half: a token can be issued once a tenant admin "
            "also turns them on for the tenant, which is off until someone does. "
            "Set false to withdraw the feature from a deployment outright."
        ),
    )
    pat_admin_ttl_days: int = Field(default=7, ge=1)
    management_ui_enabled: bool = Field(
        default=True,
        description=(
            "Whether the admin console shows the Open API surfaces (service accounts, "
            "personal tokens). Separate from pat_enabled, which governs the feature "
            "itself: a deployment can run service accounts with personal tokens off. "
            "Both defaulted to false while F053 was still being built, so that COFCO "
            "could test the 3.0 upgrade without an unfinished surface in the console."
        ),
    )

    public_base_url: str = Field(
        default="",
        description=(
            "Browser-facing address of this platform, scheme://host[:port][/prefix], "
            "baked into downloaded skill packs and install prompts. Leave empty to "
            "derive it from the reverse proxy's X-Forwarded-Proto / X-Forwarded-Host "
            "headers; set it when the backend sits behind the commercial gateway, a "
            "path prefix, or any proxy that does not forward those headers."
        ),
    )

    qwenwork_sso: QwenworkSsoConf = Field(default_factory=QwenworkSsoConf)

    @field_validator("credential_cache_ttl_seconds")
    @classmethod
    def cap_credential_cache_ttl(cls, value: int) -> int:
        return min(value, 5)

    @field_validator("public_base_url")
    @classmethod
    def normalise_public_base_url(cls, value: str) -> str:
        text = (value or "").strip().rstrip("/")
        if not text:
            return ""
        parts = urlsplit(text)
        if parts.scheme not in {"http", "https"} or not parts.netloc or parts.query or parts.fragment:
            raise ValueError(
                "open_api.public_base_url must be an absolute http(s) URL such as "
                "https://kb.example.com or https://portal.example.com/bisheng"
            )
        return text


class WorkBuddyMcpConf(BaseModel):
    enabled: bool = False
    enterprise_id: str = Field(default="", pattern=r"^(?:[A-Za-z0-9_-]{1,128})?$")
    client_id: str = ""
    client_secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    tenant_id: int = Field(default=1, gt=0)
    employee_bindings: dict[str, int] = Field(default_factory=dict)
    upload_origin: str = ""

    @field_validator("upload_origin")
    @classmethod
    def validate_workbuddy_upload_origin(cls, value: str) -> str:
        if not value:
            return value
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or value != f"https://{parsed.netloc}"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.port == 0
        ):
            raise ValueError("WorkBuddy upload_origin must be an HTTPS origin")
        return value

    @field_validator("employee_bindings")
    @classmethod
    def validate_employee_bindings(cls, bindings: dict[str, int]) -> dict[str, int]:
        if (
            any(not subject or subject != subject.strip() or user_id <= 0 for subject, user_id in bindings.items())
            or len(bindings) != len(set(bindings.values()))
        ):
            raise ValueError("WorkBuddy employee bindings require unique active-account identifiers")
        return bindings


class OpenMcpConf(BaseModel):
    """Inbound MCP transport and file-adaptation safety limits."""

    max_inline_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    workbuddy: WorkBuddyMcpConf = Field(default_factory=WorkBuddyMcpConf)
    file_url_allowed_hosts: list[str] = Field(default_factory=list)
    enable_dns_rebinding_protection: bool = False
    transport_allowed_hosts: list[str] = Field(
        default_factory=lambda: [
            "127.0.0.1",
            "127.0.0.1:*",
            "localhost",
            "localhost:*",
            "[::1]",
            "[::1]:*",
        ]
    )
    transport_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:*",
            "http://127.0.0.1",
            "http://localhost:*",
            "http://localhost",
            "http://[::1]:*",
            "http://[::1]",
        ]
    )
    connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    read_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    max_redirects: int = Field(default=3, ge=0, le=10)

    @field_validator("file_url_allowed_hosts")
    @classmethod
    def normalize_hosts(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            host = value.strip().lower().rstrip(".")
            if not host or "://" in host or "/" in host or "@" in host:
                raise ValueError("open_mcp allowed hosts must contain host names only")
            if host not in normalized:
                normalized.append(host)
        return normalized

    @field_validator("transport_allowed_hosts")
    @classmethod
    def validate_transport_hosts(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values if value.strip()]
        if any("/" in value or "://" in value or "@" in value for value in normalized):
            raise ValueError("open_mcp transport_allowed_hosts must contain Host header values")
        return list(dict.fromkeys(normalized))

    @field_validator("transport_allowed_origins")
    @classmethod
    def validate_transport_origins(cls, values: list[str]) -> list[str]:
        normalized = [value.strip().rstrip("/") for value in values if value.strip()]
        for value in normalized:
            candidate = value[:-2] if value.endswith(":*") else value
            parts = urlsplit(candidate)
            if parts.scheme not in {"http", "https"} or not parts.netloc or parts.path or parts.query or parts.fragment:
                raise ValueError("open_mcp transport_allowed_origins must contain HTTP origins")
        return list(dict.fromkeys(normalized))

    @property
    def max_base64_characters(self) -> int:
        return 4 * ((self.max_inline_upload_bytes + 2) // 3)

    @property
    def max_request_body_bytes(self) -> int:
        return self.max_base64_characters + 1024 * 1024
