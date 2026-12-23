"""Who may save which data source on an application, and what is kept (T013)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.data_source import (
    DataSourceIdentityForbiddenError,
    DataSourceNotFoundError,
    DataSourceRuleInvalidError,
)
from bisheng.data_source.domain.services import app_binding
from bisheng.data_source.domain.services.app_binding import (
    DataSourceBinding,
    check_binding,
    node_binding,
    normalize_graph,
    parse_binding,
)
from bisheng.workflow.domain.services.read_projection import workflow_copy_graph

CREATOR, EDITOR = SimpleNamespace(user_id=1), SimpleNamespace(user_id=2)
OLD_NODE = {"open": True, "database_engine": "mysql", "db_username": "u", "db_password": "p",
            "db_address": "h:3306", "db_name": "d"}  # fmt: skip


@pytest.fixture(autouse=True)
def usable(monkeypatch):
    """User 1 can use s1 and s2, user 2 only s2."""
    granted = {1: ["s1", "s2"], 2: ["s2"]}

    async def selectable(self):
        return [{"id": item, "name": f"name-{item}"} for item in granted[self.user.user_id]]

    from bisheng.data_source.domain.services.data_source_service import DataSourceService

    monkeypatch.setattr(DataSourceService, "list_selectable", selectable)


def bind(source="s1", identity="user", tables=None):
    return DataSourceBinding(data_source_id=source, identity=identity, table_ids=tables)


async def test_only_a_usable_source_can_be_selected():
    assert (await check_binding(CREATOR, 1, bind("s1"), None)).data_source_name == "name-s1"
    with pytest.raises(DataSourceNotFoundError):
        await check_binding(EDITOR, 1, bind("s1"), None)
    # The co-editor may keep or remove what is already there (AC-51).
    old = bind("s1").model_copy(update={"data_source_name": "kept"})
    forged = bind("s1").model_copy(update={"data_source_name": "forged"})
    assert (await check_binding(EDITOR, 1, forged, old)).data_source_name == "kept"
    assert await check_binding(EDITOR, 1, None, old) is None


@pytest.mark.parametrize(
    "new, old, allowed",
    [
        (bind("s2", "creator"), None, False),
        (bind("s1", "creator"), bind("s1"), False),
        (bind("s2", "creator"), bind("s1", "creator"), False),
        (bind("s1", "creator"), bind("s1", "creator"), True),
        (bind("s1", "creator", ["a"]), bind("s1", "creator", ["a", "b"]), True),
        (bind("s1", "creator", ["a", "c"]), bind("s1", "creator", ["a", "b"]), False),
        (bind("s1", "creator"), bind("s1", "creator", ["a"]), False),
        (bind("s1", "user"), bind("s1", "creator"), True),
    ],
)
async def test_co_editor_cannot_widen_the_creators_rights(new, old, allowed):
    assert await check_binding(CREATOR, 1, new, old)
    if allowed:
        assert await check_binding(EDITOR, 1, new, old)
    else:
        with pytest.raises(DataSourceIdentityForbiddenError):
            await check_binding(EDITOR, 1, new, old)


@pytest.mark.parametrize("value", [{"data_source_id": "s1", "table_ids": []}, {"identity": "user"},
                                   {"data_source_id": "s1", "identity": "admin"}])  # fmt: skip
def test_broken_setting_is_refused_instead_of_meaning_everything(value):
    with pytest.raises(DataSourceRuleInvalidError):
        parse_binding(value)
    with pytest.raises(DataSourceRuleInvalidError):
        node_binding({"open": True, "mode": "data_source", **value})


# ---------------------------------------------------------------- workflow
def graph(value):
    params = [{"key": "sql_agent", "type": "sql_config", "value": value}]
    return {"nodes": [{"id": "n1", "data": {"id": "n1", "type": "agent", "group_params": [{"params": params}]}}]}


def value_of(item):
    return item["nodes"][0]["data"]["group_params"][0]["params"][0]["value"]


async def test_node_saved_before_f017_is_untouched():
    assert node_binding(OLD_NODE) is None
    assert await normalize_graph(EDITOR, 1, graph(OLD_NODE), None) == graph(OLD_NODE)


async def test_only_the_chosen_mode_is_kept():
    both = {**OLD_NODE, "data_source_id": "s1", "table_ids": None, "identity": "user"}
    saved = value_of(await normalize_graph(CREATOR, 1, graph({**both, "mode": "data_source"}), None))
    assert saved == {"open": True, "mode": "data_source", "data_source_id": "s1", "data_source_name": "name-s1",
                     "table_ids": None, "identity": "user"}  # fmt: skip
    saved = value_of(await normalize_graph(CREATOR, 1, graph({**both, "mode": "manual"}), None))
    assert saved == {**OLD_NODE, "mode": "manual"}


async def test_node_switched_off_and_on_counts_as_a_new_choice():
    on = {"open": True, "mode": "data_source", "data_source_id": "s1", "identity": "creator"}
    off = value_of(await normalize_graph(EDITOR, 1, graph({**on, "open": False}), graph(on)))
    assert off == {"open": False, "mode": "data_source"}
    with pytest.raises(DataSourceIdentityForbiddenError):
        await normalize_graph(EDITOR, 1, graph(on), graph(off))


async def test_node_without_a_source_is_a_draft_that_cannot_run():
    draft = {"open": True, "mode": "data_source", "db_password": "p"}
    saved = await normalize_graph(CREATOR, 1, graph(draft), graph(draft))
    value = saved["nodes"][0]["data"]["group_params"][0]["params"][0]["value"]
    assert value == {"open": True, "mode": "data_source"}
    assert app_binding.graph_bindings(saved) == {}
    with pytest.raises(DataSourceRuleInvalidError):
        node_binding(value)


def test_guest_link_knows_when_the_app_asks_as_its_creator():
    node = {"open": True, "mode": "data_source", "data_source_id": "s1", "identity": "creator"}
    assert app_binding.asks_as_creator(SimpleNamespace(data=graph(node)))
    assert not app_binding.asks_as_creator(SimpleNamespace(data=graph({**node, "identity": "user"})))
    assert not app_binding.asks_as_creator(SimpleNamespace(data=graph(OLD_NODE)))
    assert app_binding.asks_as_creator(SimpleNamespace(data_source_config=bind("s1", "creator").model_dump()))
    assert not app_binding.asks_as_creator(SimpleNamespace(data_source_config=None))


def test_copy_asks_with_the_rights_of_its_user():
    source = graph({"open": True, "mode": "data_source", "data_source_id": "s1", "identity": "creator"})
    assert value_of(workflow_copy_graph(source))["identity"] == "user"
    assert value_of(source)["identity"] == "creator"


async def test_debug_run_is_checked_against_the_saved_version(monkeypatch):
    from bisheng.workflow.domain.repositories import workflow_version_repository as repository

    saved = graph({"open": True, "mode": "data_source", "data_source_id": "s1", "identity": "user"})
    repo = repository.WorkflowVersionRepository
    monkeypatch.setattr(repo, "aget_root", AsyncMock(return_value=SimpleNamespace(id="w1", user_id=1)))
    monkeypatch.setattr(repo, "alist_versions", AsyncMock(return_value=[SimpleNamespace(id=1, data=saved)]))
    sent = graph({**value_of(saved), "identity": "creator"})
    with pytest.raises(DataSourceIdentityForbiddenError):
        await app_binding.normalize_preview(None, "w1", sent, EDITOR)
    assert await app_binding.normalize_preview(None, "w1", sent, CREATOR)
    assert await app_binding.normalize_preview(None, "w1", graph(OLD_NODE), EDITOR) == graph(OLD_NODE)
