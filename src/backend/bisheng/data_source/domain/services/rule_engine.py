"""Turn stored rules into the tables, rows and columns one person may see."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from bisheng.data_source.domain.models.data_source import DataSourceRule, DataSourceTable
from bisheng.data_source.domain.schemas.rule import RuleBody
from bisheng.data_source.domain.services.identity import PersonFacts
from bisheng.data_source.domain.services.sql_guard import ColumnView, RowCondition, TableView


@dataclass(frozen=True, slots=True)
class VisibleTable:
    table: DataSourceTable
    rule_id: str
    view: TableView


def _matches(body: RuleBody, person: PersonFacts) -> bool:
    for subject in body.subjects:
        if subject.type == "everyone":
            return True
        if subject.type == "user" and subject.id == person.user_id:
            return True
        if subject.type == "user_group" and subject.id in person.group_ids:
            return True
        if subject.type == "department" and (
            subject.id in person.department_ids or (subject.include_children and subject.id in person.ancestor_ids)
        ):
            return True
    return False


def _view(schema: str, table: DataSourceTable, body: RuleBody, person: PersonFacts) -> TableView | None:
    """None when the rule names a column that is gone: the table is then closed (spec §3)."""
    present = {item["name"]: item for item in table.columns if not item.get("missing")}

    def column(name: str) -> ColumnView:
        return ColumnView(name, present[name].get("kind") or "other", body.columns.get(name) == "masked")

    visible = tuple(column(name) for name in present if body.columns.get(name) in ("visible", "masked"))
    if not visible or any(item.column not in present for item in body.conditions):
        return None
    conditions, no_rows = [], False
    for item in body.conditions:
        values = tuple(item.values)
        if item.attribute:
            values = person.attributes.get(item.attribute, ())
            # A person without the attribute gets no rows and no other rule (AC-25).
            no_rows = no_rows or not values
        conditions.append(RowCondition(column(item.column), item.operator, values))
    return TableView(schema, table.name, visible, tuple(conditions), body.match == "any", no_rows)


def visible_tables(
    schema: str,
    tables: Iterable[DataSourceTable],
    rules: Iterable[DataSourceRule],
    person: PersonFacts,
    table_ids: Iterable[str] | None = None,
) -> list[VisibleTable]:
    """Only the first matching rule of a table counts, for everyone, administrators included."""
    selected = None if table_ids is None else set(table_ids)
    by_table: dict[str, list[DataSourceRule]] = {}
    for rule in sorted(rules, key=lambda item: item.sort_order):
        by_table.setdefault(rule.table_id, []).append(rule)
    result = []
    for table in tables:
        if table.is_open != 1 or table.missing or (selected is not None and table.id not in selected):
            continue
        for rule in by_table.get(table.id, ()):
            body = RuleBody.model_validate(rule.body)
            if _matches(body, person):
                view = _view(schema, table, body, person)
                if view is not None:
                    result.append(VisibleTable(table, rule.id, view))
                break
    return result
