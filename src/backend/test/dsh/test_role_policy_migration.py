"""覆盖 AC: AC-10, AC-11."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.dsh.domain.services.role_migration import preview_role_policy_migration, role_migration_plan


def member(direct=6000, role=100000, configured=True):
    return {
        "user_id": 20,
        "direct_enabled": configured,
        "direct_monthly_token_limit": direct,
        "direct_version": 3,
        "direct_pending_operation_id": None,
        "monthly_token_limit": direct if configured else role,
        "sources": [{"subject_type": "ROLE", "monthly_token_limit": role}],
    }


@pytest.mark.parametrize("direct,expected", [(0, 0), (6000, 6000), (1000000, 1000000)])
def test_role_plan_preserves_personal_precedence(direct, expected):
    assert role_migration_plan([member(direct)])[0]["target_limit"] == expected


async def test_retired_role_preview_is_read_only():
    service = SimpleNamespace(
        model_subjects=AsyncMock(
            return_value={"roles": [{"subject_id": 41, "enabled": True, "monthly_token_limit": 100000, "version": 1}]}
        ),
        model_user_permissions=AsyncMock(return_value={"items": [member(configured=False)], "has_more": False}),
        update_policy=AsyncMock(),
        update_subject_policy=AsyncMock(),
    )
    result = await preview_role_policy_migration(service, actor_id=90, tenant_id=2, model_id=7)
    assert result["users"][0]["target_limit"] == 100000
    assert result["applied"] is False
    service.update_policy.assert_not_awaited()
    service.update_subject_policy.assert_not_awaited()
