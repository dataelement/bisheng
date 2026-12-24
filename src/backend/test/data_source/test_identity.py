from types import SimpleNamespace as Row

import pytest

from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.data_source.domain.models.data_source import DataSourceRule, DataSourceTable
from bisheng.data_source.domain.schemas.rule import RuleBody
from bisheng.data_source.domain.services.identity import (
    IdentityRefusedError,
    QueryCaller,
    build_person,
    effective_user_id,
)
from bisheng.data_source.domain.services.rule_engine import visible_tables

OWNER = 900
PERSON = SessionSubject.natural_person(tenant_id=1, user_id=7)
SERVICE = SessionSubject.service_account(
    tenant_id=1, service_account_id=5, resource_owner_user_id=OWNER, external_user_id="x"
)
GUEST = SessionSubject.public_v3(tenant_id=1, operator_user_id=OWNER, resource_id="app")


@pytest.mark.parametrize(
    "subject,identity,expected",
    [
        (PERSON, "user", 7),
        (PERSON, "creator", 42),
        (SERVICE, "user", "user_required"),
        (SERVICE, "creator", 42),
        (GUEST, "user", "login_required"),
        (GUEST, "creator", 42),
    ],
)
def test_effective_user(subject, identity, expected):
    caller = QueryCaller.from_subject(subject)
    if isinstance(expected, int):
        assert effective_user_id(caller, identity, 42) == expected
        return
    with pytest.raises(IdentityRefusedError) as error:
        effective_user_id(caller, identity, 42)
    assert error.value.reason == expected


def test_missing_creator_is_refused():
    with pytest.raises(IdentityRefusedError):
        effective_user_id(QueryCaller.from_subject(PERSON), "creator", None)


def person(user_id=7, employee="E7"):
    return build_person(
        Row(user_id=user_id, user_name="lin", external_id=employee),
        [Row(id=30, path="/1/20/30/", name="华东一部", external_id="", dept_id="BS@30")],
        [Row(id=4, group_name="分析组")],
    )


def table(**extra):
    columns = [{"name": name, "kind": "text"} for name in ("id", "region", "phone")]
    values = {"is_open": 1, "missing": 0, "columns": columns, **extra}
    return DataSourceTable(id="t1", data_source_id="d", name="orders", **values)


def rule(ident, order, subject, **body):
    body = {"subjects": [subject], "columns": {"id": "visible"}, **body}
    return DataSourceRule(id=ident, data_source_id="d", table_id="t1", sort_order=order, body=body)


EVERYONE = {"type": "everyone"}


@pytest.mark.parametrize(
    "subject,hit",
    [
        (EVERYONE, True),
        ({"type": "user", "id": 7}, True),
        ({"type": "user", "id": 8}, False),
        ({"type": "user_group", "id": 4}, True),
        ({"type": "department", "id": 30}, True),
        ({"type": "department", "id": 20}, True),
        ({"type": "department", "id": 20, "include_children": False}, False),
        ({"type": "department", "id": 30, "include_children": False}, True),
        ({"type": "department", "id": 31}, False),
        ({"type": "department", "id": 3}, False),
    ],
)
def test_subjects(subject, hit):
    assert bool(visible_tables("app", [table()], [rule("r", 0, subject)], person())) is hit


def test_only_the_first_matching_rule_counts():
    rules = [
        rule("second", 2, EVERYONE, columns={"id": "visible", "phone": "visible"}),
        rule("other", 0, {"type": "user", "id": 8}),
        rule("first", 1, {"type": "user", "id": 7}, columns={"phone": "masked"}),
    ]
    (found,) = visible_tables("app", [table()], rules, person())
    assert found.rule_id == "first"
    assert [(column.name, column.masked) for column in found.view.columns] == [("phone", True)]


def test_no_rule_closed_table_and_unselected_table_are_invisible():
    everyone = [rule("r", 0, EVERYONE)]
    assert visible_tables("app", [table()], [], person()) == []
    assert visible_tables("app", [table(is_open=0)], everyone, person()) == []
    assert visible_tables("app", [table(missing=1)], everyone, person()) == []
    assert visible_tables("app", [table()], everyone, person(), table_ids=[]) == []
    assert visible_tables("app", [table()], everyone, person(), table_ids=["t2"]) == []
    assert len(visible_tables("app", [table()], everyone, person(), table_ids=["t1"])) == 1


def test_attribute_values_and_missing_attribute():
    condition = {"column": "region", "operator": "eq", "attribute": "employee_id"}
    first = rule("first", 0, EVERYONE, all_rows=False, conditions=[condition], match="any")
    fallback = rule("fallback", 1, EVERYONE)
    (found,) = visible_tables("app", [table()], [first, fallback], person())
    assert found.view.conditions[0].values == ("E7",) and not found.view.no_rows
    (found,) = visible_tables("app", [table()], [first, fallback], person(employee=None))
    assert found.rule_id == "first" and found.view.no_rows
    codes = {"column": "region", "operator": "in", "attribute": "department_code"}
    (found,) = visible_tables("app", [table()], [rule("r", 0, EVERYONE, all_rows=False, conditions=[codes])], person())
    assert found.view.conditions[0].values == ("BS@30",)


def test_rule_on_a_column_that_is_gone_closes_the_table():
    columns = [{"name": "id", "kind": "text"}, {"name": "region", "kind": "text", "missing": True}]
    condition = {"column": "region", "operator": "eq", "values": ["华东"]}
    rules = [rule("r", 0, EVERYONE, all_rows=False, conditions=[condition]), rule("next", 1, EVERYONE)]
    assert visible_tables("app", [table(columns=columns)], rules, person()) == []


@pytest.mark.parametrize(
    "change",
    [
        {"subjects": []},
        {"subjects": [{"type": "user"}]},
        {"all_rows": False},
        {"conditions": [{"column": "id", "operator": "eq", "values": [1]}]},
        {"all_rows": False, "conditions": [{"column": "id", "operator": "eq", "attribute": "group_name"}]},
        {"all_rows": False, "conditions": [{"column": "id", "operator": "eq", "values": [1, 2]}]},
        {"all_rows": False, "conditions": [{"column": "id", "operator": "is_null", "values": [1]}]},
        {"all_rows": False, "conditions": [{"column": "id", "operator": "in", "values": []}]},
    ],
)
def test_invalid_rule_is_refused(change):
    with pytest.raises(ValueError):
        RuleBody.model_validate({"subjects": [EVERYONE], **change})
