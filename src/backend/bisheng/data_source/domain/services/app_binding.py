"""How an application refers to a data source: the saved form, and who may change it."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlmodel import col, delete, select

from bisheng.common.errcode.data_source import (
    DataSourceIdentityForbiddenError,
    DataSourceNotFoundError,
    DataSourceRuleInvalidError,
)
from bisheng.data_source.domain.models.data_source import DataSourceUsage
from bisheng.data_source.domain.services.data_query_service import QueryScope
from bisheng.data_source.domain.services.identity import QueryCaller

NODE_PARAM = "sql_agent"
NODE_MODE = "data_source"
_NODE_FIELDS = ("data_source_id", "data_source_name", "table_ids", "identity")


class DataSourceBinding(BaseModel):
    data_source_id: str = Field(min_length=1, max_length=32)
    # Written by the server, so a co-editor without access can still see what is bound (AC-51).
    data_source_name: str = ""
    # None: every table the effective identity can see (AC-64).
    table_ids: list[str] | None = Field(default=None, min_length=1, max_length=500)
    identity: Literal["user", "creator"] = "user"

    def scope(self, caller: QueryCaller, creator_id: int | None) -> QueryScope:
        tables = None if self.table_ids is None else tuple(self.table_ids)
        return QueryScope(self.data_source_id, caller, self.identity, creator_id, tables)


def parse_binding(value: Any) -> DataSourceBinding | None:
    if not value:
        return None
    try:
        return DataSourceBinding.model_validate(value)
    except ValidationError as exc:
        raise DataSourceRuleInvalidError(msg="The data source setting is invalid") from exc


def node_binding(param: Any) -> DataSourceBinding | None:
    """A node saved before F017 has no ``mode`` and stays on its own connection (AC-47)."""
    if not isinstance(param, dict) or not param.get("open") or param.get("mode") != NODE_MODE:
        return None
    binding = parse_binding({key: param[key] for key in _NODE_FIELDS if key in param})
    if binding is None:
        raise DataSourceRuleInvalidError(msg="The data source setting is invalid")
    return binding


def _is_draft(param: dict) -> bool:
    """Switched on, nothing chosen yet. It can be saved, and it cannot run: ``node_binding`` refuses it."""
    return param.get("open") and param.get("mode") == NODE_MODE and not param.get("data_source_id")


def _wider(new: DataSourceBinding, old: DataSourceBinding) -> bool:
    if old.table_ids is None:
        return False
    return new.table_ids is None or not set(new.table_ids) <= set(old.table_ids)


async def check_binding(
    user, creator_id: int, new: DataSourceBinding | None, old: DataSourceBinding | None
) -> DataSourceBinding | None:
    """Raise unless this editor may save ``new`` over ``old`` (AC-42, AC-50, AC-51)."""
    if new is None:
        return None
    same_source = old is not None and old.data_source_id == new.data_source_id
    if new.identity == "creator" and user.user_id != creator_id:
        # A co-editor must not turn the creator's rights into a way to read more data.
        if not same_source or old.identity != "creator" or _wider(new, old):
            raise DataSourceIdentityForbiddenError()
    if same_source:
        return new.model_copy(update={"data_source_name": old.data_source_name})
    from bisheng.data_source.domain.services.data_source_service import DataSourceService

    for item in await DataSourceService(user).list_selectable():
        if item["id"] == new.data_source_id:
            return new.model_copy(update={"data_source_name": item["name"]})
    raise DataSourceNotFoundError()


def _node_params(graph: dict | None):
    for node in (graph or {}).get("nodes") or []:
        data = node.get("data") or {}
        if data.get("type") != "agent":
            continue
        for group in data.get("group_params") or []:
            for param in group.get("params") or []:
                if param.get("key") == NODE_PARAM and isinstance(param.get("value"), dict):
                    yield data.get("id", node.get("id")), param


async def normalize_graph(user, creator_id: int, graph: dict, old_graph: dict | None) -> dict:
    """Check every node and keep only the settings of its chosen connection mode (AC-52)."""
    result = deepcopy(graph)
    before = {node_id: param["value"] for node_id, param in _node_params(old_graph)}
    for node_id, param in _node_params(result):
        value = param["value"]
        if "mode" not in value:
            continue
        if value["mode"] != NODE_MODE:
            param["value"] = {key: item for key, item in value.items() if key not in _NODE_FIELDS}
            continue
        kept = {"open": bool(value.get("open")), "mode": NODE_MODE}
        new = None if _is_draft(value) else node_binding(value)
        if new is not None:
            old = before.get(node_id) or {}
            checked = await check_binding(user, creator_id, new, None if _is_draft(old) else node_binding(old))
            kept |= checked.model_dump()
        param["value"] = kept
    return result


def graph_bindings(graph: dict | None) -> dict[Any, DataSourceBinding]:
    found = (
        (node_id, node_binding(param["value"]))
        for node_id, param in _node_params(graph)
        if not _is_draft(param["value"])
    )
    return {node_id: binding for node_id, binding in found if binding is not None}


def asks_as_creator(resource) -> bool:
    """Whether the application lets everyone who opens it query with its creator's rights (AC-45)."""
    if hasattr(resource, "data_source_config"):
        bindings = [parse_binding(resource.data_source_config)]
    else:
        bindings = list(graph_bindings(getattr(resource, "data", None)).values())
    return any(item is not None and item.identity == "creator" for item in bindings)


