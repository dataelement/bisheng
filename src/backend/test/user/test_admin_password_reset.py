"""The HTTP reset endpoint protects every current global super before writes."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from bisheng.common.errcode.admin_scope import AdminScopeUnavailableError
from bisheng.user.domain.models.user import User
from test.user.test_account_login_rules import user_module as user_module


@pytest.fixture
def reset_api(user_module, monkeypatch):
    from bisheng.core.cache import redis_manager
    from bisheng.permission import application as permissions
    from bisheng.user.api import user as api
    from bisheng.user.application import management_subject, policy_bindings

    target = User(user_id=7, user_name="target", password="old-hash")
    actor = SimpleNamespace(user_id=3, user_name="operator", check_groups_admin=lambda _groups: True)
    scope = AsyncMock()
    roles = AsyncMock(return_value=(2,))
    relation = AsyncMock(return_value=False)
    monkeypatch.setattr(management_subject, "require_management_subject", scope)
    monkeypatch.setattr(policy_bindings, "read_management_role_ids", roles)
    monkeypatch.setattr(
        permissions, "get_permission_relation_api", AsyncMock(return_value=SimpleNamespace(check=relation))
    )
    cache = SimpleNamespace(aget=AsyncMock(return_value=1), aset=AsyncMock())
    monkeypatch.setattr(redis_manager, "get_redis_client", AsyncMock(return_value=cache))
    monkeypatch.setattr(api.UserDao, "get_user", Mock(return_value=target))
    write = Mock()
    decrypt = Mock(return_value="new-hash")
    monkeypatch.setattr(api.UserDao, "update_user", write)
    monkeypatch.setattr(api.UserService, "decrypt_md5_password_strict", decrypt)
    monkeypatch.setattr(api.UserGroupDao, "get_user_group", lambda _id: [SimpleNamespace(group_id=9)])
    monkeypatch.setattr(api, "clear_error_password_key", Mock())
    monkeypatch.setattr(api.AuditLogService, "record", Mock())
    monkeypatch.setattr(api.UserService, "decrypt_md5_password", lambda _cipher: "old-hash")
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    app.dependency_overrides[api.LoginUser.get_login_user] = lambda: actor
    return SimpleNamespace(
        app=app,
        actor=actor,
        target=target,
        scope=scope,
        roles=roles,
        relation=relation,
        cache=cache,
        write=write,
        decrypt=decrypt,
    )


async def post(state, path="/api/v1/user/reset_password", **payload):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=state.app), base_url="http://test") as client:
        return await client.post(path, json=payload or {"user_id": 7, "password": "cipher"})


@pytest.mark.parametrize("operator", [3, 7])
@pytest.mark.parametrize("roles,global_relation", [((1,), False), ((), True)])
async def test_super_reset_is_forbidden_for_self_and_others(reset_api, operator, roles, global_relation):
    state = reset_api
    state.actor.user_id = operator
    state.roles.return_value = roles
    state.relation.return_value = global_relation
    response = await post(state)
    assert response.status_code == 403
    assert state.target.password == "old-hash"
    state.write.assert_not_called()
    state.decrypt.assert_not_called()
    state.scope.assert_awaited_once_with(7)
    state.cache.aget.assert_not_awaited()


@pytest.mark.parametrize("disabled", [0, 1])
async def test_ordinary_reset_keeps_group_authorization(reset_api, disabled):
    state = reset_api
    state.target.delete = disabled
    assert (await post(state)).status_code == 200
    assert state.target.password == "new-hash"
    state.write.assert_called_once_with(state.target)


async def test_unprivileged_reset_is_denied_before_decryption(reset_api):
    state = reset_api
    state.actor.check_groups_admin = lambda _groups: False
    assert (await post(state)).status_code == 403
    state.write.assert_not_called()
    state.decrypt.assert_not_called()


async def test_foreign_management_subject_cannot_be_reset(reset_api):
    state = reset_api
    state.scope.side_effect = HTTPException(status_code=403)
    assert (await post(state)).status_code == 403
    state.roles.assert_not_awaited()
    state.write.assert_not_called()


async def test_unavailable_super_qualification_fails_closed(reset_api):
    state = reset_api
    state.relation.side_effect = RuntimeError("permission service unavailable")
    with pytest.raises(AdminScopeUnavailableError):
        await post(state)
    state.write.assert_not_called()
    state.decrypt.assert_not_called()


async def test_super_can_still_change_own_password_with_old_password(reset_api):
    state = reset_api
    state.actor.user_id = 7
    response = await post(state, "/api/v1/user/change_password", password="cipher-old", new_password="cipher-new")
    assert response.status_code == 200
    assert state.target.password == "new-hash"
    state.write.assert_called_once()


async def test_change_password_rejects_wrong_old_password(reset_api, monkeypatch):
    from bisheng.user.api import user as api

    state = reset_api
    state.actor.user_id = 7
    monkeypatch.setattr(api.UserService, "decrypt_md5_password", lambda _cipher: "wrong-hash")
    response = await post(state, "/api/v1/user/change_password", password="wrong", new_password="cipher-new")
    assert response.json()["status_code"] == 10603
    assert state.target.password == "old-hash"
    state.write.assert_not_called()
    state.decrypt.assert_not_called()
