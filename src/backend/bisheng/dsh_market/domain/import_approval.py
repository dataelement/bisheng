"""Employee imports of plugins / workbench packages go through approval (v3.1.0 F008).

An administrator's import lands directly (system-owned, visible to everyone — F022). A
menu holder's import used to register the holder as owner at once (F003); now it is
recorded as ``review_state=pending`` and raises an approval request in the scenario
``dsh_market_import_request``. Approval makes the importer the owner (default: visible
to nobody else); rejection records the reason the importer sees in the management table.

The approval centre is generic: this module supplies the scenario handler, the request,
and nothing else — the engine routes, notifies and executes through its outbox.
"""

from __future__ import annotations

from typing import Any

from loguru import logger
from starlette.concurrency import run_in_threadpool

from bisheng.approval.domain.schemas.approval_center_schema import (
    ApprovalGateDecision,
    ApprovalGateRequest,
    ApprovalGateResult,
)
from bisheng.approval.domain.services.approval_gate import ApprovalGate
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.dsh_market.domain import permission as market_permission
from bisheng.dsh_market.domain.permission import PLUGIN_RESOURCE_TYPE, WORKBENCH_RESOURCE_TYPE

SCENARIO_CODE = "dsh_market_import_request"
KIND_TEXT = {PLUGIN_RESOURCE_TYPE: "插件", WORKBENCH_RESOURCE_TYPE: "工作台"}
REASON_WITHDRAWN = "申请已撤回"
REASON_CANCELLED = "申请已取消"


def _payload(req) -> dict:
    return getattr(req, "payload_snapshot", None) or {}


def _repository(resource_type):
    """The repository of ``resource_type``, built the way the API builds it (sync sessions)."""
    from bisheng.core.database import get_sync_db_session

    if resource_type == WORKBENCH_RESOURCE_TYPE:
        from bisheng.dsh_market.domain.workbench_repository import WorkbenchRepository

        return WorkbenchRepository(get_sync_db_session)
    from bisheng.dsh_market.domain.repository import MarketRepository

    return MarketRepository(get_sync_db_session)


class MarketImportScenarioHandler:
    """One import request's view of the approval engine. Build one per request."""

    scenario_code = SCENARIO_CODE

    async def validate(self, req, login_user) -> None:
        return None

    async def build_title(self, req) -> str:
        payload = _payload(req)
        kind = KIND_TEXT.get(str(payload.get("resource_type")), "")
        return f"{payload.get('display_name') or req.business_name} · {kind}导入审批"

    async def build_detail(self, req) -> dict[str, Any]:
        payload = _payload(req)
        return {
            "scenario_code": SCENARIO_CODE,
            "name": payload.get("display_name") or req.business_name,
            "kind_text": KIND_TEXT.get(str(payload.get("resource_type")), ""),
            "version": payload.get("version"),
            "package_name": payload.get("name"),
            "resource_type": payload.get("resource_type"),
            "resource_id": payload.get("resource_id"),
            "version_id": payload.get("version_id"),
            "importer_user_id": payload.get("importer_user_id"),
            "importer_user_name": payload.get("importer_user_name"),
            "permissions": list(payload.get("permissions") or []),
            "warnings": list(payload.get("warnings") or []),
            "note": "通过后导入人是所有者, 默认只有导入人可见",
        }

    async def build_business_link(self, req) -> dict[str, Any]:
        payload = _payload(req)
        section = "workbenches" if payload.get("resource_type") == WORKBENCH_RESOURCE_TYPE else "plugins"
        return {
            "resource_type": payload.get("resource_type"),
            "resource_id": payload.get("resource_id"),
            "path": f"/build/plugins?section={section}",
        }

    async def resolve_approvers(self, node_config: dict, req) -> list[int]:
        """The node's approvers minus the applicant: nobody approves their own import."""
        from bisheng.approval.domain.services.approver_resolver import resolve_approvers_from_sources

        sources = node_config.get("sources") or []
        if sources:
            candidates = await resolve_approvers_from_sources(sources, req)
        else:
            raw = node_config.get("approver_user_ids") or node_config.get("user_ids") or []
            candidates = [int(one) for one in raw]
        applicant = int(getattr(req, "applicant_user_id", 0) or 0)
        return [int(one) for one in candidates if int(one) != applicant]

    async def on_approved(self, instance_id: int, payload_snapshot: dict) -> dict[str, Any]:
        return await approve_import(instance_id, payload_snapshot)

    async def on_rejected(self, instance_id: int, payload_snapshot: dict, reason: str | None) -> None:
        await _set_state(instance_id, payload_snapshot, "rejected", reason or "")

    async def on_withdrawn(self, instance_id: int, payload_snapshot: dict, reason: str | None) -> None:
        await _set_state(instance_id, payload_snapshot, "rejected", reason or REASON_WITHDRAWN)

    async def on_cancelled(self, instance_id: int, payload_snapshot: dict, reason: str | None) -> None:
        await _set_state(instance_id, payload_snapshot, "rejected", reason or REASON_CANCELLED)


