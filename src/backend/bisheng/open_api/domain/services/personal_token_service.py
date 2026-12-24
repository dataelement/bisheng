"""Issuance and governance for natural-person access tokens."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from bisheng.common.errcode.open_api import (
    OpenApiCredentialInvalidError,
    PersonalTokenDisabledError,
    PersonalTokenEndpointNotAllowedError,
    PersonalTokenHolderInvalidError,
)
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import (
    DEFAULT_TENANT_ID,
    bypass_tenant_filter,
    current_tenant_id,
    get_current_tenant_id,
    visible_tenant_ids,
)
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.open_api.domain.models.api_credential import (
    PERSONAL_TOKEN_NAME,
    REVOKE_REASON_MANUAL,
    REVOKE_REASON_REGENERATED,
    SUBJECT_KIND_NATURAL_PERSON,
    ApiCredential,
)
from bisheng.open_api.domain.repositories.credential_repository import CredentialRepository
from bisheng.open_api.domain.scopes import UPLOAD_ONCE_SCOPE
from bisheng.open_api.domain.repositories.owner_repository import NaturalPersonRecord, OwnerRepository
from bisheng.open_api.domain.schemas.credential import KeyIssueRequest, KeyItem
from bisheng.open_api.domain.schemas.personal_token import (
    PersonalTokenIssued,
    PersonalTokenLedgerItem,
    PersonalTokenLedgerPage,
    PersonalTokenScopeSync,
    PersonalTokenStatus,
)
from bisheng.open_api.domain.services.credential_service import MCP_TOKEN_NAME, UPLOAD_TOKEN_NAME, CredentialService
from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService

PERSONAL_TOKEN_SCOPE = "knowledge:read"
PERSONAL_TOKEN_WRITE_SCOPE = "knowledge:write"

# A personal token occupies one slot per purpose. Issuing one purpose revokes
# only the previous token of that purpose, so the token the employee signs for
# the AI assistant and the one an external service issues on their behalf can
# coexist instead of overwriting each other.
TokenPurpose = Literal["self", "mcp", "upload", "qwenwork"]

TOKEN_PURPOSE_SELF: TokenPurpose = "self"
TOKEN_PURPOSE_MCP: TokenPurpose = "mcp"
# Short-lived slot for a single large-file upload: the assistant fetches it through
# the MCP tool and hands it to curl, so the file bytes never pass through the model.
TOKEN_PURPOSE_UPLOAD: TokenPurpose = "upload"
UPLOAD_TOKEN_TTL_MINUTES = 10
# Issued by the Qwen Office sign-in exchange: short-lived, re-issued whenever
# the employee's SSO session is presented again. Always read-only.
TOKEN_PURPOSE_QWENWORK: TokenPurpose = "qwenwork"

# The purpose travels in ``api_credential.name`` — no schema change, and no
# new credential kind: both slots stay ``natural_person`` credentials with the
# ``bs-pat-`` prefix.
PURPOSE_TOKEN_NAMES: dict[TokenPurpose, str] = {
    TOKEN_PURPOSE_SELF: PERSONAL_TOKEN_NAME,
    TOKEN_PURPOSE_MCP: MCP_TOKEN_NAME,
    TOKEN_PURPOSE_UPLOAD: UPLOAD_TOKEN_NAME,
    TOKEN_PURPOSE_QWENWORK: "Qwen Office sign-in token",
}

# Audit action prefixes per purpose. The self-signed slot keeps its historical
# action names so existing audit queries keep working.
PURPOSE_AUDIT_PREFIXES: dict[TokenPurpose, str] = {
    TOKEN_PURPOSE_SELF: "open_api.pat",
    TOKEN_PURPOSE_MCP: "open_api.mcp_token",
    TOKEN_PURPOSE_UPLOAD: "open_api.upload_token",
    TOKEN_PURPOSE_QWENWORK: "open_api.qwenwork_token",
}

# Reverse lookup: which purpose a stored credential belongs to. A credential
# created before the split — or one outside these two slots — has no purpose
# and keeps the generic audit action.
TOKEN_NAME_PURPOSES: dict[str, TokenPurpose] = {name: purpose for purpose, name in PURPOSE_TOKEN_NAMES.items()}


class PersonalTokenService:
    @classmethod
    async def status(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        purpose: TokenPurpose = TOKEN_PURPOSE_SELF,
    ) -> PersonalTokenStatus:
        setting = await TenantSettingService.get_response(tenant_id)
        token = await cls._current_item(tenant_id=tenant_id, user_id=user_id, purpose=purpose)
        holder_is_admin = await cls._is_admin(user_id, tenant_id)
        ttl_days = setting.pat_ttl_days
        if holder_is_admin:
            # The effective value after the admin cap — the client renders
            # this number verbatim and never recomputes it from config.
            ttl_days = min(ttl_days, settings.open_api.pat_admin_ttl_days)
        return PersonalTokenStatus(
            enabled=setting.effective_enabled,
            token=token,
            holder_is_admin=holder_is_admin,
            data_scope=setting.data_scope,
            ttl_days=ttl_days,
            issuable_scopes=(
                cls._scopes_for(write_enabled=setting.pat_write_enabled) if setting.effective_enabled else []
            ),
        )

    @staticmethod
    def _scopes_for(*, write_enabled: bool, purpose: TokenPurpose | None = None) -> list[str]:
        """Scopes a token in ``purpose`` gets.

        The self-signed slot, the connector slot and the upload slot can write once
        the tenant turns the write switch on. The Qwen Office sign-in slot stays
        read-only whatever the switch says: that token is handed to a third-party
        client, and the exchange only ever promises read access.
        """
        if purpose == TOKEN_PURPOSE_QWENWORK:
            return [PERSONAL_TOKEN_SCOPE]
        if write_enabled:
            return [PERSONAL_TOKEN_SCOPE, PERSONAL_TOKEN_WRITE_SCOPE]
        return [PERSONAL_TOKEN_SCOPE]

    @classmethod
    async def issue(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        operator,
        purpose: TokenPurpose = TOKEN_PURPOSE_SELF,
        max_ttl: timedelta | None = None,
    ) -> PersonalTokenIssued:
        """Issue a token in ``purpose``'s slot, revoking only that slot's old one.

        ``max_ttl`` shortens the lifetime below the tenant's setting; it can
        never lengthen it.
        """
        setting = await TenantSettingService.get_response(tenant_id)
        if not setting.effective_enabled:
            raise PersonalTokenDisabledError()
        holder = await cls._active_holder(user_id, tenant_id)
        holder_is_admin = await cls._is_admin(user_id, tenant_id)
        ttl_days = setting.pat_ttl_days
        if holder_is_admin:
            ttl_days = min(ttl_days, settings.open_api.pat_admin_ttl_days)

        lifetime = timedelta(days=ttl_days)
        if max_ttl is not None:
            lifetime = min(lifetime, max_ttl)

        audit_prefix = PURPOSE_AUDIT_PREFIXES[purpose]
        await cls._revoke_active(
            tenant_id=tenant_id,
            user_id=user_id,
            reason=REVOKE_REASON_REGENERATED,
            operator=operator,
            action=f"{audit_prefix}.regenerate",
            purpose=purpose,
        )
        issued = await CredentialService.issue(
            tenant_id=tenant_id,
            subject_kind=SUBJECT_KIND_NATURAL_PERSON,
            subject_id=user_id,
            request=KeyIssueRequest(
                name=PURPOSE_TOKEN_NAMES[purpose],
                scopes=cls._scopes_for(write_enabled=setting.pat_write_enabled, purpose=purpose),
                expires_at=datetime.now() + lifetime,
            ),
            created_by=operator.user_id,
        )
        await cls._audit(
            operator,
            f"{audit_prefix}.create",
            credential_id=issued.id,
            holder=holder,
            key_mask=issued.key_mask,
            purpose=purpose,
        )
        return PersonalTokenIssued(**issued.model_dump(), holder_is_admin=holder_is_admin)

    @classmethod
    async def sync_mcp_scopes(cls, *, authorization: str | None) -> PersonalTokenScopeSync:
        """Bring a connector token's scopes in line with what the tenant allows now.

        The caller proves itself with the token, not with a login session: the MCP OAuth
        gateway holds the employee's connector token but has no session while it forwards
        calls, so without this a token signed before the write switch was flipped keeps
        its old scopes until the employee authorizes again.

        The token is updated in place — same secret, same expiry — so a call can neither
        mint a new secret nor outlive the TTL policy. The scopes are exactly what
        ``issue`` would sign right now; the caller cannot choose them. Only the connector
        slot qualifies: the self-signed token is copied into tools by the employee, and
        must not gain scopes without them signing a new one.
        """
        # Imported here: credential_validator imports credential_service, which this module also imports.
        from bisheng.open_api.domain.services.credential_validator import validate_bearer

        principal = await validate_bearer(authorization)
        if principal.actor_kind != SUBJECT_KIND_NATURAL_PERSON:
            raise PersonalTokenEndpointNotAllowedError()
        with bypass_tenant_filter():
            row = await CredentialRepository.get(principal.credential_id)
        # The principal may come from the credential cache; the row is the source of truth.
        if row is None or row.subject_kind != SUBJECT_KIND_NATURAL_PERSON or not row.is_valid_at(datetime.now()):
            raise OpenApiCredentialInvalidError()
        if row.name != MCP_TOKEN_NAME:
            raise PersonalTokenEndpointNotAllowedError()
        # There is no login session, so the request carries no tenant: run under the token's own.
        tenant_token = current_tenant_id.set(row.tenant_id)
        visible_token = visible_tenant_ids.set(frozenset({DEFAULT_TENANT_ID, row.tenant_id}))
        try:
            setting = await TenantSettingService.get_response(row.tenant_id)
            if not setting.effective_enabled:
                raise PersonalTokenDisabledError()
            holder = await cls._active_holder(row.subject_id, row.tenant_id)

            old_scopes = sorted(row.scopes or [])
            new_scopes = cls._scopes_for(write_enabled=setting.pat_write_enabled)
            if old_scopes == sorted(new_scopes):
                return PersonalTokenScopeSync(scopes=new_scopes, changed=False)

            row.scopes = new_scopes
            with bypass_tenant_filter():
                await CredentialRepository.save(row)
            await CredentialService.invalidate_cache((row.token_hash,))
            await AuditLogDao.ainsert_v2(
                tenant_id=row.tenant_id,
                operator_id=holder.user_id,
                operator_tenant_id=row.tenant_id,
                action=f"{PURPOSE_AUDIT_PREFIXES[TOKEN_PURPOSE_MCP]}.scope_sync",
                target_type="api_credential",
                target_id=str(row.id),
                object_name=holder.user_name,
                metadata={
                    "credential_id": row.id,
                    "subject_kind": SUBJECT_KIND_NATURAL_PERSON,
                    "subject_id": holder.user_id,
                    "key_mask": row.key_mask,
                    "purpose": TOKEN_PURPOSE_MCP,
                    "old_scopes": old_scopes,
                    "new_scopes": sorted(new_scopes),
                },
            )
            return PersonalTokenScopeSync(scopes=new_scopes, changed=True)
        finally:
            visible_tenant_ids.reset(visible_token)
            current_tenant_id.reset(tenant_token)

    @classmethod
    async def issue_upload(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        operator,
    ) -> PersonalTokenIssued:
        """Issue a 10-minute token for one large-file upload.

        It lives in its own slot, so it never replaces the connector token, and it is
        only available once the tenant has opened personal-token writes.
        """
        setting = await TenantSettingService.get_response(tenant_id)
        if not setting.effective_enabled or not setting.pat_write_enabled:
            raise PersonalTokenDisabledError()
        holder = await cls._active_holder(user_id, tenant_id)
        holder_is_admin = await cls._is_admin(user_id, tenant_id)
        audit_prefix = PURPOSE_AUDIT_PREFIXES[TOKEN_PURPOSE_UPLOAD]
        await cls._revoke_active(
            tenant_id=tenant_id,
            user_id=user_id,
            reason=REVOKE_REASON_REGENERATED,
            operator=operator,
            action=f"{audit_prefix}.regenerate",
            purpose=TOKEN_PURPOSE_UPLOAD,
        )
        issued = await CredentialService.issue(
            tenant_id=tenant_id,
            subject_kind=SUBJECT_KIND_NATURAL_PERSON,
            subject_id=user_id,
            request=KeyIssueRequest(
                name=UPLOAD_TOKEN_NAME,
                scopes=[UPLOAD_ONCE_SCOPE],
                expires_at=datetime.now() + timedelta(minutes=UPLOAD_TOKEN_TTL_MINUTES),
            ),
            created_by=operator.user_id,
            internal_scopes=frozenset({UPLOAD_ONCE_SCOPE}),
        )
        await cls._audit(
            operator,
            f"{audit_prefix}.create",
            credential_id=issued.id,
            holder=holder,
            key_mask=issued.key_mask,
            purpose=TOKEN_PURPOSE_UPLOAD,
        )
        return PersonalTokenIssued(**issued.model_dump(), holder_is_admin=holder_is_admin)

    @classmethod
    async def revoke_self(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        operator,
        purpose: TokenPurpose = TOKEN_PURPOSE_SELF,
    ) -> int:
        audit_prefix = PURPOSE_AUDIT_PREFIXES[purpose]
        return await cls._revoke_active(
            tenant_id=tenant_id,
            user_id=user_id,
            reason=REVOKE_REASON_MANUAL,
            operator=operator,
            action=f"{audit_prefix}.delete",
            purpose=purpose,
        )

    @classmethod
    async def revoke_by_holder(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        operator,
    ) -> int:
        await cls._active_holder(user_id, tenant_id)
        return await cls._revoke_active(
            tenant_id=tenant_id,
            user_id=user_id,
            reason=REVOKE_REASON_MANUAL,
            operator=operator,
            action="open_api.pat.revoke_holder",
            purpose=None,
        )

    @classmethod
    async def revoke_by_id(
        cls,
        *,
        tenant_id: int,
        credential_id: int,
        operator,
    ) -> KeyItem:
        row = await CredentialRepository.get(credential_id)
        if row is None or row.tenant_id != tenant_id or row.subject_kind != SUBJECT_KIND_NATURAL_PERSON:
            from bisheng.common.errcode.open_api import ApiCredentialNotFoundError

            raise ApiCredentialNotFoundError()
        item = await CredentialService.revoke(
            SUBJECT_KIND_NATURAL_PERSON,
            row.subject_id,
            credential_id,
            reason=REVOKE_REASON_MANUAL,
        )
        # The admin path knows which slot it revoked from the stored name, so
        # the audit lands under the same action prefix the slot itself uses.
        purpose = TOKEN_NAME_PURPOSES.get(row.name)
        audit_prefix = PURPOSE_AUDIT_PREFIXES.get(purpose, PURPOSE_AUDIT_PREFIXES[TOKEN_PURPOSE_SELF])
        await cls._audit(
            operator,
            f"{audit_prefix}.revoke",
            credential_id=row.id,
            holder=await cls._holder_record(row.subject_id),
            key_mask=row.key_mask,
            purpose=purpose,
        )
        return item

    @classmethod
    async def list_page(cls, *, tenant_id: int, page: int, page_size: int) -> PersonalTokenLedgerPage:
        rows, total = await CredentialRepository.list_natural_person_page(
            tenant_id=tenant_id,
            page=page,
            page_size=page_size,
        )
        items = [await cls._ledger_item(row) for row in rows]
        return PersonalTokenLedgerPage(data=items, total=total)

    @classmethod
    async def cascade_revoke(cls, *, tenant_id: int, user_id: int, reason: str) -> int:
        rows = await CredentialRepository.revoke_natural_person(
            tenant_id=tenant_id,
            user_id=user_id,
            reason=reason,
        )
        await CredentialService.invalidate_cache(row.token_hash for row in rows)
        return len(rows)

    @classmethod
    async def migrate_tenant(cls, *, user_id: int, tenant_id: int) -> int:
        """Keep an active PAT usable when its holder moves to another tenant."""

        migrated = await CredentialRepository.migrate_natural_person_tenant(
            user_id=user_id,
            tenant_id=tenant_id,
        )
        await CredentialService.invalidate_cache(row.token_hash for row, _old in migrated)
        for row, old_tenant_id in migrated:
            purpose = TOKEN_NAME_PURPOSES.get(row.name)
            audit_prefix = PURPOSE_AUDIT_PREFIXES.get(purpose, PURPOSE_AUDIT_PREFIXES[TOKEN_PURPOSE_SELF])
            await AuditLogDao.ainsert_v2(
                tenant_id=tenant_id,
                operator_id=user_id,
                operator_tenant_id=tenant_id,
                action=f"{audit_prefix}.tenant_migrate",
                target_type="api_credential",
                target_id=str(row.id),
                metadata={
                    "credential_id": row.id,
                    "subject_kind": SUBJECT_KIND_NATURAL_PERSON,
                    "subject_id": user_id,
                    "old_tenant_id": old_tenant_id,
                    "new_tenant_id": tenant_id,
                    "key_mask": row.key_mask,
                    "purpose": purpose,
                },
            )
        return len(migrated)

    @classmethod
    async def _revoke_active(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        reason: str,
        operator,
        action: str,
        purpose: TokenPurpose | None = None,
    ) -> int:
        """Revoke the holder's active tokens.

        ``purpose`` narrows the revocation to one slot; ``None`` revokes every
        personal token of the holder (admin-side revocation).
        """

        rows = await CredentialRepository.revoke_natural_person(
            tenant_id=tenant_id,
            user_id=user_id,
            reason=reason,
            name=PURPOSE_TOKEN_NAMES[purpose] if purpose else None,
        )
        await CredentialService.invalidate_cache(row.token_hash for row in rows)
        for row in rows:
            await cls._audit(
                operator,
                action,
                credential_id=row.id,
                holder=await cls._holder_record(user_id),
                key_mask=row.key_mask,
                purpose=purpose,
            )
        return len(rows)

    @staticmethod
    async def _active_holder(user_id: int, tenant_id: int) -> NaturalPersonRecord:
        holder = await OwnerRepository.get_active_natural_person(user_id)
        if holder is None or holder.tenant_id != tenant_id:
            raise PersonalTokenHolderInvalidError()
        return holder

    @staticmethod
    async def _holder_record(user_id: int) -> NaturalPersonRecord:
        holder = await OwnerRepository.get_active_natural_person(user_id)
        if holder is not None:
            return holder
        return NaturalPersonRecord(user_id=user_id, user_name="", tenant_id=0)

    @staticmethod
    async def _is_admin(user_id: int, tenant_id: int) -> bool:
        from bisheng.permission.application.relation_api import is_tenant_admin
        from bisheng.utils.http_middleware import _check_is_global_super

        return await _check_is_global_super(user_id) or await is_tenant_admin(user_id, tenant_id)

    @classmethod
    async def _current_item(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        purpose: TokenPurpose = TOKEN_PURPOSE_SELF,
    ) -> KeyItem | None:
        rows = await CredentialRepository.list_by_subject(
            SUBJECT_KIND_NATURAL_PERSON,
            user_id,
            include_revoked=False,
            name=PURPOSE_TOKEN_NAMES[purpose],
        )
        row = next((item for item in rows if item.tenant_id == tenant_id), None)
        return KeyItem.from_row(row) if row is not None else None

    @classmethod
    async def _ledger_item(cls, row: ApiCredential) -> PersonalTokenLedgerItem:
        holder = await cls._holder_record(row.subject_id)
        return PersonalTokenLedgerItem(
            id=row.id,
            holder_user_id=row.subject_id,
            holder_name=holder.user_name,
            key_mask=row.key_mask,
            scopes=list(row.scopes or []),
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            last_used_at=row.last_used_at,
            revoke_reason=row.revoke_reason,
            is_valid=row.is_valid_at(datetime.now()),
            holder_is_admin=await cls._is_admin(row.subject_id, row.tenant_id),
            create_time=row.create_time,
            purpose=TOKEN_NAME_PURPOSES.get(row.name),
            name=row.name,
        )

    @staticmethod
    async def _audit(
        operator,
        action: str,
        *,
        credential_id: int,
        holder: NaturalPersonRecord,
        key_mask: str,
        purpose: TokenPurpose | None = None,
    ) -> None:
        tenant_id = get_current_tenant_id() or operator.tenant_id
        await AuditLogDao.ainsert_v2(
            tenant_id=tenant_id,
            operator_id=operator.user_id,
            operator_tenant_id=tenant_id,
            action=action,
            target_type="api_credential",
            target_id=str(credential_id),
            object_name=holder.user_name,
            metadata={
                "credential_id": credential_id,
                "subject_kind": SUBJECT_KIND_NATURAL_PERSON,
                "subject_id": holder.user_id,
                "key_mask": key_mask,
                "purpose": purpose,
            },
        )
