from unittest.mock import AsyncMock

import pytest

from bisheng.open_api.domain.services.workbuddy_mcp_token import (
    WorkBuddyEmployeeBinding,
    WorkBuddyEmployeeIdentity,
    WorkBuddyIntrospectionUnavailable,
    find_employee_binding,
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


def test_employee_binding_requires_both_enterprise_and_subject():
    employee = WorkBuddyEmployeeIdentity("test-enterprise", "test-employee")
    binding = WorkBuddyEmployeeBinding(employee, tenant_id=10, user_id=100)
    unrelated = WorkBuddyEmployeeBinding(
        WorkBuddyEmployeeIdentity("other-enterprise", "test-employee"), tenant_id=20, user_id=200
    )
    assert find_employee_binding(employee, (unrelated, binding)) == binding
    assert find_employee_binding(employee, (unrelated,)) is None


def test_duplicate_employee_binding_is_rejected():
    employee = WorkBuddyEmployeeIdentity("test-enterprise", "test-employee")
    bindings = (
        WorkBuddyEmployeeBinding(employee, tenant_id=10, user_id=100),
        WorkBuddyEmployeeBinding(employee, tenant_id=20, user_id=200),
    )
    assert find_employee_binding(employee, bindings) is None
