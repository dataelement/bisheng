"""Tenant-scoped privacy settings and the lifecycle of an active model turn."""

import asyncio
import functools
import hashlib
import inspect
import os
import secrets
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from datetime import date
from threading import Lock
from time import monotonic
from typing import Literal

import regex
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import SQLAlchemyError

from bisheng.commercial_license.domain.mappers import compute_display_state
from bisheng.commercial_license.domain.models.license_info import LicenseInfo
from bisheng.commercial_license.domain.repositories.license_info_repository import LicenseInfoRepository
from bisheng.common.errcode.llm import PrivacyRedactionUnavailableError
from bisheng.core.config.secret_crypto import get_keyring
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.llm.domain.models.tenant_system_model_config import TenantSystemModelConfigDao
from bisheng.llm.domain.services.privacy_patterns import BUILTINS, secret_value, valid_email
from bisheng.llm.domain.services.privacy_redaction import (
    RedactionAction,
    RedactionRule,
    TurnRedaction,
    exemption_digest,
)

SETTINGS_KEY = "privacy_redaction"
SKIP_SETTING = "skip_privacy_redaction"


def _valid_bank_card(value: str) -> bool:
    value = value.replace(" ", "").replace("-", "")
    total = 0
    for index, digit in enumerate(reversed(value)):
        product = int(digit) * (2 if index % 2 else 1)
        total += product if product < 10 else product - 9
    return total % 10 == 0


def _valid_id_card(value: str) -> bool:
    try:
        date(int(value[6:10]), int(value[10:12]), int(value[12:14]))
    except ValueError:
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    checksum = sum(int(digit) * weight for digit, weight in zip(value[:17], weights, strict=True))
    return "10X98765432"[checksum % 11] == value[-1].upper()


_VALIDATORS = {
    "EMAIL": valid_email,
    **dict.fromkeys(("TOKEN", "PASSWORD", "API_KEY", "PRIVATE_KEY"), secret_value),
    "BANK_CARD": _valid_bank_card,
    "ID_CARD": _valid_id_card,
}


class RuleSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(pattern=r"^[A-Z0-9_]{1,27}$")
    expression: str = Field(min_length=1, max_length=1024)
    mode: Literal["regex", "keyword"] = "regex"
    action: RedactionAction = RedactionAction.MASK
    enabled: bool = True

    def compile(self) -> RedactionRule:
        expression = regex.escape(self.expression) if self.mode == "keyword" else self.expression
        try:
            return RedactionRule.compile(self.kind, expression, self.action)
        except regex.error:
            raise ValueError("Invalid privacy rule expression") from None


class BuiltinSetting(BaseModel):
    action: RedactionAction = RedactionAction.MASK
    enabled: bool = True


class PrivacySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    builtin: dict[str, BuiltinSetting] = Field(
        default_factory=lambda: {kind: BuiltinSetting(enabled=kind != "PHONE") for kind in BUILTINS}
    )
    custom: list[RuleSetting] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_rules(self):
        if not self.builtin.keys() <= BUILTINS.keys():
            raise ValueError("Unknown built-in privacy rule")
        names = set(BUILTINS)
        for rule in self.custom:
            if rule.kind in names:
                raise ValueError("Privacy rule types must be unique")
            names.add(rule.kind)
            rule.compile()
        return self

    def compile(self) -> tuple[RedactionRule, ...]:
        builtins = (
            RedactionRule.compile(kind, BUILTINS[kind], option.action, validate=_VALIDATORS.get(kind))
            for kind, option in self.builtin.items()
            if option.enabled
        )
        return (*builtins, *(rule.compile() for rule in self.custom if rule.enabled))


class StoredPrivacySettings(BaseModel):
    rules: PrivacySettings
    version: int = 1
    encrypted_key: str
    exemptions: dict[str, str] = Field(default_factory=dict)


@dataclass
class TurnScope:
    scene: str
    tenant_id: int | None = None
    loaded: bool = False
    state: TurnRedaction | None = None
    chat_id: str | None = None
    question_id: int | None = None
    question_text: str | None = None
    gateway_license: Future[LicenseInfo | None] | None = None


_active_turn: ContextVar[TurnScope | None] = ContextVar("privacy_redaction_turn", default=None)


