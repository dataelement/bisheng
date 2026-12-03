"""F005 T022: unshare impact preview.

覆盖 AC: AC-10, AC-11, AC-12
"""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

import bisheng.llm.domain.services.llm as llm_module  # noqa: F401  (import order: breaks a known cycle)
from bisheng.common.errcode.llm_tenant import LLMModelNotAccessibleError
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.llm.application import child_model_snapshot
from bisheng.llm.application import model_sharing_preview as subject
from bisheng.resource_reference import disclosure_composition
from bisheng.resource_reference.application.source_disclosure import SourceDisclosure
from bisheng.resource_reference.domain.repositories import reference_hint_repository
from bisheng.tenant.domain.services.resource_share_service import ResourceShareService
from bisheng.utils import http_middleware

SERVER = 7


def hint(tenant_id, source_type, source_id):
    return SimpleNamespace(tenant_id=tenant_id, source_type=source_type, source_id=source_id, source_version="1")


@pytest.fixture
def world(monkeypatch):
    state = {
        "super": True,
        "active": [101, 202, 303],
        "shared": [101, 202, 900],
        "hints": [],
        "pruned": {101: [child_model_snapshot.ClearedSlot("workflow_llm", "model_id", 71, "m-71")]},
        "hint_tenants": [],
        "disclosed_in": [],
    }

    async def is_super(user_id):
        return state["super"]

    async def server(server_id):
        return SimpleNamespace(id=server_id, tenant_id=1)

    async def models(server_ids):
        return [SimpleNamespace(id=71), SimpleNamespace(id=72)]

    async def active(root_id=1):
        return state["active"]

    async def tenants(ids):
        return [SimpleNamespace(id=item, tenant_name=f"t{item}") for item in ids]

    async def shared(object_type, object_id):
        return state["shared"]

    async def prune(child_id, server_id, *, login_user, dry_run=False):
        assert dry_run is True and server_id == SERVER
        return state["pruned"].get(child_id, [])

    class Hints:
        async def aread(self, session, targets):
            assert [target.target_id for target in targets] == ["71", "72"]
            state["hint_tenants"].append(get_current_tenant_id())
            if isinstance(state["hints"], Exception):
                raise state["hints"]
            return state["hints"]

    class Runtime:
        async def adisclose_sources(self, session, *, identity, source_keys):
            state["disclosed_in"].append(get_current_tenant_id())
            return tuple(SourceDisclosure(key, f"name-{key.source_id}", None, None) for key in source_keys)

    @asynccontextmanager
    async def session():
        yield object()

    monkeypatch.setattr(http_middleware, "_check_is_global_super", is_super)
    monkeypatch.setattr(subject.LLMDao, "aget_server_by_id", server)
    monkeypatch.setattr(subject.LLMDao, "aget_model_by_server_ids", models)
    monkeypatch.setattr(subject.TenantDao, "aget_children_ids_active", active)
    monkeypatch.setattr(subject.TenantDao, "aget_by_ids", tenants)
    monkeypatch.setattr(ResourceShareService, "list_sharing_children", shared)
    monkeypatch.setattr(child_model_snapshot, "aprune_unshared_model_defaults", prune)
    monkeypatch.setattr(reference_hint_repository, "ReferenceHintRepository", Hints)
    monkeypatch.setattr(disclosure_composition, "get_runtime", lambda: Runtime())
    monkeypatch.setattr(subject, "get_async_db_session", session)
    return state


async def preview(child_ids):
    return await subject.apreview_sharing_change(
        identity=SimpleNamespace(user_id=9), server_id=SERVER, child_ids=child_ids
    )


async def test_only_active_children_that_lose_the_provider_are_reported(world):
    world["hints"] = [
        hint(101, "assistant", "a1"),
        hint(101, "assistant", "a1"),
        hint(101, "workflow_version", "w1"),
        hint(101, "model_default", "workflow_llm"),
        hint(202, "knowledge", "k1"),
    ]
    result = await preview([202])
    assert result["check_complete"] is True
    assert [entry["tenant_id"] for entry in result["removed"]] == [101]
    entry = result["removed"][0]
    assert entry["tenant_name"] == "t101"
    assert entry["cleared_slots"] == [
        {"key": "workflow_llm", "slot_key": "model_id", "model_id": 71, "model_name": "m-71"}
    ]
    # Same source counted once; other tenants and settings rows are left out.
    assert entry["source_counts"] == {"assistant": 1, "workflow_version": 1}
    assert [source["name"] for source in entry["sources"]] == ["name-a1", "name-w1"]
    # Names are read in the child's own view.
    assert world["hint_tenants"] == [101] and world["disclosed_in"] == [101]


async def test_adding_children_only_reports_nothing(world):
    assert await preview([101, 202, 303]) == {"server_id": SERVER, "removed": [], "check_complete": True}


async def test_an_unavailable_index_still_reports_the_cleared_slots(world):
    world["hints"] = TimeoutError()
    result = await preview([])
    assert result["check_complete"] is False
    assert [entry["tenant_id"] for entry in result["removed"]] == [101, 202]
    assert result["removed"][0]["cleared_slots"] and result["removed"][0]["source_counts"] == {}


@pytest.mark.parametrize("child_ids", [[404], [1]])
async def test_a_child_that_is_not_an_active_child_is_rejected(world, child_ids):
    with pytest.raises(LLMModelNotAccessibleError):
        await preview(child_ids)


async def test_only_the_root_super_admin_may_preview(world):
    world["super"] = False
    with pytest.raises(LLMModelNotAccessibleError):
        await preview([])
