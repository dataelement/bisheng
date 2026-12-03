from types import SimpleNamespace

import pytest

from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.public_endpoints import PublicGuestAccessDisabledError
from bisheng.core.context.tenant import get_current_tenant_id, get_visible_tenant_ids
from bisheng.permission.application.identity import get_current_permission_actor
from bisheng.public_endpoints.domain.services import guest_link, guest_policy
from bisheng.public_endpoints.domain.services.guest_link import AppGuestLink, GuestLinkPatchRequest


@pytest.fixture
def operators(monkeypatch):
    state = SimpleNamespace(
        link=AppGuestLink(),
        share=True,
        users={
            uid: SimpleNamespace(user_id=uid, user_name=name, delete=int(uid == 11))
            for uid, name in [
                (1, "super"),
                (7, "tenant-admin"),
                (8, "member"),
                (9, "foreign-admin"),
                (10, "inactive"),
                (11, "deleted"),
            ]
        },
        memberships={
            (uid, 23): SimpleNamespace(status="inactive" if uid == 10 else "active") for uid in [1, 7, 8, 10, 11]
        },
        super_ids={1},
        tenant_admins={(7, 23), (9, 24)},
    )

    async def user(user_id):
        return state.users.get(user_id)

    async def users(user_ids):
        return [state.users[uid] for uid in user_ids if uid in state.users]

    async def membership(user_id, tenant_id):
        return state.memberships.get((user_id, tenant_id))

    async def current_people(user_ids):
        result = {}
        for user_id in user_ids:
            person = state.users.get(user_id)
            member = state.memberships.get((user_id, 23))
            live = person is not None and not person.delete and member is not None and member.status == "active"
            result[user_id] = (person, "active" if live else "inactive", 23 if live else None)
        return result

    async def tenant_users(tenant_id, **kwargs):
        assert tenant_id == 23
        keyword = kwargs.get("keyword")
        rows = [
            {"user_id": uid, "user_name": state.users[uid].user_name}
            for (uid, tid), row in state.memberships.items()
            if tid == tenant_id and row.status == "active" and (not keyword or keyword in state.users[uid].user_name)
        ]
        return rows, len(rows)

    async def roles(_role_ids):
        return [SimpleNamespace(user_id=uid) for uid in state.super_ids]

    async def is_super(user_id, **_kwargs):
        return user_id in state.super_ids

    async def is_tenant_admin(user_id, tenant_id):
        return (user_id, tenant_id) in state.tenant_admins

    async def effective_roles(user_id, *, expected_home_tenant_id):
        assert user_id in state.users
        return SimpleNamespace(is_identity_admin=False, role_ids=[7], home_tenant_id=expected_home_tenant_id)

    async def resource(_resource_type, resource_id):
        return SimpleNamespace(tenant_id=23), 23, "Demo", resource_id

    async def published_resource(_resource_type, _resource_id):
        return SimpleNamespace(tenant_id=23)

    async def load_link(*_args, **_kwargs):
        return state.link

    async def save_link(_resource_type, _resource_id, link, *, updated_by):
        assert updated_by == 7
        state.link = link

    async def default_operator():
        return True, 8

    async def config(_key):
        return {"enable_guest_access": True, "user": 8}

    async def business_action(_login_user, *, action, **_kwargs):
        return action == "visible" or (action == "share" and state.share)

    monkeypatch.setattr(guest_link.UserDao, "aget_user", user)
    monkeypatch.setattr(guest_link.UserDao, "aget_user_by_ids", users)
    monkeypatch.setattr(guest_link.UserTenantDao, "aget_user_tenant", membership)
    monkeypatch.setattr(guest_link.UserTenantDao, "aget_tenant_users", tenant_users)
    monkeypatch.setattr(guest_link, "read_current_person_records", current_people)
    monkeypatch.setattr(guest_link.UserRoleDao, "aget_roles_user", roles)
    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", is_super)
    monkeypatch.setattr("bisheng.permission.application.relation_api.is_tenant_admin", is_tenant_admin)
    monkeypatch.setattr("bisheng.role.application.effective_roles.load_effective_roles", effective_roles)
    monkeypatch.setattr(guest_link, "_load_resource", resource)
    monkeypatch.setattr(guest_link, "load_app_guest_link", load_link)
    monkeypatch.setattr(guest_link, "save_app_guest_link", save_link)
    monkeypatch.setattr(guest_link, "_system_default_operator", default_operator)
    monkeypatch.setattr(guest_link, "check_business_action", business_action)
    monkeypatch.setattr(guest_policy, "load_app_guest_link", load_link)
    monkeypatch.setattr(guest_policy, "_load_published_resource", published_resource)
    monkeypatch.setattr(guest_policy, "settings", SimpleNamespace(aget_from_db=config))
    monkeypatch.setattr(guest_policy, "read_current_person_records", current_people)
    return state


