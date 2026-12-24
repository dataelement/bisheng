"""F006 (T109): ``WorkStationService`` after tool usage modes moved onto the tool groups.

Covers: a new child-tenant category gets the fresh-install usage mode (decision 15),
saving the workbench config keeps the stored ``tools`` so the upgrade plan does not
change (decision 16), and the Open API whitelist follows use permission, not the
workbench config or personal switches (decision 6).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import Session, select

from bisheng.api.v1.schemas import WorkstationConfig
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id
from bisheng.tool.domain.models.gpts_tools import GptsToolsType
from bisheng.workstation.domain.models.tenant_workstation_config import TenantWorkstationConfig
from bisheng.workstation.domain.services import capability_usage_mode_backfill as backfill
from bisheng.workstation.domain.services.workstation_service import WorkStationService

from .test_capability_usage_mode_backfill import CHILD, GROUPS, IDS, ROOT, _config, _group, _modes
from .test_capability_usage_mode_backfill import db as db  # the shared sqlite fixture

# The backfill fixture stubs the copy; the copy test below runs the real one.
_REAL_COPY = WorkStationService.__dict__["acopy_root_builtin_tools_to_tenant"]

pytestmark = pytest.mark.real_auto_enabled


def test_the_entry_injection_helpers_are_gone():
    for name in (
        "auto_enabled_tool_ids",
        "aauto_enabled_tool_ids",
        "_auto_enabled_tool_keys_from",
        "awith_auto_enabled_tools",
    ):
        assert not hasattr(WorkStationService, name)


# -- decision 15: fresh modes on copied categories ------------------------------------------------------


@pytest.fixture
def copy_db(db, monkeypatch):
    monkeypatch.setattr(WorkStationService, "acopy_root_builtin_tools_to_tenant", _REAL_COPY)
    monkeypatch.setattr("bisheng.workstation.domain.services.workstation_service.settings.openfga.enabled", False)
    monkeypatch.setattr(
        "bisheng.dsh.domain.repositories.tool_pricing.ToolPricingRepository.acopy_for_child_tools", AsyncMock()
    )
    return db


def _child_modes(db, tenant_id):
    with Session(db.sync) as session, bypass_tenant_filter():
        rows = session.exec(select(GptsToolsType).where(GptsToolsType.tenant_id == tenant_id)).all()
        return {row.name: (row.default_checked, row.auto_enabled) for row in rows}


async def test_new_categories_get_fresh_modes_and_existing_ones_keep_theirs(copy_db):
    db, new_tenant = copy_db, 3
    with Session(db.sync) as session, bypass_tenant_filter():
        # The root admin changed both groups away from the fresh-install modes.
        for group_id, flags in ((GROUPS[ROOT]["code"], (0, 0)), (GROUPS[ROOT]["web"], (0, 1))):
            row = session.get(GptsToolsType, group_id)
            row.default_checked, row.auto_enabled = flags
            session.add(row)
        # The new tenant already has a category named like the root's tianyancha one.
        session.add(GptsToolsType(id=90, name="天眼查", is_preset=1, tenant_id=new_tenant, default_checked=1))
        session.commit()

    await WorkStationService.acopy_root_builtin_tools_to_tenant(new_tenant)

    assert _child_modes(db, new_tenant) == {"代码执行器": (0, 1), "联网搜索": (1, 0), "天眼查": (1, 0)}


def test_fresh_modes_match_the_seed():
    import pathlib

    seed = pathlib.Path(backfill.__file__).resolve().parents[3] / "database/data/t_gpts_tools_type.json"
    rows = {row["id"]: row for row in json.loads(seed.read_text(encoding="utf-8"))}
    assert (rows[6].get("default_checked", 0), rows[6].get("auto_enabled", 0)) == (0, 1)
    assert (rows[16].get("default_checked", 0), rows[16].get("auto_enabled", 0)) == (1, 0)
    assert backfill.FRESH_TOOL_GROUP_MODES == {"bisheng_code_interpreter": "auto", "web_search": "default"}


# -- decision 16: saving keeps the stored tools ------------------------------------------------------------


@pytest.fixture
def save_db(db, monkeypatch):
    monkeypatch.setattr(WorkStationService, "get_daily_chat_config_with_meta", AsyncMock(return_value=(None,)))
    return db


def _stored(db, tenant_id):
    with Session(db.sync) as session, bypass_tenant_filter():
        row = session.exec(
            select(TenantWorkstationConfig).where(TenantWorkstationConfig.tenant_id == tenant_id)
        ).first()
        return json.loads(row.value) if row else None


async def _save_as(tenant_id, **fields):
    token = current_tenant_id.set(tenant_id)
    try:
        await WorkStationService.update_daily_chat_config(WorkstationConfig(**fields))
    finally:
        current_tenant_id.reset(token)


@pytest.mark.parametrize(
    "case",
    ["own_list", "own_null", "own_empty", "inherited_list", "inherited_null", "never_saved_root", "never_saved_child"],
)
async def test_one_save_leaves_the_upgrade_plan_unchanged(save_db, case):
    db = save_db
    tenant = CHILD if case.startswith(("inherited", "never_saved_child")) else ROOT
    lists = {
        "list": [_group(ROOT, "code", auto=True, children=["code"]), _group(ROOT, "tyc", children=["tyc1"])],
        "null": None,
        "empty": [],
    }
    stored_web = {"enabled": False}
    if case.startswith(("own", "inherited")):
        _config(db, ROOT, {"tools": lists[case.split("_")[1]], "webSearch": stored_web})
    before = await backfill.plan_tenant(tenant)

    # The admin page sends no tools. A tenant's own web search switch is its to change (pitfall 13),
    # so only the tenants that had no row of their own send a different one.
    sent_web = stored_web if case.startswith("own") else {"enabled": True, "tool": "bing"}
    await _save_as(tenant, tools=None, webSearch=sent_web)

    after = await backfill.plan_tenant(tenant)
    assert (_modes(after), after.clean_tool_ids, after.skipped) == (
        _modes(before),
        before.clean_tool_ids,
        before.skipped,
    )
    stored = _stored(db, tenant)
    if case.startswith("own"):
        assert stored["tools"] == lists[case.split("_")[1]]
    elif case == "inherited_list":
        # The child's own copies, not the root's ids.
        assert [(group["id"], [c["id"] for c in group["children"]]) for group in stored["tools"]] == [
            (GROUPS[CHILD]["code"], [IDS[CHILD]["code"]]),
            (GROUPS[CHILD]["tyc"], [IDS[CHILD]["tyc1"]]),
        ]
        assert stored["webSearch"] == stored_web  # the root's raw value
    elif case == "inherited_null":
        assert (stored["tools"], stored["webSearch"]) == (None, stored_web)
    else:
        assert {child["tool_key"] for group in stored["tools"] for child in group["children"]} == {
            "web_search",
            "bisheng_code_interpreter",
        }


async def test_tools_sent_by_an_old_admin_page_are_ignored(save_db):
    _config(save_db, ROOT, {"tools": [_group(ROOT, "tyc", children=["tyc1"])]})

    await _save_as(ROOT, tools=[_group(ROOT, "api", auto=True, children=["api1"])])

    assert _stored(save_db, ROOT)["tools"] == [_group(ROOT, "tyc", children=["tyc1"])]


# -- decision 6: Open API whitelist ---------------------------------------------------------------------


def _row(group_id, name, mode, children):
    default_checked, auto_enabled = {"optional": (0, 0), "default": (1, 0), "auto": (0, 1)}[mode]
    return SimpleNamespace(
        id=group_id,
        name=name,
        description="",
        is_preset=1,
        default_checked=default_checked,
        auto_enabled=auto_enabled,
        children=[
            SimpleNamespace(id=tool_id, name=key, tool_key=key, desc="", is_delete=deleted)
            for tool_id, key, deleted in children
        ],
    )


async def test_open_api_whitelist_is_every_permitted_group_with_its_mode(monkeypatch):
    visible = [
        _row(1, "代码执行器", "auto", [(11, "bisheng_code_interpreter", 0)]),
        _row(2, "天眼查", "optional", [(21, "tyc_a", 0), (22, "tyc_b", 1)]),
        _row(3, "知识库检索", "optional", [(31, "bisheng_knowledge_search", 0)]),
    ]
    get_tool_list = AsyncMock(return_value=visible)
    monkeypatch.setattr(
        "bisheng.tool.domain.services.tool.ToolServices",
        lambda login_user: SimpleNamespace(get_tool_list=get_tool_list),
    )
    monkeypatch.setattr("bisheng.dsh.domain.services.model_catalog.user_workbench_models", AsyncMock(return_value=[]))
    config_read = AsyncMock(side_effect=AssertionError("the workbench config is not the whitelist source"))
    monkeypatch.setattr(WorkStationService, "get_daily_chat_config", config_read)
    switches = AsyncMock(side_effect=AssertionError("personal switches do not apply to the Open API"))
    monkeypatch.setattr(
        "bisheng.tool.domain.services.user_availability.UserToolAvailabilityService.explicit_states", switches
    )

    result = await WorkStationService.get_open_api_daily_config(SimpleNamespace(user_id=7))

    get_tool_list.assert_awaited_once_with(action="visible", include_management=False)
    assert [(group["id"], group["usage_mode"], [c["id"] for c in group["children"]]) for group in result["tools"]] == [
        (1, "auto", [11]),
        (2, "optional", [21]),
    ]
    assert result["models"] == []
