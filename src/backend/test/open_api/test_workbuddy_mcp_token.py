from unittest.mock import AsyncMock

import pytest

from bisheng.open_api.domain.services import workbuddy_mcp_token
from bisheng.open_api.domain.services.workbuddy_mcp_token import (
    WorkBuddyEmployeeIdentity,
    WorkBuddyIntrospectionUnavailable,
    introspect_employee,
)

ISSUER = "https://oauth2.account.tencent.com/authz/oidc/v2/test-enterprise"
CLAIMS = {
    "active": True,
    "iss": ISSUER,
    "tid": "test-enterprise",
    "sub": "test-employee",
    "client_id": "test-app",
    "aud": ["test-app"],
    "exp": 2_000,
    "iat": 900,
    "nbf": 950,
}


async def check(claims):
    return await introspect_employee(
        AsyncMock(return_value=claims),
        token="fixture-token",
        issuer=ISSUER,
        enterprise_id="test-enterprise",
        client_id="test-app",
        client_secret="fixture-secret",
        now=1_000,
    )


@pytest.mark.asyncio
async def test_valid_employee_token_maps_to_the_enterprise_subject():
    assert await check(CLAIMS) == WorkBuddyEmployeeIdentity("test-enterprise", "test-employee")


@pytest.mark.asyncio
async def test_introspection_sends_credentials_to_the_configured_issuer():
    post_form = AsyncMock(return_value=CLAIMS)
    await introspect_employee(
        post_form,
        token="fixture-token",
        issuer=ISSUER,
        enterprise_id="test-enterprise",
        client_id="test-app",
        client_secret="fixture-secret",
        now=1_000,
    )
    post_form.assert_awaited_once_with(
        f"{ISSUER}/introspect",
        {
            "token": "fixture-token",
            "client_id": "test-app",
            "client_secret": "fixture-secret",
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"active": False},
        {"active": "true"},
        {"tid": "other-enterprise"},
        {"iss": "https://wrong.invalid"},
        {"client_id": "other-app"},
        {"aud": ["other-app"]},
        {"exp": 1_000},
        {"nbf": 1_001},
        {"sub": ""},
        {"exp": True},
    ],
)
async def test_inactive_or_mismatched_token_has_no_employee_identity(overrides):
    assert await check({**CLAIMS, **overrides}) is None


@pytest.mark.asyncio
async def test_invalid_provider_response_is_not_an_inactive_token():
    with pytest.raises(WorkBuddyIntrospectionUnavailable):
        await check({"error": "temporary_failure"})


@pytest.mark.asyncio
async def test_userinfo_alias_is_kept_exact_for_existing_wecom_account():
    get_userinfo = AsyncMock(return_value={"tid": "test-enterprise", "sub": "test-employee", "alias_id": "00123"})
    identity = WorkBuddyEmployeeIdentity("test-enterprise", "test-employee")
    assert await workbuddy_mcp_token.get_employee_external_id(
        get_userinfo, issuer=ISSUER, token="fixture-token", identity=identity
    ) == "00123"
    get_userinfo.assert_awaited_once_with(f"{ISSUER}/userinfo", "fixture-token")


@pytest.mark.asyncio
@pytest.mark.parametrize("overrides", [{"tid": "other"}, {"sub": "other"}, {"alias_id": None}, {"alias_id": " "}, {"alias_id": 123}])
async def test_userinfo_does_not_resolve_a_missing_or_untrusted_alias(overrides):
    get_userinfo = AsyncMock(return_value={"tid": "test-enterprise", "sub": "test-employee", "alias_id": "00123", **overrides})
    identity = WorkBuddyEmployeeIdentity("test-enterprise", "test-employee")
    assert await workbuddy_mcp_token.get_employee_external_id(
        get_userinfo, issuer=ISSUER, token="fixture-token", identity=identity
    ) is None