@pytest.mark.parametrize("resource_type", ["workflow", "assistant"])
async def test_search_includes_tenant_admin(operators, resource_type):
    login_user = SimpleNamespace(user_id=7)
    data = await guest_link.get_guest_link_settings(login_user, resource_type, "app-1", keyword="tenant-admin")
    assert {row["user_id"] for row in data["candidates"]} == {7, 8}


@pytest.mark.parametrize("resource_type", ["workflow", "assistant"])
async def test_tenant_admin_can_be_saved_and_used(operators, resource_type):
    login_user = SimpleNamespace(user_id=7)
    data = await guest_link.patch_guest_link_settings(
        login_user, resource_type, "app-1", GuestLinkPatchRequest(user_id=7)
    )
    assert operators.link.user_id == 7
    assert data["operator_user_id"] == 7
    assert data["follow_system_default"] is False
    assert data["warnings"]["operator_is_admin"] is True
    assert data["warnings"]["operator_inactive"] is False

    async with guest_policy.public_execution(resource_type, "app-1") as execution:
        actor = get_current_permission_actor()
        assert execution.operator.user_id == 7
        assert actor.fga_subject == "user:7"
        assert actor.super_admin is False
        assert actor.tenant_admin_tenant_ids == frozenset({23})
        assert get_current_tenant_id() == 23
        assert get_visible_tenant_ids() == frozenset({23})

    assert get_current_permission_actor() is None
    assert get_current_tenant_id() is None


async def test_candidates_keep_members_and_exclude_new_super_and_inactive_accounts(operators):
    candidates = await guest_link._candidate_users(23, pinned_ids=set())
    assert {row["user_id"] for row in candidates} == {7, 8}


async def test_regular_member_remains_selectable_without_admin_warning(operators):
    data = await guest_link.patch_guest_link_settings(
        SimpleNamespace(user_id=7), "workflow", "app-1", GuestLinkPatchRequest(user_id=8)
    )
    assert operators.link.user_id == 8
    assert data["warnings"]["operator_is_admin"] is False


@pytest.mark.parametrize(
    "user_id", [1, 9, 10, 11, 999], ids=["super", "foreign-admin", "inactive", "deleted", "missing"]
)
async def test_new_operator_rejects_ineligible_accounts(operators, user_id):
    with pytest.raises(UnAuthorizedError):
        await guest_link.patch_guest_link_settings(
            SimpleNamespace(user_id=7), "workflow", "app-1", GuestLinkPatchRequest(user_id=user_id)
        )
    assert operators.link.user_id is None


async def test_setting_admin_still_requires_share_permission(operators):
    operators.share = False
    with pytest.raises(UnAuthorizedError):
        await guest_link.patch_guest_link_settings(
            SimpleNamespace(user_id=7), "workflow", "app-1", GuestLinkPatchRequest(user_id=7)
        )
    assert operators.link.user_id is None


@pytest.mark.parametrize("membership", [None, SimpleNamespace(status="inactive")], ids=["removed", "inactive"])
async def test_saved_admin_losing_membership_is_rejected_at_execution(operators, membership):
    operators.link = AppGuestLink(user_id=7)
    operators.memberships[(7, 23)] = membership
    with pytest.raises(PublicGuestAccessDisabledError) as caught:
        async with guest_policy.public_execution("workflow", "app-1"):
            pytest.fail("An inactive operator must not execute")
    assert caught.value.code == 26403
    assert get_current_tenant_id() is None


async def test_privilege_lookup_failure_does_not_allow_new_operator(operators, monkeypatch):
    async def unavailable(_user_id, **_kwargs):
        raise RuntimeError("identity lookup unavailable")

    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", unavailable)
    with pytest.raises(UnAuthorizedError):
        await guest_link._validate_new_operator(7, 23)
