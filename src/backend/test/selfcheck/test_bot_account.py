"""F001 decisions 7 and 11 / AC-25, AC-26, AC-27, AC-29: the selfcheck_bot account.

Every collaborator (user DAO, account identity, policy bindings, service accounts,
credentials) is replaced with an in-memory fake, so the tests pin which existing
service each step goes through and what it may touch.
"""

import re
from types import SimpleNamespace

import pytest

from bisheng.common.errcode.selfcheck import SelfcheckBotNameTakenError
from bisheng.common.errcode.user import AccountAlreadyExistsError
from bisheng.database.constants import DefaultRole
from bisheng.selfcheck.domain.models.run import SelfcheckRunDao
from bisheng.selfcheck.domain.services import bot_account as mod
from bisheng.selfcheck.domain.services.bot_account import BOT_NAME, BotAccount
from bisheng.selfcheck.domain.services.cleanup import Cleanup
from bisheng.user.domain.models.user import User

RUN_ID = 11
RUN_NO = "20261209120000ab12"
OPERATOR_ROLE = 9


class World:
    def __init__(self):
        self.users: dict[int, User] = {}
        self.bindings: dict[int, set[int]] = {}
        self.persisted: list[tuple[int, int]] = []
        self.jwt_invalidated: list[int] = []
        self.error_counter_cleared: list[int] = []
        self.binding_calls: list[tuple] = []
        self.service_accounts: dict[int, SimpleNamespace] = {}
        self.issued: list[dict] = []
        self.fail_revoke = False

    def add_user(self, **kwargs) -> User:
        user = User(user_id=len(self.users) + 1, password="x", **kwargs)
        self.users[user.user_id] = user
        self.bindings[user.user_id] = {DefaultRole}
        return user


