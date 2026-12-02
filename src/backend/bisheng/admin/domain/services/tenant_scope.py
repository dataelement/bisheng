"""Validate a request-local management target without an account-wide preference."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from loguru import logger

from bisheng.admin.domain.repositories.tenant_scope_repository import TenantScopeRepository
from bisheng.common.errcode.admin_scope import (
    AdminScopeChangedError,
    AdminScopeTenantNotFoundError,
    AdminScopeTenantRequiredError,
    AdminScopeUnavailableError,
)
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.services.config_service import settings
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.tenant.domain.constants import TenantAuditAction


def _selected_id(raw) -> int:
    if isinstance(raw, str) and raw.isascii() and raw.isdigit():
        raw = int(raw)
    if type(raw) is not int or raw <= 0:
        raise AdminScopeTenantRequiredError()
    return raw


class TenantScopeService:
    """A browser supplies its view; identity and tenant status remain authoritative."""

    @classmethod
    async def _own_tenant(cls, user_id: int) -> int:
        try:
            tenants = (
                await TenantScopeRepository.own_tenant_ids(user_id)
                if settings.multi_tenant.enabled
                else (ROOT_TENANT_ID,)
            )
            if len(tenants) == 1 and await TenantScopeRepository.status(tenants[0]) == "active":
                return tenants[0]
        except Exception as exc:
            logger.opt(exception=True).warning("Management identity membership lookup failed")
            raise AdminScopeUnavailableError() from exc
        raise AdminScopeUnavailableError()

    @classmethod
    async def get_scope(
        cls,
        user_id: int,
        *,
        is_super: bool | None = None,
        for_write: bool = False,
        require_selection: bool = False,
        requested_tenant: str | int | None = None,
    ) -> dict:
        if is_super is None:
            from bisheng.utils.http_middleware import _check_is_global_super

            is_super = await _check_is_global_super(user_id)
        selected = None if requested_tenant is None else _selected_id(requested_tenant)
        if not is_super or not settings.multi_tenant.enabled:
            own = await cls._own_tenant(user_id)
            if selected is not None and selected != own:
                raise AdminScopeChangedError(scope_tenant_id=own)
            return {"scope_tenant_id": own, "expires_at": None, "source": "own"}
        if selected is None:
            if require_selection:
                raise AdminScopeTenantRequiredError()
            own = await cls._own_tenant(user_id)
            return {"scope_tenant_id": own, "expires_at": None, "source": "own"}
        try:
            if await TenantScopeRepository.status(selected) != "active":
                raise AdminScopeTenantNotFoundError()
        except BaseErrorCode:
            raise
        except Exception as exc:
            logger.opt(exception=True).warning("Management tenant validation failed")
            raise AdminScopeUnavailableError() from exc
        return {"scope_tenant_id": selected, "expires_at": None, "source": "selected"}

    @classmethod
    async def set_scope(cls, user_id: int, tenant_id: int, request_context: Mapping[str, Any] | None = None) -> dict:
        # The endpoint authenticates the current global-super role first.
        if type(tenant_id) is not int or tenant_id <= 0:
            raise AdminScopeTenantRequiredError()
        result = await cls.get_scope(user_id, is_super=True, require_selection=True, requested_tenant=tenant_id)
        own_tenant = await cls._own_tenant(user_id)
        ctx = dict(request_context or {})
        previous = ctx.get("from_scope")
        if previous is not None:
            previous = _selected_id(previous)
        try:
            await AuditLogDao.ainsert_v2(
                tenant_id=result["scope_tenant_id"],
                operator_id=user_id,
                operator_tenant_id=own_tenant,
                action=TenantAuditAction.ADMIN_SCOPE_SWITCH.value,
                metadata={
                    "from_scope": previous,
                    "to_scope": result["scope_tenant_id"],
                    "ip": ctx.get("ip"),
                    "user_agent": ctx.get("ua"),
                },
                ip_address=ctx.get("ip"),
            )
        except Exception as exc:
            logger.opt(exception=True).error("Management scope audit failed: user={} target={}", user_id, tenant_id)
            raise AdminScopeUnavailableError() from exc
        return result
