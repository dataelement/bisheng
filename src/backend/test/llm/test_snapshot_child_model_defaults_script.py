"""F005 T028: the upgrade script copies only missing keys, previews by default, and is repeatable.

覆盖 AC: AC-23
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts import snapshot_child_model_defaults as script
from test.llm.test_child_model_snapshot import CHILD, ROOT, own, put, world  # noqa: F401

ROOT_SUPER = SimpleNamespace(user_id=1, is_global_super=True, tenant_id=ROOT)


@pytest.fixture
def tenants(monkeypatch, world):  # noqa: F811
    monkeypatch.setattr(script.TenantDao, "aget_children_ids_active", AsyncMock(return_value=[CHILD]))
    monkeypatch.setattr(
        script.TenantDao, "aget_by_ids", AsyncMock(return_value=[SimpleNamespace(id=CHILD, tenant_name="Child")])
    )
    return world


async def test_preview_reports_without_writing_and_apply_writes_the_same_result(tenants):
    await put(tenants, ROOT, "workflow_llm", {"model_id": 101})
    await put(tenants, CHILD, "evaluation_llm", {"model_id": 301})

    preview, code = await script.snapshot_all(identity=ROOT_SUPER, apply=False)
    assert code == 0 and preview["applied"] is False
    row = preview["tenants"][0]
    assert row["tenant_name"] == "Child" and "evaluation_llm" not in row["copied_keys"]
    assert "workflow_llm" in row["copied_keys"]
    assert await own(tenants, CHILD, "workflow_llm") is None and tenants["saved"] == []

    applied, code = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    assert code == 0 and applied["tenants"][0]["copied_keys"] == row["copied_keys"]
    assert applied["tenants"][0]["pending"] == row["pending"]
    assert (await own(tenants, CHILD, "workflow_llm"))["model_id"] == 101
    # A key the child already configured is never touched.
    assert (await own(tenants, CHILD, "evaluation_llm"))["model_id"] == 301


async def test_running_apply_again_writes_nothing_and_still_lists_empty_slots(tenants):
    first, _ = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    saves = len(tenants["saved"])
    report, code = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    assert code == 0 and report["tenants"][0]["copied_keys"] == []
    assert report["tenants"][0]["pending"] == first["tenants"][0]["pending"] != []
    assert len(tenants["saved"]) == saves


@pytest.mark.parametrize(
    "identity",
    [
        SimpleNamespace(user_id=2, is_global_super=False, tenant_id=ROOT),
        SimpleNamespace(user_id=3, is_global_super=True, tenant_id=CHILD),
    ],
)
async def test_an_operator_that_is_not_the_root_super_admin_is_refused(tenants, identity):
    with pytest.raises(ValueError, match="Root global-super"):
        await script.snapshot_all(identity=identity, apply=True)
    assert tenants["saved"] == []


def test_the_operator_is_required():
    with pytest.raises(SystemExit):
        script.build_parser().parse_args(["--apply"])
    assert script.build_parser().parse_args(["--operator-user-id", "1"]).apply is False


async def test_one_failing_tenant_is_reported_and_sets_the_exit_code(tenants, monkeypatch):
    from bisheng.llm.application import child_model_snapshot

    monkeypatch.setattr(child_model_snapshot, "amissing_model_keys", AsyncMock(side_effect=ConnectionError()))
    report, code = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    assert code == script.EXIT_FAILED_TENANTS and report["tenants"][0]["error"] == "ConnectionError"
