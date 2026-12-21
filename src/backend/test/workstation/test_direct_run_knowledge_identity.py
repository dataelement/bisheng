"""Rebuild a person's Home without replacing the conversation execution scope."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.role import RolePolicyUnavailableError
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.workstation.domain.services.direct_run import DirectRunContext, DirectRunner


@pytest.mark.parametrize("home,execution,super_admin", [(1, 60, True), (1, 60, False), (60, 60, False)])
async def test_knowledge_assembly_keeps_authoritative_home_and_current_privileges(
    monkeypatch, home, execution, super_admin
):
    from bisheng.linsight.domain.services import tool_assembly
    from bisheng.role.application import effective_roles
    from bisheng.utils import http_middleware

    async def policy(user_id, *, expected_home_tenant_id=None):
        if expected_home_tenant_id is not None and expected_home_tenant_id != home:
            raise RolePolicyUnavailableError()
        return SimpleNamespace(home_tenant_id=home, role_ids=(2,), is_identity_admin=False)

    monkeypatch.setattr(effective_roles, "load_effective_roles", policy)
    current_super = AsyncMock(return_value=super_admin)
    monkeypatch.setattr(http_middleware, "_check_is_global_super", current_super)
    seen = []

    async def assemble(request):
        seen.append((request.login_user, get_current_tenant_id(), request.knowledge_bases_info))
        return "assembled"

    monkeypatch.setattr(tool_assembly, "assemble_tools", assemble)
    monkeypatch.setattr(tool_assembly, "plan_run_tools", AsyncMock(return_value=tool_assembly.RunToolPlan()))
    ctx = DirectRunContext(
        conversation_id="c", run_id="r", tenant_id=execution, user_id=7, knowledge=[{"knowledge_id": 4462}]
    )
    with tenant_execution_scope(execution):
        assert await DirectRunner._default_assemble(None, ctx, "/unused") == "assembled"
        assert get_current_tenant_id() == execution
    identity, actual_execution, knowledge = seen[0]
    assert identity.tenant_id == home
    assert identity.is_global_super is super_admin
    assert actual_execution == execution and knowledge == ctx.knowledge
    current_super.assert_awaited_once_with(7, role_ids=[2], force_refresh=True)


async def test_unverifiable_identity_never_assembles_knowledge_tools(monkeypatch):
    from bisheng.linsight.domain.services import tool_assembly

    monkeypatch.setattr(UserPayload, "init_login_user", AsyncMock(side_effect=RolePolicyUnavailableError()))
    assemble = AsyncMock()
    monkeypatch.setattr(tool_assembly, "assemble_tools", assemble)
    monkeypatch.setattr(tool_assembly, "plan_run_tools", AsyncMock(return_value=tool_assembly.RunToolPlan()))
    ctx = DirectRunContext(conversation_id="c", run_id="r", tenant_id=60, user_id=7, knowledge=[{"id": 4462}])
    with tenant_execution_scope(60), pytest.raises(RolePolicyUnavailableError):
        await DirectRunner._default_assemble(None, ctx, "/unused")
    assemble.assert_not_awaited()
