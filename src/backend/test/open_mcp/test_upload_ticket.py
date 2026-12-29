"""一次性上传凭证：绑定空间、目录和大小，只能上传一次，不能调用任何其他接口。"""

import json
from importlib import import_module
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from bisheng.bootstrap import open_api_knowledge as oak
from bisheng.common.errcode.open_api import OpenApiScopeMissingError
from bisheng.open_api.domain.context import (
    OpenApiPrincipal,
    reset_current_open_api_principal,
    set_current_open_api_principal,
)
from bisheng.open_api.domain.scopes import OPEN_API_SCOPE_MAP, UPLOAD_ONCE_SCOPE, OpenApiScopeMarker, open_api_scope
from bisheng.open_api.domain.services.access_context import open_api_access_context
from bisheng.open_endpoints.domain.schemas.filelib import OpenUploadTokenRequest
from bisheng.open_mcp import contracts

READ = "knowledge:read"
WRITE = "knowledge:write"
MB = 1024 * 1024


def _principal(scopes, *, credential_id=88, actor_kind="natural_person"):
    person = actor_kind == "natural_person"
    return OpenApiPrincipal(
        credential_id=credential_id,
        actor_kind=actor_kind,
        actor_id=24,
        actor_name="holder",
        tenant_id=9,
        resource_owner_user_id=24,
        scopes=frozenset(scopes),
        authorization_subject_type="user" if person else "service_account",
        authorization_subject_id=24,
        effective_user_id=24 if person else None,
    )


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.ttl = {}
        self.async_connection = SimpleNamespace(getdel=self._getdel, set=self._set)

    async def acluster_nodes(self, _key):
        return None

    async def _set(self, key, value, ex=None):
        assert isinstance(value, str)  # the ticket must be readable JSON, not a pickle
        self.values[key] = value
        self.ttl[key] = ex

    async def _getdel(self, key):
        return self.values.pop(key, None)


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()

    async def get_redis():
        return fake

    monkeypatch.setattr(import_module("bisheng.core.cache.redis_manager"), "get_redis_client", get_redis)
    return fake


# ── 入参 ──


@pytest.mark.parametrize("size", [0, -1, 1024 * MB + 1])
def test_file_size_must_be_between_one_byte_and_ten_megabytes(size):
    with pytest.raises(ValidationError):
        contracts.UploadTokenInput.model_validate({"knowledge_id": 1, "file_size": size})
    with pytest.raises(ValidationError):
        OpenUploadTokenRequest.model_validate({"knowledge_id": 1, "file_size": size})


@pytest.mark.parametrize(
    "payload",
    [
        {"file_size": 5},
        {"knowledge_id": 1},
        {"knowledge_id": 0, "file_size": 5},
        {"knowledge_id": 1, "file_size": 5, "extra": 1},
    ],
)
def test_binding_fields_are_required_and_checked(payload):
    with pytest.raises(ValidationError):
        OpenUploadTokenRequest.model_validate(payload)
    with pytest.raises(ValidationError):
        contracts.UploadTokenInput.model_validate(payload)


def test_binding_accepts_root_and_folder_and_the_upper_size_limit():
    assert OpenUploadTokenRequest.model_validate({"knowledge_id": 1, "file_size": 1024 * MB}).parent_id is None
    assert contracts.UploadTokenInput.model_validate({"knowledge_id": 1, "parent_id": 7, "file_size": 1}).parent_id == 7


def test_upload_scope_is_registered_but_not_issuable_by_admins():
    from bisheng.open_api.domain.scopes import ISSUABLE_OPEN_API_SCOPE_CODES

    assert UPLOAD_ONCE_SCOPE in OPEN_API_SCOPE_MAP
    assert UPLOAD_ONCE_SCOPE not in ISSUABLE_OPEN_API_SCOPE_CODES


# ── 签发 ──


