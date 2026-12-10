"""The ``selfcheck_bot`` account that smoke checks run as (F001 decisions 7 and 11, AC-25/26/29).

All methods are async. Users cannot be hard-deleted, so the account is created once
and enabled/disabled per run (``delete`` 0/1, the same flag the admin "disable user"
action sets). Its password is random and only the hash is stored; nobody ever logs
in with it, so the password error limit (design §5 pitfall 4) is never exercised.
"""

import secrets
from datetime import UTC, datetime, timedelta

from loguru import logger

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.selfcheck import SelfcheckBotNameTakenError
from bisheng.common.errcode.user import AccountAlreadyExistsError
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.database.constants import DefaultRole
from bisheng.open_api.domain.models.api_credential import SUBJECT_KIND_SERVICE_ACCOUNT
from bisheng.open_api.domain.repositories.service_account_repository import ServiceAccountRepository
from bisheng.open_api.domain.schemas.credential import KeyIssueRequest
from bisheng.open_api.domain.schemas.service_account import ServiceAccountCreate
from bisheng.open_api.domain.services.credential_service import AuditOperator, CredentialService
from bisheng.open_api.domain.services.service_account_service import ServiceAccountService
from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, Retained
from bisheng.tenant.domain.services.user_tenant_sync_service import UserTenantSyncService
from bisheng.user.application.policy_bindings import (
    grant_policy_bindings,
    read_policy_subject,
    replace_policy_bindings,
)
from bisheng.user.domain.models.user import User, UserDao
from bisheng.user.domain.services.account_identity_service import AccountIdentityService
from bisheng.user.domain.services.user import UserService
from bisheng.utils import md5_hash

BOT_NAME = "selfcheck_bot"
PURPOSE = "selfcheck"
BINDING_REASON = "SELFCHECK_RUN"
# Safety net: a key whose revocation never ran still stops working.
KEY_TTL = timedelta(days=1)


async def _find_bot() -> User | None:
    """Return the self-check account, or raise 28203 if a real user holds the name (AC-26)."""
    rows = {u.user_id: u for u in await UserDao.aget_users_by_username(BOT_NAME)}
    rows.update({u.user_id: u for u in await UserDao.aget_login_candidates_by_account(BOT_NAME)})
    if any(u.system_purpose != PURPOSE for u in rows.values()):
        raise SelfcheckBotNameTakenError()
    return next(iter(rows.values()), None)


async def _create_bot() -> User:
    user = User(
        user_name=BOT_NAME,
        external_id=BOT_NAME,
        source="local",
        password=md5_hash(secrets.token_urlsafe(32)),
        system_purpose=PURPOSE,
    )
    try:
        user = await AccountIdentityService.acreate_local(user, role_ids=[], group_ids=[])
    except AccountAlreadyExistsError as exc:
        raise SelfcheckBotNameTakenError() from exc
    # Same steps as an admin creating a Root user (UserService.create_user).
    with tenant_execution_scope(1), strict_tenant_filter():
        home = await UserTenantSyncService.sync_user(user.user_id)
    await grant_policy_bindings(user.user_id, home.id, [DefaultRole], reason=BINDING_REASON)
    return user


async def _revoke_extra_roles(user_id: int) -> None:
    """Drop every role binding except the default one (temporary grants of this or a crashed run)."""
    subject = await read_policy_subject(user_id)
    extra = {row.role_id for row in subject.bindings} - {DefaultRole}
    if extra:
        await replace_policy_bindings(user_id, subject.home_tenant_id, extra, set(), reason=BINDING_REASON)


async def _set_enabled(user: User, enabled: bool) -> None:
    if user.delete == (0 if enabled else 1):
        return
    user.delete = 0 if enabled else 1
    await UserService.apersist_profile_update(user)
    if not enabled:
        await UserService.ainvalidate_jwt_after_account_disabled(user.user_id)


async def web_identity(user_id: int) -> UserPayload:
    """``user_id`` as a browser login sees it, with the web-session reference queued work checks.

    Knowledge-space deletion and processing jobs refuse a web identity without the reference
    (processing_web_origin_invalid) and compare its token_version with the user row. So read
    token_version from the row now: a payload built at run start goes stale when release()
    or an admin action bumps it. Use this for every identity that acts on knowledge spaces.
    """
    user = await UserDao.aget_user(user_id)
    payload = await UserPayload.init_login_user(user.user_id, user.user_name, token_version=user.token_version)
    # The same reference UserPayload.get_login_user attaches to a browser login.
    expires = datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=settings.cookie_conf.jwt_token_expire_time)
    payload._runtime_credential_reference = {
        "kind": "web_session",
        "user_id": payload.user_id,
        "tenant_id": payload.tenant_id,
        "token_version": payload.token_version,
        "expires_at": expires.isoformat(),
    }
    return payload


