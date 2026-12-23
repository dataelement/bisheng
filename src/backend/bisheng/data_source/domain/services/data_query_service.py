"""The only way a query reaches a customer database (INV-DATA-01, design §4.1)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from loguru import logger

from bisheng.data_source.domain.models.data_source import (
    DataSource,
    DataSourceQueryLog,
    DataSourceRule,
    DataSourceTable,
)
from bisheng.data_source.domain.services.identity import (
    IdentityRefusedError,
    PersonFacts,
    QueryCaller,
    QueryIdentity,
    effective_user_id,
)
from bisheng.data_source.domain.services.rule_engine import VisibleTable, visible_tables
from bisheng.data_source.domain.services.sql_guard import SqlRejectedError, secure_sql
from bisheng.data_source.infrastructure.connectors import ConnectorError, QueryResult

# What the model and the user read. None of them names a table, a column or an address.
MESSAGES = {
    "not_found": "数据源不可用。",
    "disabled": "数据源已停用。",
    "no_permission": "没有该数据源的使用权限。",
    "login_required": "需要登录后才能查询数据。",
    "user_required": "当前调用方式没有对应的用户，不能查询数据。",
    "creator_unavailable": "暂时无法查询数据，请联系应用管理员。",
    "no_tables": "没有可查询的数据。",
    "auth_failed": "数据源认证失败，请联系数据源管理者。",
    "auth_unsupported": "数据库使用的认证方式不受支持，请联系数据源管理者。",
    "unreachable": "暂时无法连接数据源。",
    "address_not_allowed": "数据源地址不允许访问，请联系数据源管理者。",
    "timeout": "查询超时。请缩小范围或简化查询。",
    "query_failed": "数据库无法执行这条查询。请检查字段类型、函数和语法后重试。",
}


class DataQueryError(Exception):
    def __init__(self, reason: str, message: str | None = None):
        self.reason = reason
        self.message = message or MESSAGES.get(reason, MESSAGES["query_failed"])
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class QueryScope:
    """What an application or a chat selected."""

    data_source_id: str
    caller: QueryCaller
    identity: QueryIdentity = "user"
    creator_id: int | None = None
    # None means every visible table (AC-64).
    table_ids: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class Access:
    source: DataSource
    user_id: int
    tables: list[VisibleTable] = field(default_factory=list)


class QueryStore(Protocol):
    async def get_source(self, data_source_id: str) -> DataSource | None: ...

    async def list_tables(self, data_source_id: str) -> Sequence[DataSourceTable]: ...

    async def list_rules(self, data_source_id: str) -> Sequence[DataSourceRule]: ...

    async def add_log(self, log: DataSourceQueryLog) -> None: ...


class QueryGate(Protocol):
    async def can_use(self, user_id: int, source: DataSource, identity: QueryIdentity) -> bool: ...

    async def load_person(self, user_id: int) -> PersonFacts | None: ...

    def run(self, source: DataSource, sql: str) -> QueryResult: ...


class DataQueryService:
    """Nothing is cached: a changed rule or grant counts from the next call (AC-30)."""

    def __init__(self, store: QueryStore, gate: QueryGate):
        self.store = store
        self.gate = gate

    async def access(self, scope: QueryScope) -> Access:
        """The tables this query may touch, or ``DataQueryError``."""
        source = await self.store.get_source(scope.data_source_id)
        if source is None:
            raise DataQueryError("not_found")
        if not source.enabled:
            raise DataQueryError("disabled")
        try:
            user_id = effective_user_id(scope.caller, scope.identity, scope.creator_id)
        except IdentityRefusedError as exc:
            raise DataQueryError(exc.reason) from exc
        denied = "creator_unavailable" if scope.identity == "creator" else "no_permission"
        person = await self.gate.load_person(user_id)
        if person is None or not await self.gate.can_use(user_id, source, scope.identity):
            raise DataQueryError(denied)
        tables, rules = await asyncio.gather(self.store.list_tables(source.id), self.store.list_rules(source.id))
        found = visible_tables(source.schema_name, tables, rules, person, scope.table_ids)
        if not found:
            raise DataQueryError("no_tables")
        return Access(source, user_id, found)

    async def execute(self, scope: QueryScope, sql: str) -> QueryResult:
        started = time.monotonic()
        log = DataSourceQueryLog(
            data_source_id=scope.data_source_id,
            asker_type=scope.caller.asker_type,
            asker_id=scope.caller.user_id or scope.caller.service_account_id,
            app_type=scope.caller.app_type,
            app_id=scope.caller.app_id,
            app_name=scope.caller.app_name,
            sql_text=sql,
            status="failed",
            reason="internal",
        )
        try:
            access = await self.access(scope)
            log.effective_user_id = access.user_id
            views = [item.view for item in access.tables]
            try:
                secured = secure_sql(sql, views, access.source.db_type)
            except SqlRejectedError as exc:
                raise DataQueryError("sql_rejected", str(exc)) from exc
            lowered = sql.lower()
            log.rule_ids = [item.rule_id for item in access.tables if item.view.name.lower() in lowered]
            try:
                result = await asyncio.to_thread(self.gate.run, access.source, secured)
            except ConnectorError as exc:
                log.reason = exc.reason
                raise DataQueryError(exc.reason) from exc
            log.status, log.reason, log.row_count = "success", "", len(result.rows)
            return replace(result, source_name=access.source.name)
        except DataQueryError as exc:
            if log.reason == "internal":
                log.status, log.reason = "rejected", exc.reason
            raise
        finally:
            log.duration_ms = int((time.monotonic() - started) * 1000)
            await self._write(log)

    async def _write(self, log: Any) -> None:
        # A query that left no record must not hand out data, so this may raise.
        await self.store.add_log(log)
        logger.info(
            "Data source query source={} status={} reason={} rows={} ms={}",
            log.data_source_id,
            log.status,
            log.reason,
            log.row_count,
            log.duration_ms,
        )
