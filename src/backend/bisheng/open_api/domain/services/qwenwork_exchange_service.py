"""Seamless sign-in from Qwen Office (千问办公): SSO token in, our credential out.

Qwen Office keeps the access token the enterprise SSO issued when the employee
logged in, and passes it on two ways: to embedded web pages through jsBridge
``auth.getToken``, and to the agent runtime as the environment variable
``QWENWORK_SSO_TOKEN``. Both land here.

We never trust an identity the caller *states*. The token is sent back to the
SSO's userinfo endpoint; only the ids the SSO answers with are used, and they
are matched against the external id the org sync already stored. The SSO may
offer the employee under more than one id, so several fields can be
configured — but the answer as a whole has to name exactly one account here,
or it is refused rather than resolved by guessing. Nothing is created or
updated on the way — an employee unknown here is refused, not provisioned.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import httpx
from loguru import logger
from sqlmodel import select

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.open_api import (
    QwenworkSsoDisabledError,
    QwenworkSsoTokenInvalidError,
    QwenworkSsoUnavailableError,
    QwenworkSsoUserNotFoundError,
)
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id, set_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.open_api.domain.repositories.owner_repository import NaturalPersonRecord, OwnerRepository
from bisheng.open_api.domain.schemas.personal_token import PersonalTokenIssued
from bisheng.open_api.domain.services.personal_token_service import TOKEN_PURPOSE_QWENWORK, PersonalTokenService
from bisheng.user.domain.models.user import User, UserDao

GRANT_PAT = "pat"
GRANT_SESSION = "session"

# Why an exchange was refused. The message reaches the caller — the employee
# reads it — and lands in the refusal audit, so it names the cause without
# ever naming an employee id.
MSG_SSO_UNREACHABLE = "The unified sign-in service could not be reached"
MSG_SSO_ERROR_ANSWER = "The unified sign-in service answered with an error"
MSG_SSO_UNREADABLE = "The unified sign-in service answered something we cannot read"
MSG_NO_USABLE_ID = "The unified sign-in answer carries no employee id we can look up"
MSG_AMBIGUOUS_ACCOUNT = "The unified sign-in answer names more than one account here"

# Refusals an operator has to see. A token the SSO does not know is not one
# of them: that is a caller with a stale session, and it must not be able to
# fill the audit table.
_AUDITED_REFUSALS = frozenset(
    {
        QwenworkSsoUserNotFoundError.Code,
        QwenworkSsoUnavailableError.Code,
    }
)

# userinfo answers reused for the same token, keyed by its SHA-256 — the token
# itself is never kept. Per process: a miss only costs one extra SSO call.
# A rejected token is cached too (value ``None``), and so is an answer without a
# usable id (value ``()``), so neither replaying one garbage bearer nor a
# misconfigured field turns this endpoint into a load generator against the SSO.
# Otherwise the cached value is the list of employee ids the answer offered, in
# the order the configured fields name them; no other attribute of the answer
# is kept.
_identity_cache: dict[str, tuple[float, tuple[str, ...] | None]] = {}
_IDENTITY_CACHE_MAX = 10_000

# The effective configuration is said once per process: which ids are read and
# which source they are looked up in. A mismatch between the two is the most
# common reason an exchange finds nobody.
_config_logged = False


@dataclass(frozen=True)
class QwenworkEmployee:
    user: User
    holder: NaturalPersonRecord

    @property
    def tenant_id(self) -> int:
        return self.holder.tenant_id


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _id_key(value: str) -> str:
    """The key employee ids are grouped by.

    MySQL compares them case-insensitively and ignores trailing spaces, so the
    grouping here has to use the same rule: an id the database calls equal to
    another must land in one group. Two groups for one id would let the
    exchange pick one of two rows the database itself considers the same
    employee.
    """

    return value.rstrip().lower()


def _pick(payload: Any, dotted: str) -> Any:
    """Walk ``a.b.c`` through nested dicts; ``None`` when any step is missing."""

    value = payload
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


class QwenworkExchangeService:
    @staticmethod
    def _conf():
        return settings.open_api.qwenwork_sso

    @staticmethod
    def _http_client(timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout)

    @classmethod
    def ensure_enabled(cls) -> None:
        conf = cls._conf()
        if not conf.enabled or not conf.userinfo_url:
            raise QwenworkSsoDisabledError()
        cls._log_effective_config(conf)

    @classmethod
    def _log_effective_config(cls, conf) -> None:
        """Say once which ids are read and which source they are looked up in."""

        global _config_logged
        if _config_logged:
            return
        _config_logged = True
        logger.info(
            "qwenwork_sso reads ids from '{}' in source '{}'",
            conf.user_id_field,
            conf.user_source or "(any)",
        )

    @classmethod
    async def verify_sso_token(cls, token: str) -> tuple[str, ...]:
        """Ask the SSO who ``token`` belongs to; return the employee ids it offered.

        One SSO can expose the employee under more than one id — the account
        number the login flow reads and the directory id the org sync stores
        are not always the same value — so every configured field is collected.
        The ids are looked up together later: the answer as a whole has to name
        exactly one account here.
        """

        cls.ensure_enabled()
        token = (token or "").strip()
        if not token:
            raise QwenworkSsoTokenInvalidError()

        conf = cls._conf()
        key = _token_key(token)
        now = time.monotonic()
        cached = _identity_cache.get(key)
        if cached is not None and cached[0] > now:
            if cached[1] is None:
                raise QwenworkSsoTokenInvalidError()
            if not cached[1]:
                # The answer was cached without a usable id: the configured
                # field does not match what this SSO answers.
                raise QwenworkSsoUnavailableError()
            return cached[1]

        try:
            async with cls._http_client(conf.timeout_seconds) as client:
                response = await client.get(
                    conf.userinfo_url,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            logger.warning("qwenwork_sso userinfo unreachable: {}", type(exc).__name__)
            raise QwenworkSsoUnavailableError(msg=MSG_SSO_UNREACHABLE) from exc

        if response.status_code in (401, 403):
            cls._remember(key, now, None)
            raise QwenworkSsoTokenInvalidError()
        if response.status_code >= 400:
            logger.warning("qwenwork_sso userinfo answered HTTP {}", response.status_code)
            raise QwenworkSsoUnavailableError(msg=MSG_SSO_ERROR_ANSWER)
        try:
            payload = response.json()
        except ValueError as exc:
            logger.warning("qwenwork_sso userinfo answered non-JSON")
            raise QwenworkSsoUnavailableError(msg=MSG_SSO_UNREADABLE) from exc

        candidates = cls._candidate_ids(payload)
        # The answer is cached before it is judged: a configured field that does
        # not match what the SSO answers must not turn this endpoint into a
        # load generator against the SSO.
        cls._remember(key, now, candidates)
        if not candidates:
            # A configuration mismatch, not the caller's fault: name the fields
            # so an operator can fix it, never the payload.
            logger.warning(
                "qwenwork_sso userinfo has no usable id in '{}'",
                conf.user_id_field,
            )
            raise QwenworkSsoUnavailableError(msg=MSG_NO_USABLE_ID)

        return candidates

    @classmethod
    def _candidate_ids(cls, payload: Any) -> tuple[str, ...]:
        """The employee ids the userinfo offers, in the configured field order."""

        found: list[str] = []
        for path in cls._conf().candidate_fields:
            raw = _pick(payload, path)
            if isinstance(raw, bool) or not isinstance(raw, str | int):
                continue
            value = str(raw).strip()
            if value and value not in found:
                found.append(value)
        return tuple(found)

    @classmethod
    def _remember(cls, key: str, now: float, external_ids: tuple[str, ...] | None) -> None:
        seconds = cls._conf().cache_seconds
        if seconds <= 0:
            return
        if len(_identity_cache) >= _IDENTITY_CACHE_MAX:
            # Drop the oldest entries rather than the whole cache: a flood of
            # garbage tokens must not push every real token back to the SSO.
            for stale in list(_identity_cache)[: _IDENTITY_CACHE_MAX // 2]:
                _identity_cache.pop(stale, None)
        _identity_cache[key] = (now + seconds, external_ids)

    @classmethod
    async def resolve_employee(cls, token: str) -> QwenworkEmployee:
        """The employee the token belongs to, or a refusal.

        Every id the answer offers is looked up, and the result has to name
        exactly one account: an answer naming two is refused rather than
        resolved by guessing. The tenant check applies to that one account —
        it is not a filter that lets another candidate take the place of an
        account without an active tenant, because that would hand the token
        of one person to another.
        """

        candidates = await cls.verify_sso_token(token)
        accounts = await cls._accounts_by_external_id(candidates)
        matched: dict[int, User] = {}
        for external_id in candidates:
            users = accounts.get(_id_key(external_id), [])
            if len(users) > 1:
                # (source, external_id) is unique; without a source filter two
                # rows can match, and guessing between two people is not an option.
                logger.warning(
                    "qwenwork_sso id '{}' matches {} accounts here — one employee must have one row",
                    external_id,
                    len(users),
                )
                raise QwenworkSsoUnavailableError(msg=MSG_AMBIGUOUS_ACCOUNT)
            for user in users:
                # Two candidates naming the same account are one account.
                matched[int(user.user_id)] = user
        if len(matched) > 1:
            # The answer names two accounts: either two people, or one employee
            # the two syncs wrote twice. The deployment has to say which id is
            # the employee's — the exchange does not choose. The ids are named
            # here so an operator can see which rows collide; they never leave
            # the server.
            logger.warning(
                "qwenwork_sso userinfo names {} accounts here (ids {})",
                len(matched),
                ", ".join(sorted({str(user.external_id) for user in matched.values()})),
            )
            raise QwenworkSsoUnavailableError(msg=MSG_AMBIGUOUS_ACCOUNT)
        if not matched:
            # Not a caller's fault: the answer named ids we do not know, or
            # ids from a value domain our sync did not write. Both point at
            # the configuration, so the ids are named for the operator.
            logger.warning(
                "qwenwork_sso userinfo names no account of ours (ids {}, source '{}')",
                ", ".join(candidates),
                cls._conf().user_source or "(any)",
            )
            raise QwenworkSsoUserNotFoundError()
        user = next(iter(matched.values()))
        holder = await OwnerRepository.get_active_natural_person(int(user.user_id))
        if holder is None:
            # The account exists but belongs to no active tenant of ours:
            # not an employee we can sign in.
            logger.warning("qwenwork_sso account {} has no active tenant binding", user.user_id)
            raise QwenworkSsoUserNotFoundError()
        # The employee is active in one tenant at a time (``uk_user_active``
        # keeps one ``is_active`` row per user), so this is the tenant a
        # password login would pick too. There is no choice to make here.
        return QwenworkEmployee(user=user, holder=holder)

    @classmethod
    async def _accounts_by_external_id(cls, external_ids: tuple[str, ...]) -> dict[str, list[User]]:
        """The accounts the given ids name, in one query."""

        if not external_ids:
            return {}
        conf = cls._conf()
        with bypass_tenant_filter():
            async with get_async_db_session() as session:
                statement = select(User).where(
                    User.external_id.in_(list(external_ids)),
                    User.delete == 0,
                )
                if conf.user_source:
                    statement = statement.where(User.source == conf.user_source)
                rows = list((await session.exec(statement)).all())
        return cls._group_accounts(rows)

    @staticmethod
    def _group_accounts(rows: list[User]) -> dict[str, list[User]]:
        """Group the rows the query returned by the id the database compares.

        The database matched these rows for the ids we asked about, so the
        grouping has to use the same comparison — otherwise an id the
        database calls equal to two rows would be filed under two groups,
        and the exchange would pick one of the two instead of refusing.
        """

        accounts: dict[str, list[User]] = {}
        for user in rows:
            external_id = user.external_id
            if external_id is None or not str(external_id).strip():
                # A row without an external id names nobody; it must not end
                # up under the key of an id the SSO could answer with.
                continue
            accounts.setdefault(_id_key(str(external_id)), []).append(user)
        return accounts

    @classmethod
    async def audit_refusal(cls, exc: BaseErrorCode, *, ip_address: str | None = None) -> None:
        """Record a refusal where an operator can find it.

        The exchange answers with HTTP 200 and a business code — the
        platform's v1 contract — so a refusal never shows up in an HTTP
        status. This row carries the code and the reason instead; no employee
        id and no token.
        """

        if exc.code not in _AUDITED_REFUSALS:
            return
        try:
            await AuditLogDao.ainsert_v2(
                tenant_id=ROOT_TENANT_ID,
                operator_id=0,
                operator_tenant_id=ROOT_TENANT_ID,
                action="open_api.qwenwork.exchange_refused",
                target_type="user",
                reason=exc.message,
                ip_address=ip_address,
                metadata={"code": exc.code},
            )
        except Exception as audit_exc:  # a refusal must not fail twice
            logger.warning("qwenwork_sso refusal audit failed: {}", type(audit_exc).__name__)

    @staticmethod
    async def _ensure_tenant_active(employee: QwenworkEmployee) -> None:
        """Same gate a password login applies: no credential for a disabled tenant."""

        if not settings.multi_tenant.enabled or employee.tenant_id <= 0:
            return
        from bisheng.common.errcode.tenant import TenantDisabledError
        from bisheng.database.models.tenant import TenantDao

        with bypass_tenant_filter():
            tenant = await TenantDao.aget_by_id(employee.tenant_id)
        if not tenant or tenant.status != "active":
            raise TenantDisabledError()

    @classmethod
    async def exchange_pat(cls, token: str, *, ip_address: str | None = None) -> PersonalTokenIssued:
        """A short-lived read-only token in the employee's ``qwenwork`` slot.

        Each exchange replaces the previous one in that slot only; the
        self-signed and MCP connector tokens are left alone.
        """

        employee = await cls.resolve_employee(token)
        await cls._ensure_tenant_active(employee)
        operator = SimpleNamespace(
            user_id=int(employee.user.user_id),
            user_name=employee.user.user_name,
            tenant_id=employee.tenant_id,
        )
        reset = set_current_tenant_id(employee.tenant_id)
        try:
            issued = await PersonalTokenService.issue(
                tenant_id=employee.tenant_id,
                user_id=operator.user_id,
                operator=operator,
                purpose=TOKEN_PURPOSE_QWENWORK,
                max_ttl=timedelta(hours=cls._conf().pat_ttl_hours),
            )
            await cls._audit(employee, GRANT_PAT, credential_id=issued.id, ip_address=ip_address)
        finally:
            current_tenant_id.reset(reset)
        return issued

    @classmethod
    async def exchange_session(cls, token: str, *, ip_address: str | None = None) -> tuple[QwenworkEmployee, str, int]:
        """A short web session (JWT) for the employee, behind a password login's gates.

        Returns the employee, the JWT and its lifetime in seconds; the endpoint
        sets the cookie. The lifetime is ``session_ttl_minutes``, not the
        platform's day-long default: nothing ties this session to the SSO
        token's own expiry, so it is kept short and the embedded page renews it.
        """

        if not cls._conf().allow_session:
            raise QwenworkSsoDisabledError(msg="Qwen Office sign-in may only issue read-only tokens")
        employee = await cls.resolve_employee(token)

        from bisheng.common.errcode.user import UserNoRoleForLoginError, UserNoWebMenuForLoginError
        from bisheng.user.domain.services.auth import AuthJwt, LoginUser
        from bisheng.user.domain.services.user import UserService

        # Same gates as a password login: an account with no usable menu must
        # not get a session just because it arrived through Qwen Office.
        guard = await UserService._reject_login_if_user_has_no_usable_access(employee.user)
        if guard is not None:
            if guard.status_code == UserNoRoleForLoginError.Code:
                raise UserNoRoleForLoginError()
            raise UserNoWebMenuForLoginError()

        await cls._ensure_tenant_active(employee)

        lifetime = cls._conf().session_ttl_minutes * 60
        token_version = await UserDao.aget_token_version(int(employee.user.user_id))
        access_token = LoginUser.create_access_token(
            employee.user,
            AuthJwt(),
            tenant_id=employee.tenant_id,
            token_version=token_version,
            expires_in=lifetime,
        )
        reset = set_current_tenant_id(employee.tenant_id)
        try:
            await cls._audit(employee, GRANT_SESSION, ip_address=ip_address)
            await cls._audit_login(employee, token_version, ip_address)
        finally:
            current_tenant_id.reset(reset)
        return employee, access_token, lifetime

    @staticmethod
    async def _audit_login(employee: QwenworkEmployee, token_version: int, ip_address: str | None) -> None:
        """Also record it where every other web sign-in is recorded."""

        try:
            from bisheng.api.services.audit_log import AuditLogService
            from bisheng.user.domain.services.auth import LoginUser

            login_user = await LoginUser.init_login_user(
                int(employee.user.user_id),
                employee.user.user_name,
                tenant_id=employee.tenant_id,
                token_version=token_version,
            )
            AuditLogService.user_login(login_user, ip_address or "")
        except Exception as exc:  # the dedicated exchange audit has already landed
            logger.warning("qwenwork_sso login audit failed: {}", type(exc).__name__)

    @staticmethod
    async def _audit(
        employee: QwenworkEmployee,
        grant: str,
        *,
        credential_id: int | None = None,
        ip_address: str | None = None,
    ) -> None:
        await AuditLogDao.ainsert_v2(
            tenant_id=employee.tenant_id,
            operator_id=int(employee.user.user_id),
            operator_tenant_id=employee.tenant_id,
            action="open_api.qwenwork.exchange",
            target_type="user",
            target_id=str(employee.user.user_id),
            object_name=employee.user.user_name,
            ip_address=ip_address,
            metadata={"grant": grant, "credential_id": credential_id},
        )


def clear_identity_cache() -> None:
    """Drop cached userinfo answers (tests, and after a config change)."""

    global _config_logged
    _identity_cache.clear()
    # The configuration may have changed along with the cache: say it again.
    _config_logged = False
