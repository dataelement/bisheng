"""The public change-password endpoint must not be an unlimited password oracle."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.common.errcode.user import UserPasswordExpireError, UserPasswordMaxTryError, UserValidateError
from bisheng.user.api import user as user_api


def _user(**kw):
    base = dict(user_id=7, user_name="alice", password="old", delete=0, password_update_time=None)
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def api(monkeypatch):
    svc = user_api.UserService
    monkeypatch.setattr(svc, "decrypt_md5_password", lambda raw: raw)
    monkeypatch.setattr(svc, "decrypt_md5_password_strict", lambda raw: raw)
    monkeypatch.setattr(svc, "_audit_login_failure", Mock())
    monkeypatch.setattr(svc, "_audit_auto_forbid", Mock())
    monkeypatch.setattr(svc, "_home_tenant_id", Mock(return_value=5))
    monkeypatch.setattr(user_api.UserDao, "update_user", Mock())
    monkeypatch.setattr(user_api, "clear_error_password_key", Mock())
    record = Mock()
    monkeypatch.setattr("bisheng.api.services.audit_log.AuditLogService.record", record)
    return SimpleNamespace(svc=svc, record=record, monkeypatch=monkeypatch)


async def _call(api, found, judge):
    api.monkeypatch.setattr(user_api.UserDao, "aget_by_external_id", AsyncMock(return_value=found))
    api.monkeypatch.setattr(api.svc, "judge_user_password", judge)
    return await user_api.change_password_public(
        request=Mock(), person_id="alice", password="guess", new_password="new"
    )


async def test_wrong_password_goes_through_the_login_failure_counter(api):
    judge = AsyncMock(side_effect=UserValidateError())
    resp = await _call(api, _user(), judge)
    assert resp.status_code == UserValidateError.Code
    judge.assert_awaited_once()
    api.svc._audit_login_failure.assert_called_once()
    user_api.UserDao.update_user.assert_not_called()


async def test_lockout_is_audited_and_raised(api):
    with pytest.raises(UserPasswordMaxTryError):
        await _call(api, _user(), AsyncMock(side_effect=UserPasswordMaxTryError()))
    api.svc._audit_auto_forbid.assert_called_once()
    user_api.UserDao.update_user.assert_not_called()


async def test_expired_password_may_still_be_replaced(api):
    resp = await _call(api, _user(), AsyncMock(side_effect=UserPasswordExpireError()))
    assert resp.status_code == 200
    user_api.UserDao.update_user.assert_called_once()
    api.record.assert_called_once()
    # Unauthenticated request: the success row names the user's home tenant explicitly.
    assert api.record.call_args.kwargs["tenant_id"] == 5
    assert api.record.call_args.kwargs["operator_tenant_id"] == 5


@pytest.mark.parametrize("found", [None, _user(delete=1)])
async def test_unknown_or_disabled_account_is_rejected_without_checking_password(api, found):
    judge = AsyncMock()
    resp = await _call(api, found, judge)
    assert resp.status_code == UserValidateError.Code
    judge.assert_not_awaited()
