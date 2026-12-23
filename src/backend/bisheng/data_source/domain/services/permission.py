"""F048 access to data sources. This module loads the record; F048 alone decides (constitution C4)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256

from bisheng.common.errcode.permission import PermissionInvalidResourceError
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.permission.domain.schemas import VerifiedPermissionTarget

RESOURCE_TYPE = "data_source"
USE_ACTION = "visible"
MANAGE_ACTION = "manage_permission"
DELETE_ACTION = "delete"
_RESOURCE_ID = re.compile(r"[a-f0-9]{32}")


@dataclass(frozen=True, slots=True)
class DataSourcePermissionRecord:
    id: str
    tenant_id: int
    owner_user_id: int
    stamp: str


async def _load(resource_id: str) -> DataSourcePermissionRecord | None:
    from bisheng.core.database import get_async_db_session
    from bisheng.data_source.domain.models.data_source import DataSource

    # The tenant is compared with the actor's below, so another tenant's row is refused, not hidden.
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            row = await session.get(DataSource, resource_id)
    if row is None:
        return None
    return DataSourcePermissionRecord(row.id, int(row.tenant_id), int(row.user_id), str(row.update_time))


class DataSourcePermissionAdapter:
    def __init__(self, runtime, load=_load):
        self.runtime = runtime
        self._load = load

    async def load_permission_record(self, *, resource_id):
        if not isinstance(resource_id, str) or not _RESOURCE_ID.fullmatch(resource_id):
            return None
        return await self._load(resource_id)

    async def _record(self, resource_id, actor) -> DataSourcePermissionRecord:
        record = await self.load_permission_record(resource_id=resource_id)
        if record is None or record.tenant_id != actor.current_tenant_id:
            raise PermissionInvalidResourceError()
        return record

    @staticmethod
    def _target(record: DataSourcePermissionRecord, version: int, context: str) -> VerifiedPermissionTarget:
        return VerifiedPermissionTarget.from_business_service(
            tenant_id=record.tenant_id,
            resource_type=RESOURCE_TYPE,
            resource_id=record.id,
            resource_version=version,
            context_version=sha256(f"{context}|{record.stamp}".encode()).hexdigest(),
        )

    async def resolve_permission_target(self, *, resource_id, actor, action):
        record = await self._record(resource_id, actor)
        version, context = await self.runtime.get_permission_version(
            tenant_id=record.tenant_id, resource_type=RESOURCE_TYPE, resource_id=record.id
        )
        return self._target(record, version, context)

    async def authorize_created(self, *, resource_id, actor):
        # A new resource has no stored permission version yet: it starts at 0.
        return await self.runtime.authorize_created(
            actor=actor,
            target=self._target(await self._record(resource_id, actor), 0, "new"),
            owner_user_id=actor.user_id,
            mode="CUSTOM",
            source_type="CREATOR",
            protected=True,
        )

    async def project_delete(self, *, target, actor):
        return await self.runtime.project_delete(actor=actor, target=target)

    async def cleanup_deleted(self, *, target, actor):
        return await self.runtime.cleanup_deleted(actor=actor, target=target)
