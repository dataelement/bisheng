"""Explicit IDs preserve both colliding skill packages (AC-18, AC-21, AC-29)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.assistant.domain.schemas.runtime import SkillBindingSummary
from bisheng.common.errcode.assistant import AssistantSkillUnavailableError
from bisheng.core.context.tenant import current_tenant_id
from bisheng.linsight.application.assistant_skills import AssistantSkillsPort
from bisheng.linsight.domain.services.assistant_skills import AssistantSkillsMiddleware


def skill(number=1, *, owner=0, enabled=True, digest="v1", name="sheet"):
    return SimpleNamespace(
        id=number,
        tenant_id=101,
        owner_user_id=owner,
        enabled=enabled,
        content_hash=digest,
        name=name,
        display_name=f"Skill {number}",
        description="Make a spreadsheet",
        source="manual",
    )


def binding(number=1, *, owner=0):
    return SkillBindingSummary(
        skill_id=number, name=f"Skill {number}", kind="personal" if owner else "tenant", owner_user_id=owner
    )


@pytest.fixture
def port(tmp_path):
    rows = {1: skill(), 2: skill(2, owner=10)}
    repository = SimpleNamespace(aget_many=AsyncMock(side_effect=lambda ids: {i: rows[i] for i in ids if i in rows}))
    root = tmp_path / "bundles"
    for number in rows:
        path = root / str(number)
        (path / "scripts").mkdir(parents=True)
        (path / "SKILL.md").write_text(
            "---\nname: sheet\ndescription: Make a spreadsheet\n---\nRead skills/sheet/scripts/run.py"
        )
        (path / "scripts/run.py").write_text(f"print({number})")
    store = SimpleNamespace(
        materialize=lambda tenant, name, digest, owner_user_id=0: root / ("2" if owner_user_id else "1")
    )
    token = current_tenant_id.set(101)
    try:
        yield AssistantSkillsPort(repository=repository, store=store), rows
    finally:
        current_tenant_id.reset(token)


async def test_resolve_does_not_require_runner_personal_visibility(port, monkeypatch):
    service, _ = port
    monkeypatch.setattr(service, "candidates", AsyncMock(side_effect=AssertionError("runtime candidate filtering")))
    snapshots = await service.resolve_bindings([binding(2, owner=10)], source_tenant_id=101)
    assert snapshots[0].owner_user_id == 10


async def test_selection_status_reports_real_bound_state_without_loading_bundles(port):
    service, rows = port
    rows[1].enabled = False
    states = await service.binding_states([binding(1), binding(2, owner=10), binding(3)], source_tenant_id=101)
    assert [item.status for item in states] == ["disabled", "enabled", "deleted"]
    assert states[1].owner_user_id == 10


async def test_editor_candidates_keep_same_named_tenant_and_own_personal_ids(port, monkeypatch):
    from bisheng.linsight.domain.services.user_skills import SkillAvailabilityRepository
    from bisheng.permission.application import business_authorization

    service, rows = port
    service.repository.alist_candidates = AsyncMock(return_value=list(rows.values()))
    monkeypatch.setattr(SkillAvailabilityRepository, "disabled_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(
        business_authorization,
        "batch_check_business_actions",
        AsyncMock(return_value={"1": {"visible"}, "2": {"visible"}}),
    )
    assert [item.skill_id for item in await service.candidates(SimpleNamespace(user_id=10))] == [1, 2]


async def test_same_name_packages_keep_ids_and_original_bytes(port):
    service, _ = port
    snapshots = await service.resolve_bindings([binding(), binding(2, owner=10)], source_tenant_id=101)
    backend = SimpleNamespace(skill_files={}, skill_aliases={}, ambiguous_skills={})
    await service.materialize_bindings(snapshots, backend)
    assert "skills/by-id/1/sheet/SKILL.md" in backend.skill_files
    assert "skills/by-id/2/sheet/SKILL.md" in backend.skill_files
    assert backend.ambiguous_skills == {"sheet": [1, 2]}
    assert "skills/sheet" not in backend.skill_aliases
    text = AssistantSkillsMiddleware(snapshots).render()
    assert "/skills/by-id/1/sheet/SKILL.md" in text and "/skills/by-id/2/sheet/SKILL.md" in text
    assert "Read skills/sheet/scripts/run.py" in backend.skill_files["skills/by-id/1/sheet/SKILL.md"].read_text()


async def test_unique_skill_has_unchanged_canonical_alias(port):
    service, _ = port
    snapshots = await service.resolve_bindings([binding()], source_tenant_id=101)
    backend = SimpleNamespace(skill_files={}, skill_aliases={}, ambiguous_skills={})
    await service.materialize_bindings(snapshots, backend)
    assert backend.skill_aliases == {"skills/sheet": "skills/by-id/1/sheet"}


async def test_next_run_resolves_current_content_hash(port):
    service, rows = port
    first = await service.resolve_bindings([binding()], source_tenant_id=101)
    rows[1].content_hash = "v2"
    second = await service.resolve_bindings([binding()], source_tenant_id=101)
    assert first[0].content_hash == "v1" and second[0].content_hash == "v2"


@pytest.mark.parametrize("owner", [0, 10])
@pytest.mark.parametrize("deleted", [False, True])
async def test_any_invalid_binding_stops_complete_collection(port, owner, deleted):
    service, rows = port
    rows[2] = skill(2, owner=owner, enabled=False)
    if deleted:
        del rows[2]
    with pytest.raises(AssistantSkillUnavailableError) as caught:
        await service.resolve_bindings([binding(), binding(2, owner=owner)], source_tenant_id=101)
    assert caught.value.kwargs["kind"] == ("personal" if owner else "tenant")
    assert caught.value.kwargs["status"] == ("deleted" if deleted else "disabled")
    assert caught.value.kwargs["skill_name"] == "Skill 2"


async def test_changed_owner_never_rebinds_personal_skill(port):
    service, rows = port
    rows[2].owner_user_id = 99
    with pytest.raises(AssistantSkillUnavailableError):
        await service.resolve_bindings([binding(2, owner=10)], source_tenant_id=101)


async def test_unchanged_reference_survives_empty_editor_candidates(port, monkeypatch):
    service, _ = port
    candidates = AsyncMock(return_value=[])
    monkeypatch.setattr(service, "candidates", candidates)
    selected = await service.validate_new_bindings([2], SimpleNamespace(user_id=7), [binding(2, owner=10)])
    assert selected[0].owner_user_id == 10
    candidates.assert_not_awaited()
    with pytest.raises(AssistantSkillUnavailableError):
        await service.validate_new_bindings([1], SimpleNamespace(user_id=7), [])