def identify_privacy_question(chat_id: str, question_id: int | None, text: str) -> None:
    scope = _active_turn.get()
    if scope is not None and chat_id:
        scope.chat_id, scope.question_id, scope.question_text = chat_id, question_id, text


def privacy_turn(scene: str):
    def decorate(fn):
        if inspect.isasyncgenfunction(fn):

            @functools.wraps(fn)
            async def stream(*args, **kwargs):
                if _active_turn.get() is not None:
                    async for value in fn(*args, **kwargs):
                        yield value
                    return
                scope = TurnScope(scene)
                source = fn(*args, **kwargs)
                try:
                    while True:
                        token = _active_turn.set(scope)
                        try:
                            value = await anext(source)
                        except StopAsyncIteration:
                            return
                        finally:
                            _active_turn.reset(token)
                        yield value
                finally:
                    token = _active_turn.set(scope)
                    try:
                        await source.aclose()
                    finally:
                        _active_turn.reset(token)

            return stream

        if not inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            def sync_run(*args, **kwargs):
                if _active_turn.get() is not None:
                    return fn(*args, **kwargs)
                token = _active_turn.set(TurnScope(scene))
                try:
                    return fn(*args, **kwargs)
                finally:
                    _active_turn.reset(token)

            return sync_run

        @functools.wraps(fn)
        async def run(*args, **kwargs):
            if _active_turn.get() is not None:
                return await fn(*args, **kwargs)
            token = _active_turn.set(TurnScope(scene))
            try:
                return await fn(*args, **kwargs)
            finally:
                _active_turn.reset(token)

        return run

    return decorate


def is_pro() -> bool:
    return os.getenv("BISHENG_PRO") == "true"


async def read_settings(tenant_id: int) -> StoredPrivacySettings | None:
    row = await TenantSystemModelConfigDao.aget(tenant_id, SETTINGS_KEY)
    return StoredPrivacySettings.model_validate_json(row.value) if row and row.value else None


async def save_settings(tenant_id: int, rules: PrivacySettings, add_exemptions=(), remove_exemptions=()) -> None:
    stored = await read_settings(tenant_id)
    key = stored.encrypted_key if stored else get_keyring().encrypt(secrets.token_hex(32)).decode("ascii")
    exemptions = dict(stored.exemptions) if stored else {}
    for digest in remove_exemptions:
        exemptions.pop(digest, None)
    if add_exemptions:
        raw_key = bytes.fromhex(get_keyring().decrypt(key))
        for value in add_exemptions:
            exemptions[exemption_digest(raw_key, value)] = value
    await TenantSystemModelConfigDao.aupsert(
        tenant_id,
        SETTINGS_KEY,
        StoredPrivacySettings(
            rules=rules, encrypted_key=key, exemptions=exemptions, version=stored.version + 1 if stored else 1
        ).model_dump_json(),
    )


def _load_state(scope: TurnScope, tenant_id: int, data: StoredPrivacySettings | None):
    if data and data.rules.enabled:
        scope.state = TurnRedaction(
            bytes.fromhex(get_keyring().decrypt(data.encrypted_key)), data.rules.compile(), frozenset(data.exemptions)
        )
    scope.tenant_id = tenant_id
    scope.loaded = True
    return scope.state


def _scope(server) -> tuple[int, TurnScope] | None:
    if not is_pro() or server is None or (server.config or {}).get(SKIP_SETTING) is True:
        return None
    tenant_id = get_current_tenant_id()
    if tenant_id is None:
        raise PrivacyRedactionUnavailableError()
    scope = _active_turn.get() or TurnScope("model")
    if scope.loaded and tenant_id != scope.tenant_id:
        raise PrivacyRedactionUnavailableError()
    return tenant_id, scope


def _fingerprint(tenant_id, data):
    # Persist only a digest of the active policy, never the turn's values.
    value = data.model_dump_json() if data else "disabled"
    return hashlib.sha256(f"{tenant_id}:{value}".encode()).hexdigest()


def _pin(scope, tenant_id, data, previous, resume, deadline):
    check_deadline(deadline)
    fingerprint = _fingerprint(tenant_id, data)
    if resume and previous != fingerprint:
        raise PrivacyRedactionUnavailableError()
    _load_state(scope, tenant_id, data)
    check_deadline(deadline)
    return fingerprint


def check_deadline(deadline):
    if monotonic() >= deadline:
        raise PrivacyRedactionUnavailableError()


