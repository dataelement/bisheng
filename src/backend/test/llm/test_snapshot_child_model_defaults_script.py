"""F005 T028: the upgrade script copies only missing keys, previews by default, and is repeatable.

覆盖 AC: AC-23, AC-30
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts import snapshot_child_model_defaults as script
from test.llm.test_child_model_snapshot import CHILD, ROOT, own, put, world  # noqa: F401
from test.llm.test_tenant_model_pricing import ROOT_PRICE, copies, priced  # noqa: F401

ROOT_SUPER = SimpleNamespace(user_id=1, is_global_super=True, tenant_id=ROOT)


@pytest.fixture
def tenants(monkeypatch, priced):  # noqa: F811
    monkeypatch.setattr(
        script.TenantDao, "aget_by_ids", AsyncMock(return_value=[SimpleNamespace(id=CHILD, tenant_name="Child")])
    )
    return priced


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


async def test_a_partly_configured_child_reports_empty_slots_of_its_own_keys_too(tenants):
    """Seen on test 116: copied keys hid the empty slots of keys the child already had."""
    await put(tenants, CHILD, "evaluation_llm", {"model_id": None})
    preview, _ = await script.snapshot_all(identity=ROOT_SUPER, apply=False)
    applied, _ = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    rerun, _ = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    keys = [[item["key"] for item in report["tenants"][0]["pending"]] for report in (preview, applied, rerun)]
    assert "evaluation_llm" in keys[0] and keys[0] == keys[1] == keys[2]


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


async def test_the_operator_is_loaded_without_a_web_token(monkeypatch):
    """A minted web token is rejected when legacy web tokens are off (seen on test 116)."""
    from scripts import repair_model_sharing as repair

    row = SimpleNamespace(user_id=1, user_name="admin", delete=0, token_version=3)
    monkeypatch.setattr(repair.UserDao, "aget_user", AsyncMock(return_value=row))
    load = AsyncMock(return_value=SimpleNamespace(is_global_super=True, tenant_id=ROOT))
    monkeypatch.setattr(repair.UserPayload, "init_login_user", load)
    monkeypatch.setattr(repair, "AuthJwt", None, raising=False)
    assert (await repair.operator_identity(1)).is_global_super is True
    load.assert_awaited_once_with(
        user_id=1, user_name="admin", tenant_id=ROOT, token_version=3, require_current_super=True
    )
    load.return_value = SimpleNamespace(is_global_super=False, tenant_id=ROOT)
    with pytest.raises(ValueError, match="Root global-super"):
        await repair.operator_identity(1)


async def test_the_script_also_copies_missing_prices_of_every_non_archived_child(tenants):
    """AC-30: the price step runs in the same command; preview writes nothing."""
    preview, code = await script.snapshot_all(identity=ROOT_SUPER, apply=False)
    assert code == 0 and preview["prices"] == [{"tenant_id": CHILD, "copied": [101], "root_price_missing": []}]
    assert await copies(tenants) == {}
    applied, _ = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    assert applied["prices"] == preview["prices"]
    assert await copies(tenants) == {(CHILD, 101): ROOT_PRICE}
    again, _ = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    assert again["prices"] == []


async def test_a_disabled_child_gets_its_settings_too(tenants):
    """A disabled child no longer reads Root's settings either; it must have its own when enabled again."""
    from sqlalchemy import update

    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.database.models.tenant import Tenant

    await put(tenants, ROOT, "workflow_llm", {"model_id": 101})
    async with tenants["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            await session.execute(update(Tenant).where(Tenant.id == CHILD).values(status="disabled"))
    report, code = await script.snapshot_all(identity=ROOT_SUPER, apply=True)
    assert code == 0 and [row["tenant_id"] for row in report["tenants"]] == [CHILD]
    assert (await own(tenants, CHILD, "workflow_llm"))["model_id"] == 101
