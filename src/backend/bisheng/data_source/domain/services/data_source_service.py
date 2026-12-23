"""Manage data sources: connection, tables, rules, trial query, usages and query log."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

from bisheng.common.errcode.data_source import (
    DataSourceConnectionError,
    DataSourceNotFoundError,
    DataSourcePasswordRequiredError,
    DataSourceQueryRefusedError,
    DataSourceRuleInvalidError,
    DataSourceTypeUnavailableError,
)
from bisheng.core.config.secret_crypto import encrypt_token
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.data_source.domain.models.data_source import DataSource, DataSourceRule, DataSourceTable
from bisheng.data_source.domain.repositories.data_source import DataSourceRepository
from bisheng.data_source.domain.schemas.data_source import (
    COLUMN_TEXT_MAX,
    TABLE_TEXT_MAX,
    ConnectionForm,
    ConnectionTest,
    DataSourceForm,
    LogFilter,
    PreviewForm,
    RulesForm,
    TableForm,
)
from bisheng.data_source.domain.schemas.rule import RuleBody, RuleSubject
from bisheng.data_source.domain.services.data_query_service import (
    MESSAGES,
    DataQueryError,
    DataQueryService,
    QueryScope,
)
from bisheng.data_source.domain.services.gate import PlatformGate, connector_for
from bisheng.data_source.domain.services.identity import QueryCaller
from bisheng.data_source.domain.services.permission import (
    DELETE_ACTION,
    MANAGE_ACTION,
    RESOURCE_TYPE,
    USE_ACTION,
)
from bisheng.data_source.domain.services.sql_guard import quote_name
from bisheng.data_source.infrastructure.connectors import ConnectorError
from bisheng.permission.application.business_authorization import (
    batch_check_business_actions,
    check_business_action,
)

# Only types that passed the shared bypass cases on a real server are offered (AC-36).
AVAILABLE_TYPES = ("mysql", "postgresql")
PREVIEW_ROWS = 20
_ACTIONS = (USE_ACTION, MANAGE_ACTION, DELETE_ACTION)
# Changing any of these sends the stored password somewhere else, so it must be entered again.
_CONNECTION_FIELDS = ("db_type", "host", "port", "database_name", "username")


def _require_type(db_type: str) -> None:
    if db_type not in AVAILABLE_TYPES:
        raise DataSourceTypeUnavailableError()


def _summary(source: DataSource, actions: frozenset[str]) -> dict[str, Any]:
    item = {
        "id": source.id,
        "name": source.name,
        "description": source.description or "",
        "db_type": source.db_type,
        "enabled": bool(source.enabled),
        "can_manage": MANAGE_ACTION in actions,
        "can_delete": DELETE_ACTION in actions,
    }
    if item["can_manage"]:
        item |= {
            "host": source.host,
            "port": source.port,
            "database_name": source.database_name,
            "schema_name": source.schema_name or "",
            "username": source.username,
            "timeout_seconds": source.timeout_seconds,
            "max_rows": source.max_rows,
            "create_time": source.create_time,
            "update_time": source.update_time,
        }
    return item


def _table_item(table: DataSourceTable, rules: Sequence[DataSourceRule]) -> dict[str, Any]:
    present = {item["name"] for item in table.columns or [] if not item.get("missing")}
    return {
        "id": table.id,
        "name": table.name,
        "label": table.label or "",
        "description": table.description or "",
        "is_open": table.is_open == 1,
        "missing": bool(table.missing),
        "columns": table.columns or [],
        "rule_count": sum(rule.table_id == table.id for rule in rules),
        # A rule that filters on a vanished column closes the table for whoever it matches.
        "has_broken_rule": any(rule.table_id == table.id and _broken(rule, present) for rule in rules),
    }


def _broken(rule: DataSourceRule, present: set[str]) -> bool:
    return any(item["column"] not in present for item in rule.body.get("conditions") or [])


def merge_columns(old: Sequence[dict], found: Sequence[dict], first_sync: bool) -> list[dict]:
    """Keep what a manager wrote, fill empty descriptions from comments, mark what is new or gone (AC-11, AC-80)."""
    known = {item["name"]: item for item in old}
    merged = []
    for column in found:
        previous = known.pop(column["name"], None)
        merged.append(
            {
                "name": column["name"],
                "type": column["type"],
                "kind": column["kind"],
                "label": previous.get("label", "") if previous else "",
                "description": (previous or {}).get("description") or column.get("comment", "")[:COLUMN_TEXT_MAX],
                "missing": False,
                "is_new": bool(previous.get("is_new")) if previous else not first_sync,
            }
        )
    return merged + [{**item, "missing": True, "is_new": False} for item in known.values()]


class DataSourceService:
    def __init__(self, user, repository: DataSourceRepository | None = None):
        self.user = user
        self.repo = repository or DataSourceRepository()

    # ------------------------------------------------------------ access --
    async def _get(self, data_source_id: str, action: str) -> DataSource:
        """A source the user may not act on reads like one that does not exist."""
        source = await self.repo.get_source(data_source_id)
        if source is None or not await check_business_action(
            self.user, resource_type=RESOURCE_TYPE, resource_id=data_source_id, action=action
        ):
            raise DataSourceNotFoundError()
        return source

    async def require_manage(self, data_source_id: str) -> None:
        await self._get(data_source_id, MANAGE_ACTION)

    async def _table(self, source: DataSource, table_id: str) -> DataSourceTable:
        for table in await self.repo.list_tables(source.id):
            if table.id == table_id:
                return table
        raise DataSourceNotFoundError()

    async def list_sources(self) -> list[dict]:
        """The numbers are for managers only, like the connection (AC-61)."""
        items = await self._visible_sources()
        managed = [item["id"] for item in items if item["can_manage"]]
        tables, usages = await asyncio.gather(self.repo.count_open_tables(managed), self.repo.count_usages(managed))
        for item in items:
            if item["can_manage"]:
                item |= {"open_table_count": tables.get(item["id"], 0), "usage_count": usages.get(item["id"], 0)}
        return items

    async def _visible_sources(self) -> list[dict]:
        sources = await self.repo.list_sources()
        allowed = await batch_check_business_actions(
            self.user, resource_type=RESOURCE_TYPE, resource_ids=[item.id for item in sources], actions=_ACTIONS
        )
        return [
            _summary(item, allowed.get(item.id, frozenset()))
            for item in sources
            if allowed.get(item.id, frozenset()) & {USE_ACTION, MANAGE_ACTION}
        ]

    async def list_selectable(self) -> list[dict]:
        keys = ("id", "name", "description", "db_type")
        return [{key: item[key] for key in keys} for item in await self._visible_sources() if item["enabled"]]

    async def detail(self, data_source_id: str) -> dict:
        source = await self._get(data_source_id, USE_ACTION)
        allowed = await batch_check_business_actions(
            self.user, resource_type=RESOURCE_TYPE, resource_ids=[source.id], actions=_ACTIONS
        )
        return _summary(source, allowed.get(source.id, frozenset()))

    async def list_my_tables(self, data_source_id: str) -> list[dict]:
        """The tables the user sees with their own rules: what an application may pick from (AC-65)."""
        scope = QueryScope(data_source_id, QueryCaller("user", user_id=self.user.user_id))
        try:
            access = await DataQueryService(self.repo, PlatformGate()).access(scope)
        except DataQueryError as exc:
            if exc.reason == "no_tables":
                return []
            raise DataSourceQueryRefusedError(msg=exc.message) from exc
        return [
            {"id": item.table.id, "name": item.table.name, "label": item.table.label or ""} for item in access.tables
        ]

    # -------------------------------------------------------- connection --
    async def test_connection(self, form: ConnectionTest) -> dict:
        _require_type(form.db_type)
        password = form.password
        if password is None:
            if not form.data_source_id:
                raise DataSourcePasswordRequiredError()
            source = await self._get(form.data_source_id, MANAGE_ACTION)
            self._require_same_target(source, form)
        else:
            source = None
        return {"can_write": await self._probe(self._draft(form, source), password)}

    @staticmethod
    def _require_same_target(source: DataSource, form: ConnectionForm) -> None:
        if any(getattr(source, key) != getattr(form, key) for key in _CONNECTION_FIELDS):
            raise DataSourcePasswordRequiredError()

    @staticmethod
    def _draft(form: ConnectionForm, source: DataSource | None) -> DataSource:
        values = form.model_dump(include={*_CONNECTION_FIELDS, "schema_name"})
        return DataSource(
            **values, name="", user_id=0, password_encrypted=source.password_encrypted if source else "", enabled=1
        )

    @staticmethod
    async def _probe(source: DataSource, password: str | None) -> bool | None:
        connector = connector_for(source, password)
        try:
            await asyncio.to_thread(connector.ping)
        except ConnectorError as exc:
            raise DataSourceConnectionError(msg=MESSAGES[exc.reason], data={"reason": exc.reason}) from exc
        return await asyncio.to_thread(connector.can_write)

    async def create(self, form: DataSourceForm) -> dict:
        from bisheng.permission.application.access import get_f048_resource_adapter
        from bisheng.permission.application.identity import resolve_permission_actor

        _require_type(form.db_type)
        if not form.password:
            raise DataSourcePasswordRequiredError()
        source = DataSource(
            **form.model_dump(exclude={"password"}),
            password_encrypted=self._encrypt(form.password),
            user_id=self.user.user_id,
            tenant_id=get_current_tenant_id(),
        )
        await self._sync_into(source, [])
        try:
            adapter = await get_f048_resource_adapter(RESOURCE_TYPE)
            await adapter.authorize_created(resource_id=source.id, actor=await resolve_permission_actor(self.user))
        except BaseException:
            # Without its owner nobody could ever open or delete it.
            await self.repo.delete_source(source.id)
            raise
        return await self.detail(source.id)

    @staticmethod
    def _encrypt(password: str) -> str:
        token = encrypt_token(password)
        return token.decode() if isinstance(token, bytes) else token

    async def update(self, data_source_id: str, form: DataSourceForm) -> dict:
        source = await self._get(data_source_id, MANAGE_ACTION)
        if form.password:
            source.password_encrypted = self._encrypt(form.password)
        else:
            self._require_same_target(source, form)
        if form.db_type != source.db_type:
            # Names, rules and quoting all depend on the type: that is another data source.
            raise DataSourceTypeUnavailableError()
        moved = any(getattr(source, key) != getattr(form, key) for key in (*_CONNECTION_FIELDS, "schema_name"))
        for key, value in form.model_dump(exclude={"password"}).items():
            setattr(source, key, value)
        if moved or form.password:
            await self._sync_into(source, await self.repo.list_tables(source.id))
        else:
            await self.repo.save(source)
        return await self.detail(source.id)

    async def set_enabled(self, data_source_id: str, enabled: bool) -> None:
        source = await self._get(data_source_id, MANAGE_ACTION)
        source.enabled = int(enabled)
        await self.repo.save(source)

    async def delete(self, data_source_id: str) -> None:
        from bisheng.permission.application.access import get_f048_resource_adapter
        from bisheng.permission.application.identity import resolve_permission_actor

        source = await self._get(data_source_id, DELETE_ACTION)
        adapter = await get_f048_resource_adapter(RESOURCE_TYPE)
        actor = await resolve_permission_actor(self.user)
        target = await adapter.resolve_permission_target(resource_id=source.id, actor=actor, action=DELETE_ACTION)
        await adapter.project_delete(target=target, actor=actor)
        await self.repo.delete_source(source.id)
        await adapter.cleanup_deleted(target=target, actor=actor)

    # ------------------------------------------------------------ tables --
    async def sync(self, data_source_id: str) -> list[dict]:
        source = await self._get(data_source_id, MANAGE_ACTION)
        await self._sync_into(source, await self.repo.list_tables(source.id))
        return await self.list_tables(data_source_id)

    async def _sync_into(self, source: DataSource, tables: Sequence[DataSourceTable]) -> None:
        try:
            found = await asyncio.to_thread(connector_for(source).structure)
        except ConnectorError as exc:
            raise DataSourceConnectionError(msg=MESSAGES[exc.reason], data={"reason": exc.reason}) from exc
        source.schema_name = found["schema"]
        known = {table.name: table for table in tables}
        for item in found["tables"]:
            table = known.pop(item["name"], None)
            if table is None:
                table = DataSourceTable(
                    data_source_id=source.id,
                    tenant_id=source.tenant_id,
                    name=item["name"],
                    columns=merge_columns([], item["columns"], True),
                )
                tables = [*tables, table]
            else:
                table.columns = merge_columns(table.columns or [], item["columns"], False)
                table.missing = 0
            table.description = table.description or item.get("comment", "")[:TABLE_TEXT_MAX]
        for table in known.values():
            table.missing = 1
        await self.repo.save(source, *tables)

    async def list_tables(self, data_source_id: str) -> list[dict]:
        source = await self._get(data_source_id, MANAGE_ACTION)
        rules = await self.repo.list_rules(source.id)
        return [_table_item(table, rules) for table in await self.repo.list_tables(source.id)]

    async def open_tables(self, data_source_id: str, table_ids: Sequence[str]) -> list[dict]:
        """The given tables are open, every other one is closed."""
        source = await self._get(data_source_id, MANAGE_ACTION)
        tables = await self.repo.list_tables(source.id)
        changed: list[Any] = []
        for table in tables:
            changed += self._set_open(source, table, table.id in table_ids)
        if changed:
            await self.repo.save(*changed)
        return await self.list_tables(data_source_id)

    @staticmethod
    def _set_open(source: DataSource, table: DataSourceTable, is_open: bool) -> list[Any]:
        if (table.is_open == 1) == is_open:
            return []
        first, table.is_open = table.is_open == 0, 1 if is_open else 2
        if not first:
            return [table]
        body = RuleBody(
            subjects=[RuleSubject(type="user", id=source.user_id)],
            columns={item["name"]: "visible" for item in table.columns if not item.get("missing")},
        )
        rule = DataSourceRule(
            data_source_id=source.id, tenant_id=source.tenant_id, table_id=table.id, body=body.model_dump()
        )
        return [table, rule]

    async def update_table(self, data_source_id: str, table_id: str, form: TableForm) -> dict:
        source = await self._get(data_source_id, MANAGE_ACTION)
        table = await self._table(source, table_id)
        rows = self._set_open(source, table, form.is_open) if form.is_open is not None else []
        if form.label is not None:
            table.label = form.label
        if form.description is not None:
            table.description = form.description
        if form.columns is not None:
            edits = {item.name: item for item in form.columns}
            table.columns = [
                {**item, "label": edits[item["name"]].label, "description": edits[item["name"]].description}
                if item["name"] in edits
                else item
                for item in table.columns
            ]
        await self.repo.save(*{id(row): row for row in [table, *rows]}.values())
        return _table_item(table, await self.repo.list_rules(source.id))

    # ------------------------------------------------------------- rules --
    async def list_rules(self, data_source_id: str, table_id: str) -> list[dict]:
        source = await self._get(data_source_id, MANAGE_ACTION)
        table = await self._table(source, table_id)
        present = {item["name"] for item in table.columns if not item.get("missing")}
        rules = [rule for rule in await self.repo.list_rules(source.id) if rule.table_id == table_id]
        names = await subject_names([subject for rule in rules for subject in rule.body["subjects"]])
        return [
            {
                "id": rule.id,
                "name": rule.name or "",
                "body": {
                    **rule.body,
                    "subjects": [
                        {**item, "name": names.get((item["type"], item.get("id")), "")}
                        for item in rule.body["subjects"]
                    ],
                },
                "broken": _broken(rule, present),
            }
            for rule in rules
        ]

    async def save_rules(self, data_source_id: str, table_id: str, form: RulesForm) -> list[dict]:
        source = await self._get(data_source_id, MANAGE_ACTION)
        table = await self._table(source, table_id)
        columns = {item["name"]: item for item in table.columns}
        for rule in form.rules:
            for condition in rule.body.conditions:
                column = columns.get(condition.column)
                if column is None or column.get("missing"):
                    raise DataSourceRuleInvalidError(msg=f"字段「{condition.column}」不存在。")
                if column.get("kind") == "other":
                    raise DataSourceRuleInvalidError(msg=f"字段「{condition.column}」的类型不能用于行条件。")
            if unknown := set(rule.body.columns) - set(columns):
                raise DataSourceRuleInvalidError(msg=f"字段「{sorted(unknown)[0]}」不存在。")
        self._require_valid_values(source, table, form)
        own = {rule.id for rule in await self.repo.list_rules(source.id) if rule.table_id == table_id}
        await self.repo.replace_rules(
            table_id,
            [
                DataSourceRule(
                    **({"id": rule.id} if rule.id in own else {}),
                    data_source_id=source.id,
                    tenant_id=source.tenant_id,
                    table_id=table_id,
                    name=rule.name,
                    sort_order=index,
                    body=rule.body.model_dump(mode="json"),
                )
                for index, rule in enumerate(form.rules)
            ],
        )
        if any(item.get("is_new") for item in table.columns):
            table.columns = [{**item, "is_new": False} for item in table.columns]
            await self.repo.save(table)
        return await self.list_rules(data_source_id, table_id)

    @staticmethod
    def _require_valid_values(source: DataSource, table: DataSourceTable, form: RulesForm) -> None:
        """Build each row filter once, so that a value of the wrong type fails here and not in a chat."""
        from bisheng.data_source.domain.services.sql_guard import ColumnView, RowCondition, TableView, view_sql

        kinds = {item["name"]: item.get("kind") or "other" for item in table.columns}
        for rule in form.rules:
            conditions = tuple(
                RowCondition(ColumnView(item.column, kinds[item.column]), item.operator, tuple(item.values))
                for item in rule.body.conditions
                if not item.attribute
            )
            try:
                view_sql(
                    TableView(source.schema_name, table.name, (ColumnView("x", "other"),), conditions), source.db_type
                )
            except ValueError as exc:
                raise DataSourceRuleInvalidError(msg="行条件的取值与字段类型不一致。") from exc

    async def preview(self, data_source_id: str, form: PreviewForm) -> dict:
        """Query one table as somebody else. It is logged under the manager's name (AC-29)."""
        source = await self._get(data_source_id, MANAGE_ACTION)
        service = DataQueryService(self.repo, PlatformGate(PREVIEW_ROWS))
        scope = QueryScope(
            source.id,
            QueryCaller("user", user_id=self.user.user_id, app_type="preview"),
            identity="creator",
            creator_id=form.user_id,
            table_ids=(form.table_id,),
        )
        try:
            table = (await service.access(scope)).tables[0]
            columns = table.view.columns
            names = ", ".join(quote_name(item.name, source.db_type) for item in columns)
            result = await service.execute(scope, f"SELECT {names} FROM {quote_name(table.view.name, source.db_type)}")
        except DataQueryError as exc:
            message = {
                "creator_unavailable": "该用户没有数据源的使用权限，或账号已停用。",
                "no_tables": "该用户不能查看这张表。",
            }.get(exc.reason, exc.message)
            return {"visible": False, "message": message}
        return {
            "visible": True,
            "rule_id": table.rule_id,
            "columns": [{"name": item.name, "masked": item.masked} for item in columns],
            "rows": [[None if cell is None else str(cell) for cell in row] for row in result.rows],
            "truncated": result.truncated,
        }

    # --------------------------------------------------- usages and log --
    async def list_usages(self, data_source_id: str) -> dict:
        source = await self._get(data_source_id, MANAGE_ACTION)
        return {"total": len(await self.repo.list_usages(source.id))}

    async def list_askers(self, data_source_id: str) -> list[dict]:
        source = await self._get(data_source_id, MANAGE_ACTION)
        askers = await self.repo.list_askers(source.id)
        names = await subject_names([{"type": "user", "id": value} for kind, value in askers if kind == "user"])
        items = [
            {"type": kind, "id": value, "name": names.get(("user", value), "") if kind == "user" else ""}
            for kind, value in askers
        ]
        return sorted(items, key=lambda item: (item["type"] != "user", item["type"], item["name"], item["id"] or 0))

    async def page_logs(self, data_source_id: str, page: int, page_size: int, wanted: LogFilter = LogFilter()) -> dict:
        source = await self._get(data_source_id, MANAGE_ACTION)
        rows, total = await self.repo.page_logs(source.id, page, page_size, wanted)
        people = [{"type": "user", "id": value} for row in rows for value in (row.effective_user_id,) if value]
        people += [{"type": "user", "id": row.asker_id} for row in rows if row.asker_type == "user" and row.asker_id]
        names = await subject_names(people)
        rules = {rule.id: rule for rule in await self.repo.list_rules(source.id)}
        tables = {table.id: table.name for table in await self.repo.list_tables(source.id)}
        return {
            "data": [
                {
                    **row.model_dump(exclude={"tenant_id", "data_source_id"}),
                    "asker_name": names.get(("user", row.asker_id), "") if row.asker_type == "user" else "",
                    "effective_user_name": names.get(("user", row.effective_user_id), ""),
                    "rules": [
                        {"table": tables.get(rules[item].table_id, ""), "name": rules[item].name or ""}
                        for item in row.rule_ids or []
                        if item in rules
                    ],
                }
                for row in rows
            ],
            "total": total,
        }


async def subject_names(subjects: Sequence[dict]) -> dict[tuple[str, int | None], str]:
    from bisheng.database.models.department import DepartmentDao
    from bisheng.database.models.group import GroupDao
    from bisheng.user.domain.models.user import UserDao

    ids: dict[str, set[int]] = {"user": set(), "department": set(), "user_group": set()}
    for item in subjects:
        if item.get("id") is not None and item["type"] in ids:
            ids[item["type"]].add(int(item["id"]))
    names: dict[tuple[str, int | None], str] = {}
    if ids["user"]:
        names |= {("user", row.user_id): row.user_name for row in await UserDao.aget_user_by_ids(list(ids["user"]))}
    if ids["department"]:
        rows = await DepartmentDao.aget_by_ids(list(ids["department"]))
        names |= {("department", row.id): row.name for row in rows}
    if ids["user_group"]:
        rows = await GroupDao.aget_group_by_ids(list(ids["user_group"]))
        names |= {("user_group", row.id): row.group_name for row in rows}
    return names


__all__ = ["AVAILABLE_TYPES", "DataSourceService", "merge_columns", "subject_names"]
