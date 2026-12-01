from datetime import datetime, timedelta
from types import SimpleNamespace

from bisheng.database.models.tenant import UserTenant
from bisheng.open_api.domain.models.api_credential import REVOKE_REASON_REGENERATED, ApiCredential
from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting
from bisheng.open_api.domain.repositories.credential_repository import CredentialRepository
from bisheng.open_api.domain.services.credential_service import hash_token
from bisheng.open_api.domain.services.personal_token_service import (
    PERSONAL_TOKEN_NAME,
    TOKEN_PURPOSE_MCP,
    TOKEN_PURPOSE_SELF,
    PersonalTokenService,
)
from bisheng.user.domain.models.user import User


async def _seed(open_api_db):
    async with open_api_db() as session:
        user = User(user_name="holder", password="unused", delete=0)
        session.add(user)
        await session.flush()
        session.add(UserTenant(user_id=user.user_id, tenant_id=1, status="active", is_active=1))
        session.add(OpenApiTenantSetting(tenant_id=1, pat_enabled=True))
        await session.commit()
        return user


async def test_issue_is_one_time_plaintext_and_regeneration_revokes_old(
    open_api_db,
    fake_redis,
    monkeypatch,
):
    holder = await _seed(open_api_db)
    events = []

    async def not_admin(_user_id, _tenant_id):
        return False

    async def audit(**kwargs):
        events.append(kwargs)

    monkeypatch.setattr(PersonalTokenService, "_is_admin", not_admin)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.personal_token_service.AuditLogDao.ainsert_v2",
        audit,
    )
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled",
        True,
    )

    before = datetime.now()
    first = await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator)
    after = datetime.now()
    second = await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator)
    rows = await CredentialRepository.list_by_subject("natural_person", holder.user_id)

    assert first.plaintext.startswith("bs-pat-")
    assert before + timedelta(days=365) <= first.expires_at <= after + timedelta(days=365)
    assert second.plaintext != first.plaintext
    assert rows[1].revoke_reason == REVOKE_REASON_REGENERATED
    assert rows[0].revoked_at is None
    assert all(first.plaintext not in repr(event) and second.plaintext not in repr(event) for event in events)


async def test_admin_holder_ttl_is_capped_and_flagged(open_api_db, fake_redis, monkeypatch):
    holder = await _seed(open_api_db)

    async def is_admin(_user_id, _tenant_id):
        return True

    async def audit(**_kwargs):
        return None

    monkeypatch.setattr(PersonalTokenService, "_is_admin", is_admin)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.personal_token_service.AuditLogDao.ainsert_v2",
        audit,
    )
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled",
        True,
    )
    before = datetime.now()
    issued = await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator)

    assert issued.holder_is_admin is True
    assert 6 <= (issued.expires_at - before).days <= 7


async def test_tenant_migration_preserves_pat_and_invalidates_cached_principal(
    open_api_db,
    fake_redis,
    monkeypatch,
):
    holder = await _seed(open_api_db)
    events = []

    async def not_admin(_user_id, _tenant_id):
        return False

    async def audit(**kwargs):
        events.append(kwargs)

    monkeypatch.setattr(PersonalTokenService, "_is_admin", not_admin)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.personal_token_service.AuditLogDao.ainsert_v2",
        audit,
    )
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled",
        True,
    )
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)
    issued = await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator)
    digest = hash_token(issued.plaintext)
    fake_redis.values[f"oapi:cred:{digest}"] = {"stale": True}

    assert await PersonalTokenService.migrate_tenant(user_id=holder.user_id, tenant_id=2) == 1

    row = await CredentialRepository.get_by_hash(digest)
    assert row is not None
    assert row.tenant_id == 2
    assert row.revoked_at is None
    assert f"oapi:cred:{digest}" not in fake_redis.values
    migration = next(event for event in events if event["action"] == "open_api.pat.tenant_migrate")
    assert migration["metadata"]["old_tenant_id"] == 1
    assert migration["metadata"]["new_tenant_id"] == 2


def _patch_operator_env(monkeypatch, events=None):
    """Common setup for the issuance tests: a non-admin holder on an enabled tenant."""

    async def not_admin(_user_id, _tenant_id):
        return False

    async def audit(**kwargs):
        if events is not None:
            events.append(kwargs)

    monkeypatch.setattr(PersonalTokenService, "_is_admin", not_admin)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.personal_token_service.AuditLogDao.ainsert_v2",
        audit,
    )
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled",
        True,
    )


async def _active_rows(user_id):
    rows = await CredentialRepository.list_by_subject("natural_person", user_id, include_revoked=False)
    return rows


async def test_mcp_issue_keeps_the_self_signed_token_alive(open_api_db, fake_redis, monkeypatch):
    """F2836: the MCP slot is separate — issuing it must not revoke the self-signed token."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    self_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )
    mcp_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )

    active = await _active_rows(holder.user_id)
    assert len(active) == 2
    assert {row.id for row in active} == {self_issued.id, mcp_issued.id}


async def test_self_issue_keeps_the_mcp_token_alive(open_api_db, fake_redis, monkeypatch):
    """F2836: the employee regenerating their own token must not kill the MCP one."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    mcp_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )
    self_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )

    active = await _active_rows(holder.user_id)
    assert len(active) == 2
    assert {row.id for row in active} == {self_issued.id, mcp_issued.id}