async def _issue(monkeypatch, redis, *, principal, authorize=None, **binding):
    async def default_authorize(_request, _kid, _parent):
        return None

    async def operator():
        return SimpleNamespace(user_id=24)

    issued_calls = []

    async def issue_upload(**kwargs):
        issued_calls.append(kwargs)
        return SimpleNamespace(id=501, plaintext="bs-pat-secret", expires_at=None)

    monkeypatch.setattr("bisheng.open_mcp.application.authorize_upload_binding", authorize or default_authorize)
    monkeypatch.setattr("bisheng.open_endpoints.domain.utils.get_open_api_operator_async", operator)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.personal_token_service.PersonalTokenService.issue_upload",
        issue_upload,
    )
    token = set_current_open_api_principal(principal)
    try:
        return await oak.issue_upload_token(object(), **binding), issued_calls
    finally:
        reset_current_open_api_principal(token)


@pytest.mark.asyncio
async def test_issue_binds_space_folder_and_size_and_returns_them(monkeypatch, redis):
    result, calls = await _issue(
        monkeypatch,
        redis,
        principal=_principal({READ, WRITE}),
        knowledge_id=101,
        parent_id=7,
        file_size=3 * MB,
    )
    assert result["upload_path"] == "/api/v2/filelib/file/101"
    assert result["parent_id"] == 7 and result["max_bytes"] == 3 * MB and result["ttl_seconds"] == 600
    stored = json.loads(redis.values["open_api:upload_ticket:501"])
    assert stored == {"knowledge_id": 101, "parent_id": 7, "max_bytes": 3 * MB}
    assert redis.ttl["open_api:upload_ticket:501"] == 600
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_no_permission_on_the_space_means_nothing_is_issued(monkeypatch, redis):
    async def deny(_request, _kid, _parent):
        raise HTTPException(status_code=403, detail="no upload permission")

    with pytest.raises(HTTPException):
        await _issue(
            monkeypatch,
            redis,
            principal=_principal({READ, WRITE}),
            authorize=deny,
            knowledge_id=101,
            parent_id=None,
            file_size=10,
        )
    assert redis.values == {}


@pytest.mark.asyncio
async def test_an_upload_credential_cannot_issue_another_one(monkeypatch, redis):
    with pytest.raises(HTTPException) as exc:
        await _issue(
            monkeypatch,
            redis,
            principal=_principal({UPLOAD_ONCE_SCOPE}),
            knowledge_id=101,
            parent_id=None,
            file_size=10,
        )
    assert exc.value.status_code == 403 and redis.values == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [0, 1024 * MB + 1])
async def test_issue_rejects_out_of_range_sizes(monkeypatch, redis, size):
    with pytest.raises(HTTPException) as exc:
        await _issue(
            monkeypatch, redis, principal=_principal({READ, WRITE}), knowledge_id=101, parent_id=None, file_size=size
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_only_personal_token_holders_get_an_upload_credential(monkeypatch, redis):
    with pytest.raises(HTTPException):
        await _issue(
            monkeypatch,
            redis,
            principal=_principal({READ, WRITE}, actor_kind="service_account"),
            knowledge_id=101,
            parent_id=None,
            file_size=10,
        )


# ── 使用 ──


def _store(redis, *, kid=101, parent=7, max_bytes=100, credential_id=88):
    redis.values[f"open_api:upload_ticket:{credential_id}"] = json.dumps(
        {"knowledge_id": kid, "parent_id": parent, "max_bytes": max_bytes}
    )


@pytest.mark.asyncio
async def test_matching_upload_is_accepted_once_and_a_second_use_is_refused(redis):
    _store(redis)
    principal = _principal({UPLOAD_ONCE_SCOPE})
    await oak.enforce_upload_ticket(principal, knowledge_id=101, parent_id=7, file_size=100)
    with pytest.raises(HTTPException) as exc:
        await oak.enforce_upload_ticket(principal, knowledge_id=101, parent_id=7, file_size=100)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kid,parent,size",
    [(102, 7, 10), (101, 8, 10), (101, None, 10), (101, 7, 101), (101, 7, None)],
    ids=["other-space", "other-folder", "root-instead-of-folder", "too-large", "no-size"],
)
async def test_any_mismatch_is_refused_and_burns_the_ticket(redis, kid, parent, size):
    _store(redis)
    principal = _principal({UPLOAD_ONCE_SCOPE})
    with pytest.raises(HTTPException) as exc:
        await oak.enforce_upload_ticket(principal, knowledge_id=kid, parent_id=parent, file_size=size)
    assert exc.value.status_code == 403
    # the ticket is gone: even the right request cannot use it now
    with pytest.raises(HTTPException):
        await oak.enforce_upload_ticket(principal, knowledge_id=101, parent_id=7, file_size=10)