@pytest.fixture
def world(monkeypatch):
    w = World()

    async def by_username(name):
        return [u.model_copy() for u in w.users.values() if u.user_name == name]

    async def by_purpose():
        rows = [u for u in w.users.values() if u.system_purpose == "selfcheck"]
        return rows[0].model_copy() if rows else None

    async def login_candidates(account):
        return [u.model_copy() for u in w.users.values() if u.external_id == account and u.delete == 0]

    async def acreate_local(user, role_ids=None, group_ids=None):
        if any(u.external_id == user.external_id for u in w.users.values()):
            raise AccountAlreadyExistsError(field="external_id")
        user.user_id = len(w.users) + 1
        w.users[user.user_id] = user.model_copy()
        w.bindings[user.user_id] = set(role_ids or [])
        return user

    async def persist(changed, from_sync=False):
        w.users[changed.user_id] = changed.model_copy()
        w.persisted.append((changed.user_id, changed.delete))
        return changed

    async def invalidate(user_id):
        # Like the real one: disabling bumps token_version, which kills every earlier session.
        w.jwt_invalidated.append(user_id)
        w.users[user_id].token_version += 1

    async def get_user(user_id):
        return w.users[user_id].model_copy()

    async def clear_errors(user_id):
        w.error_counter_cleared.append(user_id)

    async def sync_user(user_id, **kwargs):
        return SimpleNamespace(id=1)

    async def read_subject(user_id, **kwargs):
        return SimpleNamespace(
            user_id=user_id,
            home_tenant_id=1,
            bindings=tuple(SimpleNamespace(role_id=r) for r in sorted(w.bindings[user_id])),
        )

    async def grant(user_id, expected_home, picked, **kwargs):
        w.binding_calls.append(("grant", user_id, set(picked)))
        w.bindings[user_id] |= set(picked)

    async def replace(user_id, expected_home, replace_ids, picked, **kwargs):
        if w.fail_revoke:
            raise RuntimeError("policy store offline")
        w.binding_calls.append(("replace", user_id, set(replace_ids), set(picked)))
        w.bindings[user_id] = (w.bindings[user_id] - set(replace_ids)) | set(picked)

    async def init_login_user(user_id, user_name, tenant_id=None, token_version=0, **kwargs):
        # The real one also takes token_version from the caller and defaults it to 0.
        return SimpleNamespace(
            user_id=user_id, user_name=user_name, tenant_id=1, token_version=token_version, is_global_super=False
        )

    monkeypatch.setattr(mod.UserDao, "aget_users_by_username", by_username)
    monkeypatch.setattr(mod.UserDao, "aget_login_candidates_by_account", login_candidates)
    monkeypatch.setattr(mod, "_bot_by_purpose", by_purpose)
    monkeypatch.setattr(mod.UserDao, "aget_user", get_user)
    monkeypatch.setattr(mod.AccountIdentityService, "acreate_local", acreate_local)
    monkeypatch.setattr(mod.UserService, "apersist_profile_update", persist)
    monkeypatch.setattr(mod.UserService, "ainvalidate_jwt_after_account_disabled", invalidate)
    monkeypatch.setattr(mod.UserService, "clear_error_password_key", clear_errors)
    monkeypatch.setattr(mod.UserTenantSyncService, "sync_user", sync_user)
    monkeypatch.setattr(mod, "read_policy_subject", read_subject)
    monkeypatch.setattr(mod, "grant_policy_bindings", grant)
    monkeypatch.setattr(mod, "replace_policy_bindings", replace)
    monkeypatch.setattr(mod.UserPayload, "init_login_user", init_login_user)
    # Check domains register sweepers on import; this suite covers only the bot account's own.
    monkeypatch.setattr(Cleanup, "_sweepers", {"service_account": mod._sweep_service_accounts})

    # Service accounts and keys.
    async def sa_create(operator, data):
        row = SimpleNamespace(
            id=len(w.service_accounts) + 100,
            tenant_id=1,
            name=data.name,
            resource_owner_user_id=data.resource_owner_user_id,
            deleted_at=None,
            created_by=operator.user_id,
        )
        w.service_accounts[row.id] = row
        return row

    async def sa_delete(operator, service_account_id):
        row = w.service_accounts[service_account_id]
        row.deleted_at = "now"
        for key in w.issued:
            if key["subject_id"] == service_account_id:
                key["revoked"] = True
        return row

    async def sa_list_page(*, keyword, page, page_size):
        rows = [r for r in w.service_accounts.values() if r.deleted_at is None and keyword in r.name]
        return rows, len(rows)

    async def issue(*, tenant_id, subject_kind, subject_id, request, created_by, audit_operator=None):
        w.issued.append(
            {
                "subject_kind": subject_kind,
                "subject_id": subject_id,
                "scopes": request.scopes,
                "expires_at": request.expires_at,
                "created_by": created_by,
                "revoked": False,
            }
        )
        return SimpleNamespace(plaintext="bsk_secret")

    monkeypatch.setattr(mod.ServiceAccountService, "create", sa_create)
    monkeypatch.setattr(mod.ServiceAccountService, "delete", sa_delete)
    monkeypatch.setattr(mod.ServiceAccountRepository, "list_page", sa_list_page)
    monkeypatch.setattr(mod.CredentialService, "issue", issue)

    async def run_get(run_id):
        return SimpleNamespace(id=run_id, run_no=RUN_NO)

    monkeypatch.setattr(SelfcheckRunDao, "aget", run_get)
    monkeypatch.setattr(Cleanup, "_entries", {})
    return w


def _bot(world) -> User:
    (bot,) = [u for u in world.users.values() if u.user_name == BOT_NAME]
    return bot


# --- AC-25: create once, then reuse; enabled during a run, disabled after it ---


async def test_first_run_creates_the_bot_with_a_random_unstored_password(world):
    user = await BotAccount.acquire(RUN_ID)

    bot = _bot(world)
    assert user.user_id == bot.user_id and user.user_name == BOT_NAME
    assert bot.system_purpose == "selfcheck"
    assert bot.external_id == BOT_NAME and bot.source == "local"
    assert bot.delete == 0
    # Only the hash is stored, and it is not the hash of a guessable value.
    assert re.fullmatch(r"[0-9a-f]{32}", bot.password)
    assert world.bindings[bot.user_id] == {DefaultRole}


async def test_acquired_bot_carries_a_web_session_reference(world):
    """Knowledge processing jobs refuse a web identity without one (KB-024 run 1)."""
    from bisheng.knowledge.application.processing_identity import _web_reference

    user = await BotAccount.acquire(RUN_ID)

    assert _web_reference(user._runtime_credential_reference, user)["kind"] == "web_session"


async def test_reference_carries_the_current_token_version_after_an_earlier_run(world):
    """Run 2 KB-024: release() of run 1 bumped token_version; a stale 0 made the worker answer 19000."""
    await BotAccount.acquire(RUN_ID)
    await BotAccount.release(RUN_ID)

    user = await BotAccount.acquire(RUN_ID + 1)

    assert _bot(world).token_version == 1
    assert user.token_version == 1
    assert user._runtime_credential_reference["token_version"] == 1