async def test_reissuing_the_same_purpose_revokes_only_that_purpose(open_api_db, fake_redis, monkeypatch):
    """F2836: one slot per purpose — the old token of that purpose is revoked, the other stays."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    first_self = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )
    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP)
    second_mcp = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )

    rows = await CredentialRepository.list_by_subject("natural_person", holder.user_id)
    revoked = [row for row in rows if row.revoked_at is not None]
    assert len(revoked) == 1
    assert revoked[0].revoke_reason == REVOKE_REASON_REGENERATED
    assert revoked[0].id != first_self.id

    active = await _active_rows(holder.user_id)
    assert {row.id for row in active} == {first_self.id, second_mcp.id}


async def test_status_reports_the_self_token_only(open_api_db, fake_redis, monkeypatch):
    """F2836: the AI-assistant page keeps showing the self-signed token, whatever the MCP slot holds."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    self_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )
    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP)

    status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=TOKEN_PURPOSE_SELF)
    mcp_status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=TOKEN_PURPOSE_MCP)

    assert status.token is not None and status.token.id == self_issued.id
    assert mcp_status.token is not None
    assert mcp_status.token.id != self_issued.id


async def test_revoke_self_keeps_the_mcp_token_alive(open_api_db, fake_redis, monkeypatch):
    """F2836: revoking the self token from the page leaves the MCP slot untouched."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    self_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )
    mcp_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )

    revoked = await PersonalTokenService.revoke_self(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )

    assert revoked == 1
    active = await _active_rows(holder.user_id)
    assert [row.id for row in active] == [mcp_issued.id]
    assert self_issued.id not in {row.id for row in active}


async def test_revoke_mcp_keeps_the_self_token_alive(open_api_db, fake_redis, monkeypatch):
    """F2836: the MCP slot has its own revoke button and does not touch the self token."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    self_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )
    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP)

    revoked = await PersonalTokenService.revoke_self(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )

    assert revoked == 1
    active = await _active_rows(holder.user_id)
    assert [row.id for row in active] == [self_issued.id]


async def test_tokens_issued_before_the_split_still_count_as_the_self_slot(open_api_db, fake_redis, monkeypatch):
    """F2836: no data migration — a token minted before the split keeps its name, so it is
    still the self-signed slot and still works."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)

    plaintext = "bs-pat-" + "a" * 43
    async with open_api_db() as session:
        session.add(
            ApiCredential(
                tenant_id=1,
                subject_kind="natural_person",
                subject_id=holder.user_id,
                name=PERSONAL_TOKEN_NAME,
                key_prefix="bs-pat-",
                last4=plaintext[-4:],
                token_hash=hash_token(plaintext),
                scopes=["knowledge:read"],
                expires_at=datetime.now() + timedelta(days=365),
                created_by=holder.user_id,
            )
        )
        await session.commit()

    status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=TOKEN_PURPOSE_SELF)
    mcp_status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=TOKEN_PURPOSE_MCP)

    assert status.token is not None
    assert status.token.key_mask == "bs-pat-********" + plaintext[-4:]
    assert mcp_status.token is None


async def test_admin_revoke_by_holder_covers_both_purposes(open_api_db, fake_redis, monkeypatch):
    """F2836: admin revocation stays employee-wide — it must still reach the MCP slot."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF)
    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP)

    revoked = await PersonalTokenService.revoke_by_holder(tenant_id=1, user_id=holder.user_id, operator=operator)

    assert revoked == 2
    assert await _active_rows(holder.user_id) == []


async def test_admin_revoke_by_id_records_the_slot_it_revoked(open_api_db, fake_redis, monkeypatch):
    """F2836: the admin ledger revokes one row at a time — the audit must name the slot."""

    holder = await _seed(open_api_db)
    events = []
    _patch_operator_env(monkeypatch, events)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    self_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )
    mcp_issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )

    await PersonalTokenService.revoke_by_id(tenant_id=1, credential_id=mcp_issued.id, operator=operator)
    mcp_event = next(event for event in events if event["action"].endswith(".revoke"))
    assert mcp_event["action"] == "open_api.mcp_token.revoke"
    assert mcp_event["metadata"]["purpose"] == "mcp"

    await PersonalTokenService.revoke_by_id(tenant_id=1, credential_id=self_issued.id, operator=operator)
    self_event = [event for event in events if event["action"].endswith(".revoke")][-1]
    # The self-signed slot keeps its historical action name, so existing audit
    # queries keep matching.
    assert self_event["action"] == "open_api.pat.revoke"
    assert self_event["metadata"]["purpose"] == "self"


async def test_ledger_reports_which_slot_each_token_belongs_to(open_api_db, fake_redis, monkeypatch):
    """F2836: two slots per employee — the admin ledger must tell them apart."""

    holder = await _seed(open_api_db)
    _patch_operator_env(monkeypatch)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF)
    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP)

    page = await PersonalTokenService.list_page(tenant_id=1, page=1, page_size=10)

    assert {item.purpose for item in page.data} == {"self", "mcp"}
    assert {item.name for item in page.data} == {PERSONAL_TOKEN_NAME, "MCP access token"}


async def test_migrate_tenant_names_the_slot_it_moved(open_api_db, fake_redis, monkeypatch):
    """F2836: moving a holder to another tenant keeps both slots — and says which moved."""

    holder = await _seed(open_api_db)
    events = []
    _patch_operator_env(monkeypatch, events)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF)
    await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP)

    assert await PersonalTokenService.migrate_tenant(user_id=holder.user_id, tenant_id=2) == 2

    actions = {event["action"] for event in events if event["action"].endswith(".tenant_migrate")}
    assert actions == {"open_api.pat.tenant_migrate", "open_api.mcp_token.tenant_migrate"}
    purposes = {event["metadata"]["purpose"] for event in events if event["action"].endswith(".tenant_migrate")}
    assert purposes == {"self", "mcp"}