async def normalize_preview(session, workflow_id: str, graph: dict, editor, version_id: int | None = None) -> dict:
    """A debug run executes the graph the browser sent, so it needs the same check as a save (AC-42)."""
    if not graph_bindings(graph):
        return graph
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.workflow.domain.repositories.workflow_version_repository import WorkflowVersionRepository

    root = await WorkflowVersionRepository.aget_root(session, workflow_id, get_current_tenant_id())
    if version_id is not None:
        saved = await WorkflowVersionRepository.aget_version(session, root, version_id)
    else:
        saved = max(await WorkflowVersionRepository.alist_versions(session, root), key=lambda v: v.id, default=None)
    return await normalize_graph(editor, root.user_id, graph, saved.data if saved else None)


def reset_identity(graph: dict | None) -> dict | None:
    """A copy asks with the rights of whoever uses it (AC-43)."""
    for _, param in _node_params(graph):
        if param["value"].get("identity") == "creator":
            param["value"]["identity"] = "user"
    return graph


async def sync_workflow_usage(session, root) -> None:
    """Every version that can still be published counts as a reference."""
    from bisheng.workflow.domain.repositories.workflow_version_repository import WorkflowVersionRepository

    versions = (
        # A locking read: a snapshot read here could miss a version saved just before the root was locked.
        [] if root.is_delete else await WorkflowVersionRepository.alist_versions(session, root, for_update=True)
    )
    ids = {item.data_source_id for version in versions for item in graph_bindings(version.data).values()}
    await replace_usage(session, "workflow", root.id, ids)


async def replace_usage(session, app_type: str, app_id: str, data_source_ids) -> None:
    """Runs in the transaction that saves the application, so the two never disagree.

    The caller holds the row lock of the application, so its earlier saves are committed.
    """
    wanted = set(data_source_ids)
    # A session of its own: the snapshot of ``session`` may be older than that lock.
    async with type(session)(session.bind) as reader:
        saved = await reader.exec(
            select(DataSourceUsage.id, DataSourceUsage.data_source_id).where(
                col(DataSourceUsage.app_type) == app_type, col(DataSourceUsage.app_id) == app_id
            )
        )
        current = {data_source_id: row_id for row_id, data_source_id in saved.all()}
    # Delete by primary key, and only what exists: a DELETE that finds no row locks an index gap
    # in MySQL, and two applications saved at once then deadlock on their INSERTs.
    stale = [row_id for data_source_id, row_id in current.items() if data_source_id not in wanted]
    if stale:
        await session.exec(delete(DataSourceUsage).where(col(DataSourceUsage.id).in_(stale)))
    session.add_all(
        DataSourceUsage(data_source_id=item, app_type=app_type, app_id=app_id) for item in sorted(wanted - set(current))
    )
