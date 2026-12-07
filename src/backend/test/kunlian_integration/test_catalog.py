from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session, select

from bisheng.core.config.kunlian_redis import RedisWorkflowBinding
from bisheng.database.models.flow import Flow
from bisheng.database.models.flow_version import FlowVersion
from bisheng.kunlian_integration.domain.models.redis_v1 import ControlRecord, IntegrationObject, IntegrationOutbox
from bisheng.workflow.domain.repositories import kunlian_redis_catalog as catalog
from test.workflow.test_kunlian_workflow_registration_e2e import example_graph


@pytest.fixture
def catalog_db(tmp_path, registration):
    binding = RedisWorkflowBinding(tenant_id="demo-tenant", workflow_id="a" * 32)
    config = SimpleNamespace(
        connection_id="e2e-catalog",
        redis_v1=registration.model_copy(
            update={"workflows": [binding], "mode": "managed", "legacy_identity_writes_frozen": True}
        ),
    )
    original = catalog._config_reader
    catalog.register_catalog_producer(lambda: config)
    engine = create_engine(f"sqlite:///{tmp_path / 'catalog.sqlite'}")
    tables = [
        t
        for name, t in ControlRecord.metadata.tables.items()
        if name.startswith("kl_v1_") or name in {"flow", "flowversion"}
    ]
    ControlRecord.metadata.create_all(engine, tables=tables)
    yield engine, binding
    catalog._config_reader = original
    engine.dispose()


def seed(session):
    session.add(
        Flow(id="a" * 32, tenant_id=2, user_id=5, name="e2e-catalog-text", status=2, flow_type=10, data=example_graph())
    )
    session.add(
        FlowVersion(id=23, flow_id="a" * 32, tenant_id=2, user_id=5, name="v1", is_current=1, data=example_graph())
    )


def test_catalog_and_resource_rollback_together(catalog_db):
    engine, _ = catalog_db
    with Session(engine) as session:
        seed(session)
        session.flush()
        session.flush()
        assert len(session.exec(select(IntegrationOutbox)).all()) == 1
        session.rollback()
    with Session(engine) as session:
        assert session.exec(select(Flow)).all() == []
        assert session.exec(select(IntegrationOutbox)).all() == []


def test_publish_offline_metadata_delete_are_transactional_catalog_changes(catalog_db):
    engine, _ = catalog_db
    with Session(engine) as session:
        seed(session)
        session.commit()
        obj = session.exec(select(IntegrationObject)).one()
        assert obj.payload["status"] == "PUBLISHED" and obj.payload["version_id"] == "23"
        assert obj.payload["operations"][0]["execution_modes"] == ["USER"]
        flow = session.get(Flow, "a" * 32)
        flow.status = 1
        session.add(flow)
        session.commit()
        session.refresh(obj)
        assert obj.payload["status"] == "OFFLINE" and not obj.payload["operations"]
        flow.name = "e2e-catalog-renamed"
        session.add(flow)
        session.commit()
        session.delete(flow)
        session.commit()
        session.refresh(obj)
        assert obj.payload["status"] == "DELETED"
        assert [
            r.sequence for r in session.exec(select(IntegrationOutbox).order_by(IntegrationOutbox.sequence)).all()
        ] == [1, 2, 3, 4]


@pytest.mark.parametrize("kind", ["tool", "code", "llm", "knowledge_retriever", "platform_agent"])
def test_unknown_side_effect_or_data_node_does_not_advertise_execution(kind):
    graph = deepcopy(example_graph())
    graph["nodes"].append({"data": {"type": kind}})
    payload = catalog.catalog_payload(
        SimpleNamespace(status=2, name="e2e-unsafe"),
        SimpleNamespace(id=23, data=graph),
        RedisWorkflowBinding(tenant_id="demo-tenant", workflow_id="a" * 32),
    )
    assert "EXECUTE" not in payload["supported_actions"] and payload["operations"] == []


def test_creator_user_info_is_data_even_when_all_node_kinds_are_text():
    from bisheng.workflow.domain.schemas.kunlian_workflow_invocation import is_plain_text_capability

    graph = deepcopy(example_graph())
    assert is_plain_text_capability(graph)
    start = next(n for n in graph["nodes"] if n["data"]["type"] == "start")
    output = next(n for n in graph["nodes"] if n["data"]["type"] == "output")
    for group in output["data"]["group_params"]:
        for param in group["params"]:
            if param["key"] in {"message", "output_msg"}:
                param["value"]["msg"] = "{{#" + start["id"] + ".user_info#}}"
    assert not is_plain_text_capability(graph)
