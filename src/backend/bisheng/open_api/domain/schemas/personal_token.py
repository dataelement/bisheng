"""Personal-token settings, issuance, and ledger contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from bisheng.open_api.domain.schemas.credential import KeyIssuedResponse, KeyItem


class PersonalTokenSettingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pat_enabled: bool
    pat_ttl_days: int = Field(ge=1, le=365)
    # Optional means "keep the stored value" (F066 design decision 4): a
    # required field would 422 older admin consoles, while an optional field
    # with a substituted default would let a stale PUT silently widen the
    # tenant's data scope.
    data_scope: Literal["all_visible", "personal_only"] | None = None
    # Same rule as ``data_scope``: absent keeps the stored value, so a stale
    # admin console can never flip the write switch by omission.
    write_enabled: bool | None = None


class PersonalTokenSettingResponse(BaseModel):
    deployment_enabled: bool
    pat_enabled: bool
    effective_enabled: bool
    pat_write_enabled: bool = False
    pat_ttl_days: int
    data_scope: str


class PersonalTokenStatus(BaseModel):
    enabled: bool
    token: KeyItem | None
    holder_is_admin: bool
    data_scope: str
    ttl_days: int
    # Scopes a token issued right now would carry (empty while personal tokens
    # are disabled). A caller that keeps a copy of the token — the MCP OAuth
    # gateway — compares this with the copy's scopes and re-issues on a
    # mismatch, so a token signed before the write switch was flipped does not
    # outlive the switch.
    issuable_scopes: list[str] = Field(default_factory=list)


class PersonalTokenScopeSync(BaseModel):
    """Result of bringing a connector token's scopes in line with the tenant's current setting."""

    scopes: list[str]
    changed: bool


class PersonalTokenIssued(KeyIssuedResponse):
    holder_is_admin: bool


class PersonalTokenLedgerItem(BaseModel):
    id: int
    holder_user_id: int
    holder_name: str
    key_mask: str
    scopes: list[str]
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    revoke_reason: str | None
    is_valid: bool
    holder_is_admin: bool
    create_time: datetime | None
    # The slot the token belongs to: "self" for the token the employee signs
    # for their own AI assistant, "mcp" for the one an external connector
    # issues on their behalf. None for a credential created before the split.
    purpose: str | None
    name: str


class PersonalTokenLedgerPage(BaseModel):
    data: list[PersonalTokenLedgerItem]
    total: int


class PersonalTokenInstallPrompt(BaseModel):
    prompt: str
    skill_pack_url: str