class BotAccount:
    @classmethod
    async def acquire(cls, run_id: int) -> UserPayload:
        """Create on first use, enable, reset roles. Raises SelfcheckBotNameTakenError (28203)."""
        user = await _find_bot() or await _create_bot()
        await _set_enabled(user, True)
        await UserService.clear_error_password_key(user.user_id)
        await _revoke_extra_roles(user.user_id)
        logger.info("[selfcheck run={}] {} enabled user_id={}", run_id, BOT_NAME, user.user_id)
        return await web_identity(user.user_id)

    @classmethod
    async def release(cls, run_id: int) -> list[Retained]:
        """Revoke temporary roles and disable the account. Idempotent; never raises."""
        try:
            user = await _find_bot()
        except SelfcheckBotNameTakenError:
            return []  # the name belongs to a real user; never touch it
        if user is None:
            return []
        retained: list[Retained] = []
        if user.delete == 0:
            # Bindings of a disabled user cannot be read, so revoke before disabling.
            try:
                await _revoke_extra_roles(user.user_id)
            except Exception as exc:
                logger.opt(exception=True).warning("[selfcheck run={}] role revoke failed", run_id)
                retained.append(Retained(kind="role_binding", ref=BOT_NAME, reason=f"临时角色收回失败: {exc}"))
        try:
            await _set_enabled(user, False)
            reason = "用户无法删除, 自检账号已停用, 下次自检时再启用"
        except Exception as exc:
            logger.opt(exception=True).error("[selfcheck run={}] disabling {} failed", run_id, BOT_NAME)
            reason = f"自检账号停用失败, 请在用户管理中手动停用: {exc}"
        retained.append(Retained(kind="user", ref=BOT_NAME, reason=reason))
        return retained

    @classmethod
    async def grant_roles(cls, run_id: int, role_ids: list[int]) -> None:
        """Grant roles for this run only; release (or the next acquire) revokes them."""
        user = await _find_bot()
        subject = await read_policy_subject(user.user_id)
        await grant_policy_bindings(user.user_id, subject.home_tenant_id, set(role_ids), reason=BINDING_REASON)
        logger.info("[selfcheck run={}] granted roles {} to {}", run_id, sorted(role_ids), BOT_NAME)

    @classmethod
    async def issue_service_key(cls, run_id: int, bot: UserPayload, scopes: list[str]) -> str:
        """Create service account ``selfcheck_<run_no>`` owned by the bot and return a plaintext key.

        The cleanup registered here revokes the key and soft-deletes the account at run end.
        """
        name = await Cleanup.prefix(run_id)
        account = await ServiceAccountService.create(
            bot,
            ServiceAccountCreate(name=name, description="F001 system self-check", resource_owner_user_id=bot.user_id),
        )

        async def remove() -> str:
            await ServiceAccountService.delete(bot, account.id)
            return "服务账号只能软删除, Key 已吊销"

        Cleanup.register(run_id, "service_account", name, remove)
        issued = await CredentialService.issue(
            tenant_id=account.tenant_id,
            subject_kind=SUBJECT_KIND_SERVICE_ACCOUNT,
            subject_id=account.id,
            request=KeyIssueRequest(name=name, scopes=scopes, expires_at=datetime.now() + KEY_TTL),
            created_by=bot.user_id,
            audit_operator=bot,
        )
        return issued.plaintext


async def _sweep_service_accounts() -> list[Retained]:
    """Soft-delete `selfcheck_` service accounts that the bot owns and an earlier run left behind."""
    try:
        bot = await _find_bot()
    except SelfcheckBotNameTakenError:
        return []
    if bot is None:
        return []
    # shortcut: one page of 100; a run creates one account, so leftovers stay far below it.
    rows, _ = await ServiceAccountRepository.list_page(keyword=PREFIX, page=1, page_size=100)
    for row in rows:
        if row.name.startswith(PREFIX) and row.resource_owner_user_id == bot.user_id:
            await ServiceAccountService.delete(AuditOperator(user_id=bot.user_id, tenant_id=row.tenant_id), row.id)
    return []


Cleanup.add_sweeper("service_account", _sweep_service_accounts)
