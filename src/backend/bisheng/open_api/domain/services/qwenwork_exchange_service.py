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
from sqlalchemy import case
from sqlmodel import select

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.open_api import (
    OpenApiAuthDependencyUnavailableError,
    OpenApiAuthError,
    QwenworkSsoAmbiguousAccountError,
    QwenworkSsoDisabledError,
    QwenworkSsoNoActiveTenantError,
    QwenworkSsoTokenInvalidError,
    QwenworkSsoUnavailableError,
    QwenworkSsoUserNotFoundError,
)
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id, set_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_api.domain.repositories.owner_repository import NaturalPersonRecord, OwnerRepository
from bisheng.open_api.domain.schemas.personal_token import PersonalTokenIssued
from bisheng.open_api.domain.services.personal_token_service import (
    PERSONAL_TOKEN_SCOPE,
    PERSONAL_TOKEN_WRITE_SCOPE,
    TOKEN_PURPOSE_QWENWORK,
    PersonalTokenService,
)
from bisheng.open_mcp import diagnostics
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
# The fifth case — the answer names more than one account — is a class of its
# own, so it can be told apart by type instead of by the wording of a
# message: rewording the message would otherwise stop the audit silently.
MSG_AMBIGUOUS_ACCOUNT = QwenworkSsoAmbiguousAccountError.Msg

# Refusals an operator has to see, and the reason code each is filed under.
# A decision about an account — this person is not here, this account has no
# active tenant, or the answer names more than one — is a fact about the
# deployment, so it is written down. A failure of the sign-in service is not:
# it repeats for every caller while the service is down, and one row per
# caller fills the table without telling the operator anything new. That one
# is in the log.
AUDIT_REASON_NO_ACCOUNT = "no_account"
AUDIT_REASON_NO_ACTIVE_TENANT = "no_active_tenant"
AUDIT_REASON_AMBIGUOUS_ACCOUNT = "ambiguous_account"