_policy_reads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="privacy-policy")


def _sync_settings(tenant_id):
    # The caller stops waiting even if a synchronous driver cannot cancel an in-flight SELECT.
    future = _policy_reads.submit(copy_context().run, _read_sync, tenant_id)
    try:
        return future.result(timeout=2)
    except (TimeoutError, ValueError, SQLAlchemyError):
        future.cancel()
        raise PrivacyRedactionUnavailableError() from None


def _read_sync(tenant_id):
    row = TenantSystemModelConfigDao.get(tenant_id, SETTINGS_KEY)
    return StoredPrivacySettings.model_validate_json(row.value) if row and row.value else None


async def _timed_read(tenant_id):
    try:
        async with asyncio.timeout(2):
            return await read_settings(tenant_id)
    except (TimeoutError, ValueError, SQLAlchemyError):
        raise PrivacyRedactionUnavailableError() from None


def _checkpoint_scope(chat_id):
    scope = _active_turn.get()
    if not is_pro() or scope is None or scope.loaded:
        return None
    tenant_id = get_current_tenant_id()
    if tenant_id is None:
        raise PrivacyRedactionUnavailableError()
    scope.chat_id = chat_id or None
    return scope, tenant_id


def pin_workflow(engine, resume):
    selected = _checkpoint_scope(getattr(getattr(engine, "graph_state", None), "chat_id", None))
    if selected:
        scope, tenant = selected
        deadline = monotonic() + 2
        engine.privacy_policy = _pin(
            scope, tenant, _sync_settings(tenant), getattr(engine, "privacy_policy", None), resume, deadline
        )


async def pin_async_policy(chat_id, previous, resume):
    selected = _checkpoint_scope(chat_id)
    if not selected:
        return previous
    scope, tenant = selected
    deadline = monotonic() + 2
    return _pin(scope, tenant, await _timed_read(tenant), previous, resume, deadline)


_license_submit_lock = Lock()


def _turn_license(scope):
    # Sync and async model calls share the gateway report already stored by BiSheng.
    with _license_submit_lock:
        if scope.gateway_license is None:
            scope.gateway_license = _policy_reads.submit(LicenseInfoRepository.get_gateway_snapshot)
    return scope.gateway_license


def _check_license(row):
    if row is None:
        return
    if (
        row.display_state == "expired"
        or row.source_status == "expired"
        or (row.extra or {}).get("expired") is True
        or compute_display_state(row.expire_date, row.days_remaining, date.today()) == "expired"
    ):
        raise PrivacyRedactionUnavailableError()


def model_privacy(server):
    selection = _scope(server)
    if selection is None:
        return None
    tenant_id, scope = selection
    deadline = monotonic() + 2
    try:
        if not scope.loaded:
            data = _sync_settings(tenant_id)
            _load_state(scope, tenant_id, data)
        if scope.state:
            remaining = max(0, deadline - monotonic())
            row = _turn_license(scope).result(timeout=remaining)
            _check_license(row)
    except PrivacyRedactionUnavailableError:
        raise
    except Exception as error:
        logger.warning("Unable to load privacy settings or license for tenant {} ({})", tenant_id, type(error).__name__)
        raise PrivacyRedactionUnavailableError() from None
    check_deadline(deadline)
    return (
        (scope.state, tenant_id, scope.scene, scope.chat_id, scope.question_id, scope.question_text, deadline)
        if scope.state
        else None
    )


async def amodel_privacy(server):
    selection = _scope(server)
    if selection is None:
        return None
    tenant_id, scope = selection
    deadline = monotonic() + 2
    try:
        if not scope.loaded:
            data = await _timed_read(tenant_id)
            if not scope.loaded:
                _load_state(scope, tenant_id, data)
        if scope.state:
            remaining = max(0, deadline - monotonic())
            row = await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(_turn_license(scope))), remaining)
            _check_license(row)
    except PrivacyRedactionUnavailableError:
        raise
    except Exception as error:
        logger.warning("Unable to load privacy settings or license for tenant {} ({})", tenant_id, type(error).__name__)
        raise PrivacyRedactionUnavailableError() from None
    check_deadline(deadline)
    return (
        (scope.state, tenant_id, scope.scene, scope.chat_id, scope.question_id, scope.question_text, deadline)
        if scope.state
        else None
    )
