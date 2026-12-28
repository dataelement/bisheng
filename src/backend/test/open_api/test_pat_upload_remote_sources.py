"""个人令牌调用 HTTP 上传时，只能传文件本身，不能让服务器去抓网址或带回调地址。

背景（代码审查）：HTTP 上传路由的 file_url 会让服务器请求任意网址，甚至读服务器本地路径，
没有 MCP 路径那样的域名白名单、HTTPS、公网地址检查；callback_url 还会让工作进程向任意地址回发请求。
个人令牌是最低信任的凭据，不能拿到这两个能力。服务账号不受影响。
"""

import pytest

from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_endpoints.api.endpoints import filelib
from test.open_api.test_file_upload_validation import assert_no_file_side_effects, upload, upload_api  # noqa: F401

pytestmark = pytest.mark.usefixtures("configured_upload_type_source")


def _principal(actor_kind):
    person = actor_kind == "natural_person"
    return OpenApiPrincipal(
        credential_id=1,
        actor_kind=actor_kind,
        actor_id=2,
        actor_name="caller",
        tenant_id=3,
        resource_owner_user_id=2,
        scopes=frozenset({"knowledge:read", "knowledge:write"}),
        authorization_subject_type="user" if person else "service_account",
        authorization_subject_id=2,
        effective_user_id=2 if person else None,
    )


# ── 判断函数 ──


@pytest.mark.parametrize(
    ("file_url", "callback_url"),
    [("https://example.test/a.txt", None), (None, "https://example.test/hook"), ("/etc/passwd", None)],
)
def test_a_personal_token_may_not_send_a_file_url_or_a_callback_url(monkeypatch, file_url, callback_url):
    monkeypatch.setattr(filelib, "get_current_open_api_principal", lambda: _principal("natural_person"))

    with pytest.raises(Exception) as exc:
        filelib._reject_remote_sources_for_personal_token(file_url=file_url, callback_url=callback_url)

    assert getattr(exc.value, "status_code", None) == 400


def test_a_personal_token_may_upload_the_file_itself(monkeypatch):
    monkeypatch.setattr(filelib, "get_current_open_api_principal", lambda: _principal("natural_person"))

    filelib._reject_remote_sources_for_personal_token(file_url=None, callback_url=None)


@pytest.mark.parametrize("actor_kind", ["service_account", None])
def test_service_accounts_and_unknown_callers_keep_the_existing_behaviour(monkeypatch, actor_kind):
    principal = _principal(actor_kind) if actor_kind else None
    monkeypatch.setattr(filelib, "get_current_open_api_principal", lambda: principal)

    filelib._reject_remote_sources_for_personal_token(
        file_url="https://example.test/a.txt", callback_url="https://example.test/hook"
    )


# ── 路由：被拒时不能有任何副作用（不下载、不查库、不入库） ──


async def test_the_route_refuses_a_file_url_from_a_personal_token_before_any_download(upload_api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(filelib, "get_current_open_api_principal", lambda: _principal("natural_person"))

    response = await upload(upload_api, {}, source="url")

    assert response.status_code == 400
    assert_no_file_side_effects(upload_api)


async def test_the_route_refuses_a_callback_url_from_a_personal_token(upload_api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(filelib, "get_current_open_api_principal", lambda: _principal("natural_person"))

    response = await upload(upload_api, {"callback_url": "https://example.test/hook"}, source="local")

    assert response.status_code == 400
    assert_no_file_side_effects(upload_api)