async def test_admin_identity_carries_a_reference_with_the_row_token_version(world):
    """Run 5 on 119: admin payloads had no reference, so deleting the admin's spaces failed with
    processing_web_origin_invalid. The admin there has token_version 1, not the default 0."""
    from bisheng.knowledge.application.processing_identity import _web_reference

    admin = world.add_user(user_name="admin", external_id="admin", source="local", token_version=1)

    user = await mod.web_identity(admin.user_id)

    assert user.token_version == 1
    assert _web_reference(user._runtime_credential_reference, user)["token_version"] == 1


async def test_two_creations_use_different_passwords(world):
    await BotAccount.acquire(RUN_ID)
    first = _bot(world).password
    world.users.clear()
    await BotAccount.acquire(RUN_ID + 1)
    assert _bot(world).password != first


async def test_later_runs_reuse_and_re_enable_the_same_account(world):
    first = await BotAccount.acquire(RUN_ID)
    await BotAccount.release(RUN_ID)
    assert _bot(world).delete == 1

    second = await BotAccount.acquire(RUN_ID + 1)

    assert second.user_id == first.user_id
    assert len(world.users) == 1
    assert _bot(world).delete == 0
    # Enabling goes through the same path as the admin "enable user" action.
    assert first.user_id in world.error_counter_cleared


async def test_release_disables_the_account_and_invalidates_its_tokens(world):
    user = await BotAccount.acquire(RUN_ID)

    retained = await BotAccount.release(RUN_ID)

    assert _bot(world).delete == 1
    assert world.jwt_invalidated == [user.user_id]
    # AC-29: the account cannot be deleted, so the report lists it.
    assert retained == [{"kind": "user", "ref": BOT_NAME, "reason": retained[0]["reason"]}]
    assert "停用" in retained[0]["reason"]


async def test_release_is_idempotent(world):
    await BotAccount.acquire(RUN_ID)
    await BotAccount.release(RUN_ID)
    await BotAccount.release(RUN_ID)
    assert _bot(world).delete == 1


# --- roles are granted on demand and revoked at release ---


async def test_granted_roles_are_revoked_at_release_and_the_default_role_stays(world):
    user = await BotAccount.acquire(RUN_ID)
    await BotAccount.grant_roles(RUN_ID, [OPERATOR_ROLE])
    assert world.bindings[user.user_id] == {DefaultRole, OPERATOR_ROLE}

    await BotAccount.release(RUN_ID)

    assert world.bindings[user.user_id] == {DefaultRole}
    assert ("replace", user.user_id, {OPERATOR_ROLE}, set()) in world.binding_calls


async def test_roles_left_by_a_crashed_run_are_revoked_at_the_next_acquire(world):
    user = await BotAccount.acquire(RUN_ID)
    await BotAccount.grant_roles(RUN_ID, [OPERATOR_ROLE])
    # The worker died: release never ran.

    await BotAccount.acquire(RUN_ID + 1)

    assert world.bindings[user.user_id] == {DefaultRole}


async def test_release_still_disables_when_role_revocation_fails(world):
    await BotAccount.acquire(RUN_ID)
    await BotAccount.grant_roles(RUN_ID, [OPERATOR_ROLE])
    world.fail_revoke = True

    retained = await BotAccount.release(RUN_ID)

    assert _bot(world).delete == 1
    kinds = [r["kind"] for r in retained]
    assert "role_binding" in kinds and "user" in kinds
    assert any("policy store offline" in r["reason"] for r in retained)


# --- AC-26: a real user named selfcheck_bot is never used or changed ---


async def test_real_user_with_the_same_name_is_left_alone(world):
    real = world.add_user(user_name=BOT_NAME, external_id="alice", source="local")
    before = real.model_copy()

    with pytest.raises(SelfcheckBotNameTakenError) as exc:
        await BotAccount.acquire(RUN_ID)
    assert exc.value.Code == 28203

    assert await BotAccount.release(RUN_ID) == []
    assert world.users[real.user_id] == before
    assert world.persisted == [] and world.jwt_invalidated == [] and world.binding_calls == []
    assert len(world.users) == 1


async def test_real_login_account_selfcheck_bot_is_left_alone(world):
    world.add_user(user_name="Bob", external_id=BOT_NAME, source="local")

    with pytest.raises(SelfcheckBotNameTakenError):
        await BotAccount.acquire(RUN_ID)
    assert world.persisted == [] and len(world.users) == 1


