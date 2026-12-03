"""F005 T020: a Root provider is shared with exactly the chosen children.

覆盖 AC: AC-02, AC-04, AC-05, AC-06, AC-07, AC-09, AC-13
"""

import pytest
import sqlalchemy as sa

from bisheng.common.errcode.knowledge import KnowledgeOperationPlanChangedError
from bisheng.common.errcode.llm_tenant import LLMModelNotAccessibleError
from bisheng.core.context.tenant import bypass_tenant_filter, management_tenant_scope
from bisheng.database.models.tenant import Tenant
from bisheng.llm.application import child_model_snapshot
from bisheng.llm.domain.models.model_sharing_intent import ModelSharingIntent
from test.knowledge_unification import test_model_delete_plan_application as actual
from test.knowledge_unification import test_model_deletion_application as native_business
from test.knowledge_unification.test_model_provider_sharing_writers import install_sharing

business = native_business.business
impact = actual.impact
model_owner_tenant = actual.model_owner_tenant
ready = actual.ready
removal_session = actual.removal_session


def receivers(client):
    return sorted(int(subject.split(":")[1]) for subject, relation, _ in client.rows if relation == "shared_with")


async def intent(factory):
    async with factory() as session:
        with bypass_tenant_filter():
            row = (await session.execute(sa.select(ModelSharingIntent))).scalars().one_or_none()
    return None if row is None else (row.enabled, row.version)


@pytest.fixture
def pruned():
    return []


async def install(business, monkeypatch, calls):
    """The sharing app, with the settings prune recorded instead of run."""
    share = await install_sharing(business, monkeypatch)

    async def prune(child_id, server_id, *, login_user, dry_run=False):
        calls.append((child_id, server_id))
        return []

    monkeypatch.setattr(child_model_snapshot, "aprune_unshared_model_defaults", prune)
    return share


async def test_the_list_is_the_actual_receiver_set_and_removed_children_are_pruned(business, monkeypatch, pruned):
    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        assert await share.aset_shared_children(identity=user, server_id=2, child_ids=[101]) == [101]
        assert receivers(client) == [101] and (await intent(factory))[0] is True
        assert pruned == [(202, 2)]
        pruned.clear()
        assert await share.aset_shared_children(identity=user, server_id=2, child_ids=[202]) == [202]
        assert receivers(client) == [202]
        assert pruned == [(101, 2)]


async def test_an_empty_list_unshares_everyone(business, monkeypatch, pruned):
    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    client.rows = {("tenant:101", "shared_with", "llm_server:2"), ("tenant:202", "shared_with", "llm_server:2")}
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        assert await share.aset_shared_children(identity=user, server_id=2, child_ids=[]) == []
        assert receivers(client) == [] and (await intent(factory))[0] is False
        assert sorted(pruned) == [(101, 2), (202, 2)]


async def test_an_inactive_receiver_keeps_its_share(business, monkeypatch, pruned):
    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    client.rows = {("tenant:202", "shared_with", "llm_server:2")}
    async with factory() as session:
        async with session.begin():
            await session.execute(sa.update(Tenant).where(Tenant.id == 202).values(status="disabled"))
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        assert await share.aset_shared_children(identity=user, server_id=2, child_ids=[101]) == [101, 202]
        assert receivers(client) == [101, 202]
        assert pruned == []


async def test_a_form_that_still_lists_an_inactive_receiver_is_accepted(business, monkeypatch, pruned):
    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    client.rows = {("tenant:202", "shared_with", "llm_server:2")}
    async with factory() as session:
        async with session.begin():
            await session.execute(sa.update(Tenant).where(Tenant.id == 202).values(status="disabled"))
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        assert await share.aset_shared_children(identity=user, server_id=2, child_ids=[101, 202]) == [101, 202]
        assert receivers(client) == [101, 202]


@pytest.mark.parametrize("child_ids", [[999], [1], [101, 101], ["101"]])
async def test_an_unknown_or_malformed_child_is_rejected_without_any_change(business, monkeypatch, pruned, child_ids):
    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        with pytest.raises((LLMModelNotAccessibleError, KnowledgeOperationPlanChangedError)):
            await share.aset_shared_children(identity=user, server_id=2, child_ids=child_ids)
        assert receivers(client) == [] and await intent(factory) is None and pruned == []


async def test_a_disabled_child_cannot_be_newly_selected(business, monkeypatch, pruned):
    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    async with factory() as session:
        async with session.begin():
            await session.execute(sa.update(Tenant).where(Tenant.id == 202).values(status="disabled"))
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        with pytest.raises(LLMModelNotAccessibleError):
            await share.aset_shared_children(identity=user, server_id=2, child_ids=[202])
        assert receivers(client) == []


async def test_the_legacy_switch_still_means_all_or_none(business, monkeypatch, pruned):
    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        await share.aset_sharing(identity=user, server_id=2, enabled=True)
        assert receivers(client) == [101, 202] and pruned == []
        await share.aset_sharing(identity=user, server_id=2, enabled=False)
        assert receivers(client) == [] and (await intent(factory))[0] is False
        assert sorted(pruned) == [(101, 2), (202, 2)]


async def test_a_failed_list_command_is_recovered_and_records_the_frozen_receivers(business, monkeypatch, pruned):
    from bisheng.dsh.domain.services import shared_model_visibility as receiver

    factory, _, _, _, client = business
    share = await install(business, monkeypatch, pruned)
    original = receiver.initialize_shared_model_visibility

    async def unavailable(*args, **kwargs):
        raise ConnectionError("receiver unavailable after projection")

    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        monkeypatch.setattr(receiver, "initialize_shared_model_visibility", unavailable)
        with pytest.raises(ConnectionError):
            await share.aset_shared_children(identity=user, server_id=2, child_ids=[101])
        assert receivers(client) == [101] and await intent(factory) is None
        assert (await share.apending_plan(identity=user, server_id=2))["operation"] == "model_share_server"
        monkeypatch.setattr(receiver, "initialize_shared_model_visibility", original)
        assert await share.aset_shared_children(identity=user, server_id=2, child_ids=[101]) == [101]
        assert (await intent(factory))[0] is True
        assert await share.apending_plan(identity=user, server_id=2) is None


async def test_prune_failure_surfaces_and_the_next_save_completes_it(business, monkeypatch):
    _, _, _, _, client = business
    share = await install(business, monkeypatch, [])
    client.rows = {("tenant:101", "shared_with", "llm_server:2")}
    calls = []

    async def flaky(child_id, server_id, *, login_user, dry_run=False):
        calls.append(child_id)
        if len(calls) == 1:
            raise ConnectionError("settings store unavailable")
        return []

    monkeypatch.setattr(child_model_snapshot, "aprune_unshared_model_defaults", flaky)
    with management_tenant_scope(1), actual.native.actor(super_admin=True) as user:
        actual.web(user)
        with pytest.raises(ConnectionError):
            await share.aset_shared_children(identity=user, server_id=2, child_ids=[])
        assert receivers(client) == []
        await share.aset_shared_children(identity=user, server_id=2, child_ids=[])
        assert calls == [101, 202, 101, 202]
