"""Workflow Owner's transactional Redis catalog producer.

Installed by API/worker composition. Observes ORM flushes of registered Flow /
FlowVersion objects; emits into the SAME SQL transaction, including deletion.
This intentionally does not depend on the optional legacy HTTP callback.
"""

from sqlalchemy import event
from sqlmodel import Session, select

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.flow import Flow, FlowStatus
from bisheng.database.models.flow_version import FlowVersion
from bisheng.kunlian_integration.domain.models.redis_v1 import IntegrationObject, IntegrationStream
from bisheng.kunlian_integration.domain.repositories.redis_v1 import RedisIntegrationRepository, digest, key
from bisheng.workflow.domain.schemas.kunlian_workflow_invocation import is_plain_text_capability


def catalog_payload(flow, version, binding, *, deleted=False):
    published = not deleted and flow is not None and flow.status == FlowStatus.ONLINE.value and version is not None
    safe = False
    if published:
        graph = version.data
        safe = is_plain_text_capability(graph)
        # The published native validator owns topology and the fixed version.
        # Any data/tool/code/LLM/platform node removes execution capability.
    available = published and safe
    status = (
        "DELETED"
        if deleted or flow is None
        else "PUBLISHED"
        if available
        else "OFFLINE"
        if published or flow.status == FlowStatus.OFFLINE.value
        else "DRAFT"
    )
    return {
        "resource_type": "WORKFLOW",
        "resource_id": binding.workflow_id,
        "revision": "1",
        "display_name": flow.name if flow else binding.workflow_id,
        "status": status,
        "version_id": str(version.id) if available else None,
        "supported_actions": ["VIEW", "EXECUTE", "DISTRIBUTE"] if available else [],
        "operations": [{"operation_id": binding.operation_id, "effect": "READ_ONLY", "execution_modes": ["USER"]}]
        if available
        else [],
        "data_mode": "NONE",
        "data_scopes": [],
    }


def emit_catalog_in(session, sso_config, binding, *, now, deleted=False):
    conf = sso_config.redis_v1
    local_tenant = conf.tenant_bindings[binding.tenant_id]
    with tenant_execution_scope(local_tenant):
        flow_query = select(Flow).where(Flow.id == binding.workflow_id)
        flow = session.exec(flow_query.with_for_update() if conf.mode == "managed" else flow_query).first()
        if flow and (flow.tenant_id != local_tenant or flow.flow_type != 10):
            raise ValueError("Registered workflow tenant/type mismatch")
        version_query = select(FlowVersion).where(
            FlowVersion.flow_id == binding.workflow_id,
            FlowVersion.is_current == 1,
            FlowVersion.is_delete == 0,
        )
        version = (
            session.exec(version_query.with_for_update() if conf.mode == "managed" else version_query).first()
            if flow
            else None
        )
        payload = catalog_payload(flow, version, binding, deleted=deleted)
    ck = key("bisheng-workflow", conf.inbound_stream)
    oid = key(ck, binding.tenant_id, "resource:" + binding.workflow_id)
    with tenant_execution_scope(1):
        state = next((o for o in session.new if isinstance(o, IntegrationStream) and o.connection_key == ck), None)
        if state is None:
            state = session.exec(
                select(IntegrationStream).where(IntegrationStream.connection_key == ck).with_for_update()
            ).first()
        if state is None:
            state = IntegrationStream(connection_key=ck)
            session.add(state)
        # A regular MVCC read may predate the wait for the allocator. Read the
        # current locked row rather than reuse an already-published revision.
        obj = session.exec(select(IntegrationObject).where(IntegrationObject.id == oid).with_for_update()).first()
        if obj:
            payload["revision"] = str(obj.revision)
            if digest(payload) == obj.digest:
                if conf.mode == "shadow" or obj.status == "APPLIED":
                    return
            else:
                payload["revision"] = str(obj.revision + 1)
        event_id = None
        if conf.mode == "managed":
            event_id = RedisIntegrationRepository.enqueue_in(
                session,
                state,
                tenant_id=binding.tenant_id,
                event_type="catalog.resource.changed",
                payload=payload,
                now=now,
            )
        if obj is None:
            obj = IntegrationObject(
                id=oid,
                connection_key=ck,
                external_tenant_id=binding.tenant_id,
                domain="CATALOG",
                event_type="catalog.resource.changed",
                revision=int(payload["revision"]),
                sequence=state.allocated,
                payload=payload,
                digest=digest(payload),
                status="APPLIED" if conf.mode == "managed" else "SHADOWED",
            )
        else:
            obj.revision, obj.sequence, obj.payload, obj.digest = (
                int(payload["revision"]),
                state.allocated,
                payload,
                digest(payload),
            )
            obj.status = "APPLIED" if conf.mode == "managed" else "SHADOWED"
        session.add(obj)
        # Flush under control tenant before restoring the caller's local scope.
        if not session._flushing:
            session.flush()
        return event_id


_installed = False
_config_reader = None


def seed_registered_catalog(config, *, now):
    from bisheng.core.database import get_sync_db_session

    with tenant_execution_scope(1), get_sync_db_session() as session:
        for binding in config.redis_v1.workflows:
            emit_catalog_in(session, config, binding, now=now)
        session.commit()


def register_catalog_producer(config_reader):
    global _installed, _config_reader
    _config_reader = config_reader
    if _installed:
        return
    event.listen(Session, "before_flush", _before_flush)
    event.listen(Session, "after_flush_postexec", _after_flush)
    _installed = True


def _before_flush(session, _context, _instances):
    if session.info.get("kl_v1_catalog_busy") or _config_reader is None:
        return
    config = _config_reader()
    if not config.redis_v1.enabled:
        return
    registered = {b.workflow_id for b in config.redis_v1.workflows}
    changed = set()
    deleted = set(session.info.get("kl_v1_catalog_deleted", set()))
    for obj in session.new | session.dirty | session.deleted:
        if isinstance(obj, Flow) and obj.id in registered:
            changed.add(obj.id)
            if obj in session.deleted:
                deleted.add(obj.id)
        elif isinstance(obj, FlowVersion) and obj.flow_id in registered:
            changed.add(obj.flow_id)
    if changed:
        session.info.setdefault("kl_v1_catalog_changed", set()).update(changed)
        session.info["kl_v1_catalog_deleted"] = deleted


def _after_flush(session, _context):
    changed = session.info.pop("kl_v1_catalog_changed", set())
    deleted = session.info.pop("kl_v1_catalog_deleted", set())
    if not changed or session.info.get("kl_v1_catalog_busy"):
        return
    import time

    session.info["kl_v1_catalog_busy"] = True
    try:
        config = _config_reader()
        # A flush is already running: emit_catalog_in must defer nested flushes.
        for binding in config.redis_v1.workflows:
            if binding.workflow_id in changed:
                emit_catalog_in(session, config, binding, now=int(time.time()), deleted=binding.workflow_id in deleted)
    finally:
        session.info.pop("kl_v1_catalog_busy", None)