async def test_account_collision_at_creation_maps_to_28203(world, monkeypatch):
    async def collide(user, role_ids=None, group_ids=None):
        raise AccountAlreadyExistsError(field="external_id")

    monkeypatch.setattr(mod.AccountIdentityService, "acreate_local", collide)
    with pytest.raises(SelfcheckBotNameTakenError):
        await BotAccount.acquire(RUN_ID)


# --- decision 11 / AC-27: one service-account key per run, revoked at the end ---


async def test_service_key_is_issued_per_run_and_revoked_by_cleanup(world):
    user = await BotAccount.acquire(RUN_ID)

    plaintext = await BotAccount.issue_service_key(RUN_ID, user, ["workflow.invoke"])

    assert plaintext == "bsk_secret"
    (sa,) = world.service_accounts.values()
    assert sa.name == f"selfcheck_{RUN_NO}"
    assert sa.resource_owner_user_id == user.user_id
    (key,) = world.issued
    assert key["subject_kind"] == "service_account" and key["subject_id"] == sa.id
    assert key["scopes"] == ["workflow.invoke"]
    assert key["expires_at"] is not None  # bounded even if revocation never runs

    retained = await Cleanup.run(RUN_ID)

    assert key["revoked"] is True
    assert sa.deleted_at is not None
    # AC-29: service accounts can only be soft-deleted.
    assert retained == [{"kind": "service_account", "ref": sa.name, "reason": retained[0]["reason"]}]


async def test_sweep_removes_only_the_bots_leftover_selfcheck_service_accounts(world):
    user = await BotAccount.acquire(RUN_ID)
    await BotAccount.issue_service_key(RUN_ID, user, [])
    Cleanup._entries.clear()  # the run crashed before cleanup
    (leftover,) = world.service_accounts.values()
    real_named = SimpleNamespace(
        id=500, tenant_id=1, name="selfcheck_report", resource_owner_user_id=99, deleted_at=None
    )
    world.service_accounts[real_named.id] = real_named

    assert await Cleanup.sweep_stale() == []

    assert leftover.deleted_at is not None
    assert real_named.deleted_at is None


async def test_release_disables_the_bot_even_after_a_real_user_took_the_login_name(world):
    """A name clash found later must not leave the bot enabled; the real user stays untouched."""
    bot = await BotAccount.acquire(RUN_ID)
    real = world.add_user(user_name="Alice", external_id=BOT_NAME, source="local")
    before = real.model_copy()

    retained = await BotAccount.release(RUN_ID)

    assert world.users[bot.user_id].delete == 1
    assert world.users[real.user_id] == before
    assert [r["kind"] for r in retained] == ["user"]


# --- identities ---


async def test_web_identity_refuses_a_disabled_user(world):
    """Admin steps must fail when the starter is disabled during the run."""
    from bisheng.common.errcode.user import UserForbiddenError

    admin = world.add_user(user_name="admin", external_id="admin", source="local", delete=1)

    with pytest.raises(UserForbiddenError):
        await mod.web_identity(admin.user_id)


async def test_starter_identity_is_the_run_starter(world, monkeypatch):
    admin = world.add_user(user_name="admin", external_id="admin", source="local", token_version=3)

    async def run_get(run_id):
        return SimpleNamespace(id=run_id, run_no=RUN_NO, started_by=admin.user_id)

    monkeypatch.setattr(SelfcheckRunDao, "aget", run_get)

    user = await mod.starter_identity(RUN_ID)

    assert user.user_id == admin.user_id
    assert user._runtime_credential_reference["token_version"] == 3


async def test_bot_identity_of_a_disabled_bot_is_only_given_to_sweepers(world):
    await BotAccount.acquire(RUN_ID)
    await BotAccount.release(RUN_ID)

    assert await mod.bot_identity() is None
    swept = await mod.bot_identity(allow_disabled=True)
    assert swept.user_id == _bot(world).user_id
    # The reference carries the token_version release() bumped, like every other identity.
    assert swept._runtime_credential_reference["token_version"] == _bot(world).token_version == 1
    assert await mod.bot_user_id() == swept.user_id


async def test_no_bot_identity_before_the_first_run(world):
    assert await mod.bot_identity(allow_disabled=True) is None
    assert await mod.bot_user_id() is None