def _audited_refusal_reason(exc: BaseErrorCode) -> str | None:
    """The reason code to file a refusal under, or ``None`` to not audit it.

    An employee we do not have, an account without an active tenant, and an
    answer that names more than one account are decisions about the
    deployment: an operator has to see them, and they do not repeat
    themselves. A sign-in service that cannot be reached, or answers
    something we cannot read, does repeat itself — once per caller while it
    is down — so those stay in the log, where they are already written with
    their cause.

    The cases are told apart by the type of the error, not by its message:
    a message that gets reworded must not silently stop the audit.
    """

    if isinstance(exc, QwenworkSsoAmbiguousAccountError):
        return AUDIT_REASON_AMBIGUOUS_ACCOUNT
    # The subclass of "no account" comes first: it is a narrower case.
    if isinstance(exc, QwenworkSsoNoActiveTenantError):
        return AUDIT_REASON_NO_ACTIVE_TENANT
    if isinstance(exc, QwenworkSsoUserNotFoundError):
        return AUDIT_REASON_NO_ACCOUNT
    return None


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
    async def verify_sso_token(
        cls, token: str, *, use_cache: bool = True, strict_probe: bool = False
    ) -> tuple[str, ...]:
        """Ask the SSO who ``token`` belongs to; return the employee ids it offered.

        One SSO can expose the employee under more than one id — the account
        number the login flow reads and the directory id the org sync stores
        are not always the same value — so every configured field is collected.
        The ids are looked up together later: the answer as a whole has to name
        exactly one account here.
        """

        cls.ensure_enabled()
        # A legacy negative cache also includes IAM 403; it cannot establish
        # the narrow invalid/expired decision required by an auth-only probe.
        if strict_probe:
            use_cache = False
        token = (token or "").strip()
        if not token:
            raise QwenworkSsoTokenInvalidError()

        conf = cls._conf()
        key = _token_key(token)
        now = time.monotonic()
        cached = _identity_cache.get(key) if use_cache else None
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
            diagnostics.emit(
                "backend_iam",
                "unavailable",
                "iam_timeout" if isinstance(exc, httpx.TimeoutException) else "iam_transport_error",
            )
            logger.warning("qwenwork_sso userinfo unreachable: {}", type(exc).__name__)
            raise QwenworkSsoUnavailableError(msg=MSG_SSO_UNREACHABLE) from exc

        diagnostic_reason = {
            200: "iam_http_200",
            401: "iam_http_401",
            403: "iam_http_403",
            429: "iam_http_429",
            503: "iam_http_503",
        }.get(response.status_code, "iam_http_other")
        diagnostics.emit("backend_iam", "success" if response.is_success else "unavailable", diagnostic_reason)
        if response.status_code == 401 or (response.status_code == 403 and not strict_probe):
            if use_cache:
                cls._remember(key, now, None)
            raise QwenworkSsoTokenInvalidError()
        if not response.is_success:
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
        if use_cache:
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
    async def resolve_employee(
        cls, token: str, *, managed_mcp: bool = False, strict_probe: bool = False
    ) -> QwenworkEmployee:
        """The employee the token belongs to, or a refusal.

        Every id the answer offers is looked up, and the result has to name
        exactly one account: an answer naming two is refused rather than
        resolved by guessing. The tenant check applies to that one account —
        it is not a filter that lets another candidate take the place of an
        account without an active tenant, because that would hand the token
        of one person to another.
        """

        if strict_probe:
            candidates = await cls.verify_sso_token(token, use_cache=False, strict_probe=True)
        else:
            candidates = await cls.verify_sso_token(token, use_cache=not managed_mcp)
        accounts = await cls._accounts_by_external_id(candidates, include_deleted=managed_mcp)
        matched: dict[int, User] = {}
        for index in range(len(candidates)):
            users = accounts.get(index, [])
            if len(users) > 1:
                logger.warning("qwenwork_sso ambiguous candidate count={}", len(users))
                raise QwenworkSsoAmbiguousAccountError()
            for user in users:
                matched[int(user.user_id)] = user
        if len(matched) > 1:
            logger.warning("qwenwork_sso ambiguous account count={}", len(matched))
            raise QwenworkSsoAmbiguousAccountError()
        if not matched:
            logger.warning("qwenwork_sso no matching account")
            raise QwenworkSsoUserNotFoundError()
        user = next(iter(matched.values()))
        if user.delete != 0:
            raise QwenworkSsoUserNotFoundError()
        holder = await OwnerRepository.get_active_natural_person(int(user.user_id))
        if holder is None:
            # The account exists but belongs to no active tenant of ours:
            # not an employee we can sign in.
            logger.warning("qwenwork_sso account has no active tenant binding")
            # Its own class, so the audit files this apart from "no such
            # employee": the two are fixed in different places.
            raise QwenworkSsoNoActiveTenantError()
        # The employee is active in one tenant at a time (``uk_user_active``
        # keeps one ``is_active`` row per user), so this is the tenant a
        # password login would pick too. There is no choice to make here.
        return QwenworkEmployee(user=user, holder=holder)

    @classmethod
    def _candidate_statement(cls, external_ids: tuple[str, ...]):
        """The query that asks the database which rows an id names.

        One marker per candidate, and the comparison stays on the column:
        which rows an id names is the database's call — its collation
        decides case, accents, trailing spaces — not Python's.

        Kept apart from the query so a case can pin the shape of the
        statement: the comparison must not drift back into a Python rule.
        """

        conf = cls._conf()
        marks = [
            case((User.external_id == external_id, 1), else_=0).label(f"match_{index}")
            for index, external_id in enumerate(external_ids)
        ]
        statement = select(User, *marks).where(User.external_id.in_(list(external_ids)))
        if conf.user_source:
            statement = statement.where(User.source == conf.user_source)
        return statement

    @classmethod
    async def _accounts_by_external_id(
        cls, external_ids: tuple[str, ...], *, include_deleted: bool = False
    ) -> dict[int, list[User]]:
        """The accounts the given ids name, in one query, grouped by id.

        Which rows an id names is the database's call, not Python's. The
        comparison stays on the column, so it follows the column's collation
        — case, accents, trailing spaces — instead of a Python rule that only
        approximates it; two rules that disagree would file a pair the
        database calls equal under two groups, and the exchange would pick
        one of the two instead of refusing.

        Every returned row is marked with the ids it matched, so the grouping
        below is the database's answer, not a second opinion about it.
        """

        if not external_ids:
            return {}
        statement = cls._candidate_statement(external_ids)
        # For managed MCP a deleted match must still count towards ambiguity.
        if not include_deleted:
            statement = statement.where(User.delete == 0)
        with bypass_tenant_filter():
            async with get_async_db_session() as session:
                rows = list((await session.exec(statement)).all())
        accounts: dict[int, list[User]] = {}
        for row in rows:
            user = row[0]
            for index, mark in enumerate(row[1:]):
                if mark:
                    accounts.setdefault(index, []).append(user)
        return accounts

    @classmethod
    async def audit_refusal(cls, exc: BaseErrorCode, *, ip_address: str | None = None) -> None:
        """Record a refusal where an operator can find it.

        The exchange answers with HTTP 200 and a business code — the
        platform's v1 contract — so a refusal never shows up in an HTTP
        status. This row carries the code and the reason instead; no employee
        id and no token.

        Only the refusals that are a fact about the deployment are written
        down; a sign-in service that is down is not one of them (see
        ``_audited_refusal_reason``).
        """

        reason_code = _audited_refusal_reason(exc)
        if reason_code is None:
            return
        try:
            # Filed under the root tenant: a refusal often has no tenant to
            # file it under (the employee may not be here at all), and
            # guessing one would show it to the wrong tenant admin. The
            # consequence, to be told to the operator: a tenant admin sees
            # the successful exchanges of their own people and not the
            # refusals — refusals are for the global super admin.
            await AuditLogDao.ainsert_v2(
                tenant_id=ROOT_TENANT_ID,
                operator_id=0,
                operator_tenant_id=ROOT_TENANT_ID,
                action="open_api.qwenwork.exchange_refused",
                target_type="user",
                reason=exc.message,
                ip_address=ip_address,
                metadata={"code": exc.code, "reason_code": reason_code},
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
    async def validate_mcp(cls, token: str | None, *, strict_probe: bool = False) -> OpenApiPrincipal:
        """Authenticate just this MCP request, without creating or rotating a PAT."""
        from bisheng.common.errcode.tenant import TenantDisabledError

        conf = cls._conf()
        if not conf.mcp_enabled or not conf.user_source.strip() or not conf.userinfo_url.startswith("https://"):
            raise QwenworkSsoDisabledError()
        if not token:
            raise QwenworkSsoTokenInvalidError()
        try:
            from bisheng.open_api.domain.services.credential_validator import assert_tenant_active

            if strict_probe:
                employee = await cls.resolve_employee(token, managed_mcp=True, strict_probe=True)
            else:
                employee = await cls.resolve_employee(token, managed_mcp=True)
            await cls._ensure_tenant_active(employee)
            await assert_tenant_active(employee.tenant_id)
        except TenantDisabledError:
            raise QwenworkSsoNoActiveTenantError() from None
        except OpenApiAuthError:
            raise
        except Exception as exc:
            logger.warning("qwenwork_sso MCP authentication dependency failed: {}", type(exc).__name__)
            raise OpenApiAuthDependencyUnavailableError() from None

        holder = employee.holder
        return OpenApiPrincipal(
            credential_id=0,  # No persisted API credential; issued credential IDs are positive.
            actor_kind="natural_person",
            actor_id=holder.user_id,
            actor_name=holder.user_name,
            tenant_id=holder.tenant_id,
            resource_owner_user_id=holder.user_id,
            scopes=frozenset({PERSONAL_TOKEN_SCOPE, PERSONAL_TOKEN_WRITE_SCOPE}),
            authorization_subject_type="user",
            authorization_subject_id=holder.user_id,
            effective_user_id=holder.user_id,
        )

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
        try:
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
        except Exception as exc:
            # The credential is already issued at this point: an audit that
            # cannot be written must not turn a working sign-in into an
            # error the caller would retry.
            logger.warning("qwenwork_sso exchange audit failed: {}", type(exc).__name__)


def clear_identity_cache() -> None:
    """Drop cached userinfo answers (tests, and after a config change)."""

    global _config_logged
    _identity_cache.clear()
    # The configuration may have changed along with the cache: say it again.
    _config_logged = False