@pytest.mark.asyncio
async def test_a_missing_or_expired_ticket_is_refused(redis):
    with pytest.raises(HTTPException) as exc:
        await oak.enforce_upload_ticket(_principal({UPLOAD_ONCE_SCOPE}), knowledge_id=101, parent_id=7, file_size=1)
    assert exc.value.status_code == 403


# ── 凭证只能做上传 ──


def _context(principal, marker, write_enabled=True):
    async def validate(_authorization):
        return principal

    async def get_policy(_tenant_id):
        return SimpleNamespace(enabled=True, data_scope="all_visible", write_enabled=write_enabled)

    return open_api_access_context(
        authorization="Bearer x",
        headers=[],
        marker=marker,
        on_behalf_of=None,
        end_user=None,
        credential_validator=validate,
        settings_obj=SimpleNamespace(open_api=SimpleNamespace(pat_enabled=True)),
        tenant_setting_service=SimpleNamespace(get_policy=get_policy),
    )


@pytest.fixture
def _identity(monkeypatch):
    async def resolve(value, **_kwargs):
        return value

    async def no(*_args):
        return False

    monkeypatch.setattr("bisheng.open_api.domain.services.access_context.resolve_request_identity", resolve)
    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", no)
    monkeypatch.setattr("bisheng.permission.application.relation_api.is_tenant_admin", no)


def _marker(scope, *, also=None, write=False, pat=False):
    return OpenApiScopeMarker(
        scope=scope,
        modes=frozenset({"S", "D"}),
        session=False,
        pat_allowed=pat or write,
        allow_personal_write=write,
        also_scope=also,
    )


@pytest.mark.asyncio
async def test_the_upload_endpoint_accepts_the_upload_credential(_identity):
    marker = _marker(WRITE, also=UPLOAD_ONCE_SCOPE, write=True)
    async with _context(_principal({UPLOAD_ONCE_SCOPE}), marker) as principal:
        assert principal.has_scope(UPLOAD_ONCE_SCOPE)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "marker",
    [
        _marker(READ, pat=True),
        _marker(WRITE, write=True),
        _marker(WRITE, write=True, also=None),
    ],
    ids=["read-endpoints", "other-write-endpoints", "upload-token-issue"],
)
async def test_every_other_endpoint_refuses_the_upload_credential(_identity, marker):
    with pytest.raises(OpenApiScopeMissingError):
        async with _context(_principal({UPLOAD_ONCE_SCOPE}), marker):
            pass


@pytest.mark.asyncio
async def test_switching_writes_off_also_kills_the_upload_credential(_identity):
    marker = _marker(WRITE, also=UPLOAD_ONCE_SCOPE, write=True)
    with pytest.raises(OpenApiScopeMissingError):
        async with _context(_principal({UPLOAD_ONCE_SCOPE}), marker, write_enabled=False):
            pass


@pytest.mark.asyncio
async def test_the_plain_write_path_is_unchanged(_identity):
    marker = _marker(WRITE, also=UPLOAD_ONCE_SCOPE, write=True)
    async with _context(_principal({READ, WRITE}), marker) as principal:
        assert principal.has_scope(WRITE)
    with pytest.raises(OpenApiScopeMissingError):
        async with _context(_principal({READ, WRITE}), marker, write_enabled=False):
            pass


def test_decorator_rejects_an_unknown_also_scope():
    with pytest.raises(ValueError):
        open_api_scope(WRITE, allow_personal_write=True, also_scope="nope")