async def approve_import(instance_id: int, payload: dict) -> dict[str, Any]:
    """Approved: mark the record and make the importer its owner (F003's owner registration)."""
    tenant_id = int(payload.get("tenant_id") or 0)
    resource_type = str(payload.get("resource_type") or "")
    resource_id = str(payload.get("resource_id") or "")
    importer = int(payload.get("importer_user_id") or 0)
    repository = _repository(resource_type)
    with tenant_execution_scope(tenant_id):
        current = await run_in_threadpool(
            repository.set_review_instance,
            tenant_id,
            resource_id,
            instance_id,
            snapshot=payload,
            states=("pending", "approved"),
        )
        if not current:
            return {"status": "superseded", "resource_type": resource_type, "resource_id": resource_id}
        await market_permission.ensure_owned_registered(
            resource_type, tenant_id=tenant_id, resource_id=resource_id, owner_user_id=importer
        )
        applied = await run_in_threadpool(
            repository.set_review_state,
            tenant_id,
            resource_id,
            "approved",
            None,
            instance_id=instance_id,
            snapshot=payload,
        )
        if not applied:
            return {"status": "superseded", "resource_type": resource_type, "resource_id": resource_id}
    logger.info(
        "dsh_market.import_approved resource_type={} resource_id={} importer={}", resource_type, resource_id, importer
    )
    return {"status": "approved", "resource_type": resource_type, "resource_id": resource_id}


async def _set_state(instance_id: int, payload: dict, state: str, reason: str) -> None:
    tenant_id = int(payload.get("tenant_id") or 0)
    repository = _repository(str(payload.get("resource_type") or ""))
    with tenant_execution_scope(tenant_id):
        resource_id = str(payload.get("resource_id") or "")
        if not await run_in_threadpool(
            repository.set_review_instance, tenant_id, resource_id, instance_id, snapshot=payload, states=("pending",)
        ):
            return
        await run_in_threadpool(
            repository.set_review_state,
            tenant_id,
            resource_id,
            state,
            reason,
            instance_id=instance_id,
            snapshot=payload,
        )


def _build_gate() -> tuple[ApprovalGate, MarketImportScenarioHandler]:
    registry = ApprovalRegistry.with_default_presets()
    handler = MarketImportScenarioHandler()
    registry.register_handler(SCENARIO_CODE, handler)
    return ApprovalGate(registry=registry), handler


async def _applicant(user_id: int) -> tuple[str, int | None]:
    from bisheng.database.models.department import UserDepartmentDao
    from bisheng.user.domain.models.user import UserDao

    try:
        user = await UserDao.aget_user(int(user_id))
    except Exception:
        user = None
    try:
        row = await UserDepartmentDao.aget_user_primary_department(int(user_id))
        department = int(row.department_id) if row is not None else None
    except Exception:
        department = None
    return ((user.user_name if user else None) or str(user_id)), department


async def submit_import_request(resource_type, repository, actor, task) -> dict:
    """An employee's completed import: mark it pending and raise the approval request.

    Returns the task enriched with ``review_state`` and ``review_instance_id``. A ``PASS``
    verdict (an administrator configured the route to auto-approve) is applied at once.
    """
    if task.get("status") != "completed" or not task.get("version_id"):
        return task
    tenant_id = int(actor.tenant_id)
    resource_id = await run_in_threadpool(repository.item_for_version, tenant_id, task["version_id"])
    if resource_id is None:
        raise LookupError("Imported market item not found")
    snapshot = await run_in_threadpool(
        repository.mark_pending_review,
        tenant_id,
        resource_id,
        int(actor.user_id),
        version_id=task["version_id"],
        digest=task["digest"],
    )
    if snapshot["review_instance_id"] is not None:
        return {
            **task,
            "resource_id": resource_id,
            "review_state": snapshot["review_state"],
            "review_instance_id": snapshot["review_instance_id"],
        }
    importer_name, department_id = await _applicant(int(actor.user_id))
    payload = {
        "scenario_code": SCENARIO_CODE,
        "tenant_id": tenant_id,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "name": snapshot.get("name"),
        "display_name": snapshot.get("display_name") or snapshot.get("name"),
        "version": snapshot.get("version"),
        "version_id": task["version_id"],
        "digest": snapshot["digest"],
        "revision": snapshot["revision"],
        "task_id": task.get("id"),
        "importer_user_id": int(actor.user_id),
        "importer_user_name": importer_name,
        "permissions": snapshot.get("permissions") or [],
        "warnings": snapshot.get("warnings") or [],
    }
    gate, _handler = _build_gate()
    request = ApprovalGateRequest(
        tenant_id=tenant_id,
        scenario_code=SCENARIO_CODE,
        business_key=str(task.get("id")),
        business_resource_type=resource_type,
        business_resource_id=str(resource_id),
        business_name=str(payload["display_name"] or resource_id),
        applicant_user_id=int(actor.user_id),
        applicant_user_name=importer_name,
        applicant_department_id=department_id,
        payload_snapshot=payload,
    )
    result: ApprovalGateResult = await gate.request_or_pass(request)
    if not await run_in_threadpool(
        repository.set_review_instance, tenant_id, resource_id, result.instance_id, snapshot=payload
    ):
        raise LookupError("Market import changed; refresh and retry")
    if result.decision == ApprovalGateDecision.PASS:
        await approve_import(result.instance_id, payload)
        return {
            **task,
            "resource_id": resource_id,
            "review_state": "approved",
            "review_instance_id": result.instance_id,
        }
    return {**task, "resource_id": resource_id, "review_state": "pending", "review_instance_id": result.instance_id}


__all__ = ["SCENARIO_CODE", "MarketImportScenarioHandler", "approve_import", "submit_import_request"]
