"""Tenant-local compare and swap for MCP authorization. No network calls inside a lock."""

import time
from contextlib import asynccontextmanager
from hashlib import sha256

from sqlmodel import col, delete, or_, select, update

from bisheng.common.errcode.tool import McpOAuthError
from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType
from bisheng.tool.domain.models.mcp_oauth import McpOAuthConnection as Connection
from bisheng.tool.domain.models.mcp_oauth import McpOAuthTransaction as Ticket
from bisheng.tool.domain.models.mcp_oauth import McpOAuthVersion as Version


def _uses_tool(data, keys, ids):
    if isinstance(data, dict):
        for key, val in data.items():
            if (key == "tool_key" and str(val) in keys) or (key == "tool_id" and str(val) in ids):
                return True
            if key in ("tools", "tool_ids", "tool_list") or (key == "value" and data.get("key") == "tool_list"):
                if isinstance(val, list) and any(
                    str(item.get("key") if isinstance(item, dict) else item) in ids for item in val
                ):
                    return True
            if _uses_tool(val, keys, ids):
                return True
    elif isinstance(data, list):
        return any(_uses_tool(item, keys, ids) for item in data)
    return False


class McpOAuthRepository:
    def __init__(self, tenant_id: int, user_id: int):
        self.tenant_id = tenant_id
        self.user_id = user_id

    @asynccontextmanager
    async def _session(self):
        with tenant_execution_scope(self.tenant_id), strict_tenant_filter():
            async with get_async_db_session() as db:
                yield db

    def _personal(self, model):
        return select(model).where(model.tenant_id == self.tenant_id, model.user_id == self.user_id)

    def _version(self, key):
        return select(Version).where(Version.tenant_id == self.tenant_id, Version.id == key)

    async def version(self, key):
        async with self._session() as db:
            v = (await db.exec(self._version(key))).one_or_none()
            if not v:
                raise McpOAuthError("stale")
            return v

    async def drafts(self):
        async with self._session() as db:
            return (
                await db.exec(
                    select(Version)
                    .where(
                        Version.tenant_id == self.tenant_id,
                        Version.owner_id == self.user_id,
                        col(Version.status).not_in(["published", "retired"]),
                    )
                    .order_by(col(Version.update_time).desc())
                )
            ).all()

    async def _lock_version(self, db, v):
        current = (await db.exec(self._version(v.id).with_for_update())).one_or_none()
        if not current or current.revision != v.revision:
            raise McpOAuthError("stale")
        return current

    @staticmethod
    def _update_version(current, v):
        for field in ("name", "url", "status", "tool_type_id", "details", "client_cipher"):
            setattr(current, field, getattr(v, field))
        current.revision += 1
        v.revision = current.revision

    async def save(self, v):
        if v.owner_id != self.user_id or v.tenant_id != self.tenant_id:
            raise McpOAuthError("denied")
        async with self._session() as db:
            if v.revision == 0:
                v.revision = 1
                db.add(v)
            else:
                self._update_version(await self._lock_version(db, v), v)
            await db.commit()

    @staticmethod
    async def lock_catalog(db, tenant_id, group_id, expected_schema, previous):
        """Do not let an older refresh or edit race a credential mode switch."""
        current = (
            await db.exec(
                select(GptsToolsType.openapi_schema)
                .where(GptsToolsType.tenant_id == tenant_id, GptsToolsType.id == group_id, GptsToolsType.is_delete == 0)
                .with_for_update()
            )
        ).one_or_none()
        if current != expected_schema:
            raise McpOAuthError("stale")
        if previous:
            await McpOAuthRepository.retire(db, tenant_id, group_id, previous)

    @staticmethod
    async def retire(db, tenant_id, group_id, previous=None):
        """The caller holds the group lock. Deletion also retires in-flight drafts."""
        versions = select(Version.id).where(
            Version.tenant_id == tenant_id, Version.tool_type_id == group_id, Version.status != "retired"
        )
        if previous:
            versions = versions.where(Version.id == previous)
        ids = (await db.exec(versions.with_for_update())).all()
        if not ids:
            return
        await db.exec(
            update(Version)
            .where(
                Version.tenant_id == tenant_id,
                Version.tool_type_id == group_id,
                col(Version.id).in_(ids),
            )
            .values(status="retired", client_cipher=None, revision=Version.revision + 1)
        )
        await db.exec(
            update(Connection)
            .where(
                Connection.tenant_id == tenant_id,
                col(Connection.version_id).in_(ids),
            )
            .values(
                grant_cipher=None,
                authorization_id=None,
                refresh_owner=None,
                generation=Connection.generation + 1,
                revision=Connection.revision + 1,
            )
        )
        await db.exec(delete(Ticket).where(Ticket.tenant_id == tenant_id, col(Ticket.version_id).in_(ids)))

    async def promote(self, db, v, group_id, selected):
        """Use the catalog's own transaction, including the permission recovery state on creation."""
        current = await self._lock_version(db, v)
        if current.status != "verified" or current.owner_id != self.user_id:
            raise McpOAuthError("stale")
        if current.tool_type_id:
            schema = (
                await db.exec(
                    select(GptsToolsType.openapi_schema).where(
                        GptsToolsType.id == group_id, GptsToolsType.tenant_id == self.tenant_id
                    )
                )
            ).one()
            if current.tool_type_id != group_id or current.details["base"] != sha256(schema.encode()).hexdigest():
                raise McpOAuthError("stale")
        current.tool_type_id = group_id
        current.details = {**current.details, "account": "", "stage": "publish", "tools": selected}
        current.status = "published"
        current.revision += 1

    async def connections(self):
        async with self._session() as db:
            return (await db.exec(self._personal(Connection))).all()

    def _connection(self, key):
        return self._personal(Connection).where(Connection.version_id == key)

    async def connection(self, key):
        async with self._session() as db:
            return (await db.exec(self._connection(key))).one_or_none()

    async def _lock_connection(self, db, key):
        return (await db.exec(self._connection(key).with_for_update())).one_or_none()

    async def _clear_tickets(self, db, condition):
        for row in (await db.exec(self._personal(Ticket).where(condition).with_for_update())).all():
            await db.delete(row)

    async def issue(self, v, ticket, generation):
        async with self._session() as db:
            await self._lock_version(db, v)
            if v.status == "published":
                row = await self._lock_connection(db, v.id)
                if (row.generation if row else 0) != generation:
                    raise McpOAuthError("stale")
                if not row:
                    db.add(Connection(tenant_id=self.tenant_id, user_id=self.user_id, version_id=v.id))
            # A newer attempt always supersedes any unfinished exchange for this person and service.
            await self._clear_tickets(db, or_(Ticket.version_id == v.id, Ticket.expires_at <= int(time.time())))
            db.add(ticket)
            await db.commit()

    async def claim(self, digest):
        async with self._session() as db:
            row = (
                await db.exec(self._personal(Ticket).where(Ticket.state_digest == digest).with_for_update())
            ).one_or_none()
            if not row or not row.request_cipher or row.expires_at <= time.time():
                raise McpOAuthError("stale")
            result = row.model_copy()
            # Mark consumed before exchange. The null row is a fence for cancellation during I/O.
            claimed = await db.exec(
                update(Ticket)
                .where(
                    Ticket.tenant_id == self.tenant_id,
                    Ticket.user_id == self.user_id,
                    Ticket.state_digest == digest,
                    col(Ticket.request_cipher).is_not(None),
                )
                .values(request_cipher=None)
            )
            if claimed.rowcount != 1:
                raise McpOAuthError("stale")
            await db.commit()
            return result

    async def finish(self, ticket, v, generation, cipher=None):
        async with self._session() as db:
            current = await self._lock_version(db, v)
            row = await self._lock_connection(db, v.id)
            pending = (
                await db.exec(
                    self._personal(Ticket).where(Ticket.state_digest == ticket.state_digest).with_for_update()
                )
            ).one_or_none()
            if not pending or pending.request_cipher or pending.expires_at <= time.time():
                raise McpOAuthError("stale")
            if current.status == "authorizing" and current.owner_id == self.user_id:
                self._update_version(current, v)
            elif current.status == "published" and row and row.generation == generation and cipher:
                row.grant_cipher = cipher
                row.authorization_id = ticket.operation_id
                row.revision += 1
                row.refresh_owner = None
            else:
                raise McpOAuthError("stale")
            await db.delete(pending)
            await db.commit()

    async def cancel(self, operation_id):
        async with self._session() as db:
            await self._clear_tickets(db, Ticket.operation_id == operation_id)
            await db.commit()

    async def invalidate(self, key, expected_revision=None):
        async with self._session() as db:
            row = await self._lock_connection(db, key)
            if row is None or (expected_revision is not None and row.revision != expected_revision):
                return None
            previous = row.model_copy()
            row.grant_cipher = None
            row.authorization_id = None
            row.refresh_owner = None
            row.generation += 1
            row.revision += 1
            await self._clear_tickets(db, Ticket.version_id == key)
            await db.commit()
            return previous

    async def start_refresh(self, connection, owner):
        now = int(time.time())
        async with self._session() as db:
            result = await db.exec(
                update(Connection)
                .where(
                    Connection.tenant_id == self.tenant_id,
                    Connection.user_id == self.user_id,
                    Connection.version_id == connection.version_id,
                    Connection.revision == connection.revision,
                    Connection.generation == connection.generation,
                    or_(col(Connection.refresh_owner).is_(None), Connection.refresh_until <= now),
                )
                .values(refresh_owner=owner, refresh_until=now + 60)
            )
            await db.commit()
            return result.rowcount == 1

    async def finish_refresh(self, connection, owner, cipher):
        async with self._session() as db:
            row = await self._lock_connection(db, connection.version_id)
            if not row or row.revision != connection.revision or row.refresh_owner != owner:
                raise McpOAuthError("stale")
            row.refresh_owner = None
            if cipher:
                row.grant_cipher = cipher
                row.revision += 1
            await db.commit()

    async def affected_apps(self, group_id):
        from bisheng.database.models.assistant import Assistant, AssistantLink
        from bisheng.database.models.flow import Flow, FlowType
        from bisheng.database.models.flow_version import FlowVersion

        tid = self.tenant_id
        async with self._session() as db:
            tools = (
                await db.exec(
                    select(GptsTools.id, GptsTools.tool_key).where(
                        GptsTools.tenant_id == tid, GptsTools.type == group_id, GptsTools.is_delete == 0
                    )
                )
            ).all()
            if not tools:
                return {}
            ids = {str(t.id) for t in tools}
            keys = {t.tool_key for t in tools}
            linked = (
                await db.exec(
                    select(Assistant.id, Assistant.name)
                    .join(AssistantLink, Assistant.id == AssistantLink.assistant_id)
                    .where(
                        Assistant.tenant_id == tid,
                        Assistant.is_delete == 0,
                        AssistantLink.tenant_id == tid,
                        col(AssistantLink.tool_id).in_([t.id for t in tools]),
                    )
                )
            ).all()
            workflows = {}
            # Use bounded keyset reads for large JSON columns on both MySQL and DM8.
            scope = (Flow.tenant_id == tid, Flow.is_delete == 0, Flow.flow_type == FlowType.WORKFLOW.value)
            live = select(Flow.id, Flow.name, Flow.data).where(*scope)
            current = (
                select(Flow.id, Flow.name, FlowVersion.data)
                .join(FlowVersion, FlowVersion.flow_id == Flow.id)
                .where(*scope, FlowVersion.tenant_id == tid, FlowVersion.is_delete == 0, FlowVersion.is_current == 1)
            )
            for query in (live, current):
                last_id = None
                while True:
                    page = query.where(Flow.id > last_id) if last_id else query
                    rows = (await db.exec(page.order_by(Flow.id).limit(100))).all()
                    for flow_id, name, data in rows:
                        if _uses_tool(data, keys, ids):
                            workflows[flow_id] = name
                    if len(rows) < 100:
                        break
                    last_id = rows[-1][0]
            return {"assistant": {a.id: a.name for a in linked}, "workflow": workflows}
