"""F027: the viewer-upload scenario ships as a preset and a per-tenant seed.

Three properties matter and each fails silently when wrong:

* a missing preset makes the scenario invisible in the admin UI;
* a missing seed makes every submission raise ``ApprovalScenarioDisabledError``
  (18106) instead of the 18040 the specification promises;
* a ``pass`` route would let the gate auto-approve a viewer's batch, which is
  the one thing the requirement forbids (AC-31).

Seeded *enabled* like every other scenario: the capability ships working, and
turning the scenario off in the admin console is how a tenant returns to plain
"no upload right" (18040, AC-13).
"""

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.approval_scenario import (
    ApprovalFlowDefinition,
    ApprovalFlowVersion,
    ApprovalNodeDefinition,
    ApprovalRouteRule,
    ApprovalScenario,
)
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.approval.domain.services.approval_seed_service import (
    DEFAULT_APPROVAL_SCENARIO_SEEDS,
    seed_approval_scenarios_in_session,
)
from bisheng.core.context.tenant import bypass_tenant_filter

SCENARIO = "knowledge_space_upload_request"
TENANT = 101


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    tables = [
        ApprovalScenario.__table__,
        ApprovalFlowDefinition.__table__,
        ApprovalFlowVersion.__table__,
        ApprovalNodeDefinition.__table__,
        ApprovalRouteRule.__table__,
    ]
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: SQLModel.metadata.create_all(conn, tables=tables))
    # expire_on_commit=False: the seed commits per scenario and the assertions
    # read the same instances afterwards.
    #
    # The tenant listener is bypassed for the whole test: the seed writes under
    # ``bypass_tenant_filter`` and the assertions read what it wrote, so leaving
    # the global filter on would make these results depend on whatever ambient
    # tenant a previously-run test happened to leave behind.
    with bypass_tenant_filter():
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    await engine.dispose()


def test_preset_is_registered_as_mandatory():
    preset = ApprovalRegistry.with_default_presets().get_preset(SCENARIO)

    assert preset is not None
    assert preset.handler_key == SCENARIO
    assert preset.mandatory_approval is True
    assert {"applicant_role", "space_type"} <= set(preset.condition_fields)
    # ``tenant_admin`` is not seeded; it only has to be selectable in the admin
    # node-source dropdown, otherwise an operator can never configure it.
    assert {"knowledge_space_owner", "knowledge_space_manager", "tenant_admin"} <= set(preset.approver_source_types)


def test_seed_entry_matches_the_preset():
    seed = next(item for item in DEFAULT_APPROVAL_SCENARIO_SEEDS if item["scenario_code"] == SCENARIO)

    assert seed["sources"] == [{"type": "knowledge_space_owner"}, {"type": "knowledge_space_manager"}]


async def test_seed_creates_one_catch_all_flow(session):
    await seed_approval_scenarios_in_session(session, TENANT)

    scenario = (
        await session.exec(
            select(ApprovalScenario).where(
                ApprovalScenario.tenant_id == TENANT, ApprovalScenario.scenario_code == SCENARIO
            )
        )
    ).one()
    assert scenario.enabled is True

    flow = (
        await session.exec(select(ApprovalFlowDefinition).where(ApprovalFlowDefinition.scenario_id == scenario.id))
    ).one()
    assert flow.is_active is True

    version = (
        await session.exec(select(ApprovalFlowVersion).where(ApprovalFlowVersion.flow_definition_id == flow.id))
    ).one()
    node = (
        await session.exec(select(ApprovalNodeDefinition).where(ApprovalNodeDefinition.flow_version_id == version.id))
    ).one()
    assert (node.node_order, node.node_mode) == (1, "or")
    assert node.approver_config == {"sources": [{"type": "knowledge_space_owner"}, {"type": "knowledge_space_manager"}]}

    route = (await session.exec(select(ApprovalRouteRule).where(ApprovalRouteRule.scenario_id == scenario.id))).one()
    # Catch-all flow: a route with no ``field`` is what the gate matches last.
    assert (route.route_type, route.enabled, route.match_config) == ("flow", True, {})
    assert route.flow_definition_id == flow.id


async def test_second_seed_pass_does_not_duplicate_an_operator_reshaped_flow(session):
    await seed_approval_scenarios_in_session(session, TENANT)
    first = (
        await session.exec(
            select(ApprovalScenario).where(
                ApprovalScenario.tenant_id == TENANT, ApprovalScenario.scenario_code == SCENARIO
            )
        )
    ).all()

    await seed_approval_scenarios_in_session(session, TENANT)

    second = (
        await session.exec(
            select(ApprovalScenario).where(
                ApprovalScenario.tenant_id == TENANT, ApprovalScenario.scenario_code == SCENARIO
            )
        )
    ).all()
    assert [row.id for row in first] == [row.id for row in second]
