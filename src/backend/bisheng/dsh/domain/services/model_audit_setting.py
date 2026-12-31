"""Bounded, authoritative per-request mode reads; no stale-mode fallback."""

import asyncio
from dataclasses import dataclass

from loguru import logger

from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.dsh.domain.schemas.model_audit import AuditMode, AuditModeAdminSnapshot, AuditModeSnapshot
from bisheng.dsh.domain.services.profile import profile_scope
from bisheng.dsh.infrastructure.model_audit_blocking import run_audit_blocking


@dataclass(frozen=True, slots=True)
class EffectiveAuditMode:
    mode: AuditMode = "OFF"
    read_failed: bool = False
    reason: str | None = None


class DshModelAuditSettingService:
    def __init__(
        self,
        read_snapshot,
        *,
        timeout_seconds: float,
        authorize_admin=None,
        repository_scope=None,
        content_readiness=None,
    ):
        self.read_snapshot = read_snapshot
        self.timeout_seconds = timeout_seconds
        self.authorize_admin = authorize_admin
        self.repository_scope = repository_scope
        self.content_readiness = content_readiness

    def content_available(self) -> bool:
        if self.content_readiness is None:
            return False
        try:
            return self.content_readiness() is True
        except (ValueError, TypeError):
            # Expose readiness only, never parser errors containing key material.
            return False

    async def read_admin(self, actor_id: int, tenant_id: int | None):
        actor, target = await self.authorize_admin(actor_id, tenant_id)
        target = target if target is not None else int(actor["tenant_id"])

        def read():
            with profile_scope(target), self.repository_scope() as repository:
                return repository.read()

        snapshot = await run_audit_blocking(read)
        return AuditModeAdminSnapshot(**snapshot.model_dump(), content_available=self.content_available())

    async def change_admin(self, actor_id: int, tenant_id: int, command):
        actor, target = await self.authorize_admin(actor_id, tenant_id)
        # A selected management tenant limits the target, even for a global super admin.
        if actor.get("is_global_super") is not True or target != tenant_id:
            raise PermissionDeniedError()

        def change():
            available = self.content_available()
            with profile_scope(target), self.repository_scope() as repository:
                snapshot = repository.change(command, actor_user_id=actor_id, content_available=available)
                return AuditModeAdminSnapshot(**snapshot.model_dump(), content_available=available)

        return await run_audit_blocking(change)

    async def departments_admin(self, actor_id: int, tenant_id: int | None, **query):
        actor, target = await self.authorize_admin(actor_id, tenant_id)
        target = target if target is not None else int(actor["tenant_id"])

        def read():
            with profile_scope(target), self.repository_scope() as repository:
                return repository.departments(**query)

        return await run_audit_blocking(read)

    async def read_current(self, user_id: int) -> AuditModeSnapshot:
        async with asyncio.timeout(self.timeout_seconds):
            snapshot: AuditModeSnapshot = await self.read_snapshot(user_id)
        if snapshot.mode not in {"OFF", "METADATA", "CONTENT"}:
            raise ValueError("Invalid audit mode")
        return snapshot

    async def read_effective(self, user_id: int) -> EffectiveAuditMode:
        try:
            snapshot = await self.read_current(user_id)
            return EffectiveAuditMode(mode=snapshot.mode)
        except Exception as error:
            # Optional audit reads must not reject a valid model call; log no payload.
            logger.warning("DSH audit mode unavailable ({})", type(error).__name__)
            return EffectiveAuditMode(
                read_failed=True, reason="TIMEOUT" if isinstance(error, TimeoutError) else "UNAVAILABLE"
            )
