from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from loguru import logger

from bisheng.approval.domain.models.approval_instance import (
    ApprovalActionLog,
    ApprovalException,
    ApprovalExceptionType,
    ApprovalInstance,
    ApprovalInstanceStatus,
    ApprovalOutbox,
    ApprovalOutboxStatus,
    ApprovalTask,
    ApprovalTaskStatus,
)
from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository
from bisheng.approval.domain.schemas.approval_center_schema import (
    ApprovalGateDecision,
    ApprovalGateRequest,
    ApprovalGateResult,
)
from bisheng.approval.domain.services.approval_outbox_service import ApprovalOutboxService
from bisheng.common.errcode.approval import ApprovalExecutionFailedError, ApprovalScenarioDisabledError
from bisheng.database.constants import DefaultRole
from bisheng.database.models.audit_log import AuditLogDao


async def _get_user_role_labels(user_id: int, tenant_id: int) -> frozenset[str]:
    """Return the full set of identity labels for a user.

    Fixed labels (can overlap):
        'admin'        → system super-admin (AdminRole=1)
        'tenant_admin' → tenant admin (via OpenFGA/TenantService)
        'dept_admin'   → department admin (any department)
        'regular_user' → always included for every user (catch-all fallback)

    Dynamic labels (one per system role the user holds):
        'role_{id}'    → user holds the system role with that id
                         e.g. 'role_3', 'role_7'
                         Allows conditions like {"field":"applicant_role","value":"role_3"}

    PRD section 4.3: applicants may hold several labels; matching uses membership.
    """
    from bisheng.common.errcode.role import RolePolicyUnavailableError
    from bisheng.database.models.department import DepartmentDao
    from bisheng.role.application.effective_roles import load_effective_roles
    from bisheng.tenant.domain.services.tenant_service import TenantService

    policy = await load_effective_roles(user_id, expected_home_tenant_id=tenant_id)
    labels = {"regular_user", *(f"role_{rid}" for rid in policy.role_ids)}
    if policy.is_identity_admin:
        labels.add("admin")
    try:
        if await DepartmentDao.aget_user_admin_departments(user_id):
            labels.add("dept_admin")
        if await TenantService._is_tenant_admin(user_id, tenant_id):
            labels.add("tenant_admin")
    except Exception as exc:
        logger.exception("Unable to resolve approval identity labels for user={}", user_id)
        raise RolePolicyUnavailableError() from exc

    return frozenset(labels)


def all_of_conditions(match_config: dict) -> list[dict]:
    """The conditions of an ``all_of`` branch; ``[]`` when it is empty or malformed.

    Callers must read ``[]`` as "matches nothing": ``all([])`` is true, so a
    damaged row would otherwise turn into a catch-all branch.
    """
    conditions = match_config.get("conditions")
    if not isinstance(conditions, list):
        return []
    for condition in conditions:
        field = condition.get("field") if isinstance(condition, dict) else None
        if not isinstance(field, str) or field in ("", "all_of"):
            return []
    return conditions


def pass_route_is_unconditional(match_config: dict) -> bool:
    """Refuse exemptions that name neither apps nor eligible applicants, even if a payload field matches."""
    field = (match_config or {}).get("field")
    if field == "all_of":
        # Every condition must hold, so one that limits the exemption is enough.
        return all(pass_route_is_unconditional(condition) for condition in all_of_conditions(match_config))
    if field == "publish_app":
        return not match_config.get("app_ids")
    if field == "applicant_user":
        return not match_config.get("user_ids")
    if field != "applicant_role":
        return True
    role = match_config.get("value")
    if role in ("admin", "tenant_admin", "dept_admin"):
        return False
    # The picker emits role_2 for the built-in ordinary role, not the universal regular_user label.
    return not isinstance(role, str) or role == f"role_{DefaultRole}" or not re.fullmatch(r"role_[1-9][0-9]*", role)


class ApprovalGate:
    def __init__(
        self,
        *,
        registry: Any,
        scenario_repository: Any = ApprovalScenarioRepository,
        instance_repository: Any = ApprovalInstanceRepository,
        route_matcher: Callable[[list[Any], ApprovalGateRequest], Awaitable[Any | None]] | None = None,
    ) -> None:
        self.registry = registry
        self.scenario_repository = scenario_repository
        self.instance_repository = instance_repository
        self.route_matcher = route_matcher or self._match_first_route

    async def request_or_pass(
        self,
        req: ApprovalGateRequest,
        *,
        prepare_instance: Callable[[Any], Awaitable[None]] | None = None,
        pass_executor: Callable[[ApprovalOutbox], Awaitable[tuple[bool, str | None]]] | None = None,
    ) -> ApprovalGateResult:
        duplicate = await self.instance_repository.find_duplicate_active_instance(
            tenant_id=req.tenant_id,
            scenario_code=req.scenario_code,
            business_key=req.business_key,
            applicant_user_id=req.applicant_user_id,
            include_approved=prepare_instance is not None and pass_executor is not None,
        )
        if duplicate:
            if duplicate.status == ApprovalInstanceStatus.APPROVED and pass_executor is not None:
                # A crash after commit but before claim leaves a durable, unclaimed pass.
                records = await self.instance_repository.list_outbox(duplicate.id)
                if duplicate.flow_version_id is not None or len(records) != 1:
                    raise ApprovalExecutionFailedError()
                record = records[0]
                if (
                    record.tenant_id != req.tenant_id
                    or record.handler_key != req.scenario_code
                    or record.payload_snapshot != duplicate.payload_snapshot
                    or duplicate.business_resource_id != req.business_resource_id
                    or duplicate.business_resource_type != req.business_resource_type
                    or record.status != ApprovalOutboxStatus.PENDING
                ):
                    raise ApprovalExecutionFailedError()
                service = ApprovalOutboxService(instance_repository=self.instance_repository)
                if not await service.execute_outbox(outbox_id=record.id, executor=pass_executor):
                    raise ApprovalExecutionFailedError()
                return ApprovalGateResult(decision=ApprovalGateDecision.PASS, instance_id=duplicate.id)
            return ApprovalGateResult(
                decision=self._decision_from_instance_status(duplicate.status),
                instance_id=duplicate.id,
            )

        @asynccontextmanager
        async def submission(row):
            if prepare_instance is None:
                yield await self.instance_repository.create_instance(row), self.instance_repository
            else:
                async with self.instance_repository.submission_transaction(row, prepare=prepare_instance) as pair:
                    yield pair

        handler = await self.registry.get_handler(req.scenario_code)
        detail_snapshot = await handler.build_detail(req)
        business_name = await handler.build_title(req)

        scenario = await self.scenario_repository.get_scenario_by_code(req.tenant_id, req.scenario_code)
        if not scenario or not scenario.enabled:
            raise ApprovalScenarioDisabledError()

        route_rules = await self.scenario_repository.list_route_rules(req.tenant_id, scenario.id)
        matched_route = await self.route_matcher(route_rules, req)
        if (
            matched_route is not None
            and matched_route.route_type == "pass"
            and self._forbids_pass(req.scenario_code, matched_route)
        ):
            # Second line of defence behind the admin surface's 18119. A route
            # row can still reach the table by other means — a hand-run UPDATE,
            # a restore from an old backup — and on a scenario that only allows
            # a named exemption, approving everyone silently is the worst
            # outcome. Treat it as no usable route: the request lands in the
            # exception queue and an administrator is told.
            logger.warning(
                "approval.pass_route_refused scenario={} route_id={} tenant={}",
                req.scenario_code,
                getattr(matched_route, "id", None),
                req.tenant_id,
            )
            matched_route = None
        if not matched_route:
            return await self._create_exception_result(
                submission=submission,
                req=req,
                scenario_name=scenario.scenario_name,
                handler_key=req.scenario_code,
                business_name=business_name,
                detail_snapshot=detail_snapshot,
                exception_type=ApprovalExceptionType.ROUTE_MISSING,
            )

        if matched_route.route_type == "pass":
            async with submission(
                ApprovalInstance(
                    tenant_id=req.tenant_id,
                    scenario_code=req.scenario_code,
                    scenario_name=scenario.scenario_name,
                    handler_key=req.scenario_code,
                    business_key=req.business_key,
                    business_resource_type=req.business_resource_type,
                    business_resource_id=req.business_resource_id,
                    business_name=business_name,
                    applicant_user_id=req.applicant_user_id,
                    applicant_user_name=req.applicant_user_name,
                    applicant_department_id=req.applicant_department_id,
                    status=ApprovalInstanceStatus.APPROVED,
                    reason=req.reason,
                    payload_snapshot=req.payload_snapshot,
                    detail_snapshot=detail_snapshot,
                    route_rule_id=getattr(matched_route, "id", None),
                )
            ) as (instance, writer):
                # PASS route still needs to execute the business handler via outbox
                outbox = await writer.create_outbox(
                    ApprovalOutbox(
                        tenant_id=req.tenant_id,
                        instance_id=instance.id,
                        handler_key=req.scenario_code,
                        status=ApprovalOutboxStatus.PENDING,
                        payload_snapshot=req.payload_snapshot,
                    )
                )
            # A synchronous executor claims the same durable outbox as a worker.
            # App publishing defers dispatch until its version row is committed.
            execution_failed = False
            if pass_executor is not None:
                service = ApprovalOutboxService(instance_repository=self.instance_repository)
                execution_failed = not await service.execute_outbox(outbox_id=outbox.id, executor=pass_executor)
            elif not req.defer_dispatch:
                self._dispatch_outbox_task(outbox.id)

            await AuditLogDao.ainsert_v2(
                tenant_id=req.tenant_id,
                operator_id=0,
                operator_tenant_id=req.tenant_id,
                action="approval.route.pass",
                target_type="approval_instance",
                target_id=str(instance.id),
                reason=getattr(matched_route, "route_name", None),
                metadata={
                    "instance_id": instance.id,
                    "scenario_code": req.scenario_code,
                    "route_id": getattr(matched_route, "id", None),
                    "route_name": getattr(matched_route, "route_name", None),
                    "execution": "deferred"
                    if pass_executor is None
                    else ("failed" if execution_failed else "succeeded"),
                    "payload_snapshot": req.payload_snapshot,
                },
                object_name=business_name,
                note=scenario.scenario_name,
                ip_address=req.ip_address,
            )
            if execution_failed:
                raise ApprovalExecutionFailedError()
            return ApprovalGateResult(
                decision=ApprovalGateDecision.PASS,
                instance_id=instance.id,
                outbox_id=outbox.id,
                route_name=getattr(matched_route, "route_name", None),
            )

        flow_version = await self.scenario_repository.get_active_flow_version(
            req.tenant_id,
            matched_route.flow_definition_id,
        )
        if not flow_version:
            return await self._create_exception_result(
                submission=submission,
                req=req,
                scenario_name=scenario.scenario_name,
                handler_key=req.scenario_code,
                business_name=business_name,
                detail_snapshot=detail_snapshot,
                exception_type=ApprovalExceptionType.ROUTE_MISSING,
            )

        node_definitions = await self.scenario_repository.list_node_definitions(req.tenant_id, flow_version.id)
        first_node = node_definitions[0] if node_definitions else None
        approvers = []
        if first_node:
            approvers = await handler.resolve_approvers(first_node.approver_config, req)
        if not first_node or not approvers:
            return await self._create_exception_result(
                submission=submission,
                req=req,
                scenario_name=scenario.scenario_name,
                handler_key=req.scenario_code,
                business_name=business_name,
                detail_snapshot=detail_snapshot,
                exception_type=ApprovalExceptionType.APPROVER_EMPTY,
                flow_version_id=flow_version.id,
                route_rule_id=getattr(matched_route, "id", None),
                current_node_name=getattr(first_node, "node_name", None),
                node=first_node,
            )

        async with submission(
            ApprovalInstance(
                tenant_id=req.tenant_id,
                scenario_code=req.scenario_code,
                scenario_name=scenario.scenario_name,
                handler_key=req.scenario_code,
                business_key=req.business_key,
                business_resource_type=req.business_resource_type,
                business_resource_id=req.business_resource_id,
                business_name=business_name,
                applicant_user_id=req.applicant_user_id,
                applicant_user_name=req.applicant_user_name,
                applicant_department_id=req.applicant_department_id,
                flow_version_id=flow_version.id,
                route_rule_id=getattr(matched_route, "id", None),
                status=ApprovalInstanceStatus.PENDING,
                reason=req.reason,
                payload_snapshot=req.payload_snapshot,
                detail_snapshot=detail_snapshot,
                current_node_name=first_node.node_name,
            )
        ) as (instance, writer):
            task_ids: list[int] = []
            for approver_user_id in approvers:
                task = await writer.create_task(
                    ApprovalTask(
                        tenant_id=req.tenant_id,
                        instance_id=instance.id,
                        flow_version_id=flow_version.id,
                        node_code=first_node.node_code,
                        node_name=first_node.node_name,
                        node_order=first_node.node_order,
                        approver_user_id=approver_user_id,
                        approver_source_type="resolved",
                        node_mode=first_node.node_mode,
                        status=ApprovalTaskStatus.PENDING,
                    )
                )
                task_ids.append(task.id)
            await writer.create_action_log(
                ApprovalActionLog(
                    tenant_id=req.tenant_id,
                    instance_id=instance.id,
                    action="submitted",
                    operator_user_id=req.applicant_user_id,
                    operator_user_name=req.applicant_user_name,
                    detail={},
                )
            )
        await AuditLogDao.ainsert_v2(
            tenant_id=req.tenant_id,
            operator_id=req.applicant_user_id,
            operator_tenant_id=req.tenant_id,
            action="approval.request.submit",
            target_type="approval_instance",
            target_id=str(instance.id),
            reason=req.reason,
            metadata={
                "instance_id": instance.id,
                "scenario_code": req.scenario_code,
                "handler": req.scenario_code,
                "payload_snapshot": req.payload_snapshot,
                "business_resource_type": req.business_resource_type,
                "business_resource_id": req.business_resource_id,
            },
            operator_name=req.applicant_user_name,
            object_name=business_name,
            note=scenario.scenario_name,
            ip_address=req.ip_address,
        )
        return ApprovalGateResult(
            decision=ApprovalGateDecision.PENDING,
            instance_id=instance.id,
            task_ids=task_ids,
        )

    async def _create_exception_result(
        self,
        *,
        submission,
        req: ApprovalGateRequest,
        scenario_name: str,
        handler_key: str,
        business_name: str,
        detail_snapshot: dict[str, Any],
        exception_type: str,
        flow_version_id: int | None = None,
        route_rule_id: int | None = None,
        current_node_name: str | None = None,
        node=None,
    ) -> ApprovalGateResult:
        status = ApprovalInstanceStatus.EXCEPTION
        if exception_type == ApprovalExceptionType.EXECUTE_FAILED:
            status = ApprovalInstanceStatus.EXECUTE_FAILED
        async with submission(
            ApprovalInstance(
                tenant_id=req.tenant_id,
                scenario_code=req.scenario_code,
                scenario_name=scenario_name,
                handler_key=handler_key,
                business_key=req.business_key,
                business_resource_type=req.business_resource_type,
                business_resource_id=req.business_resource_id,
                business_name=business_name,
                applicant_user_id=req.applicant_user_id,
                applicant_user_name=req.applicant_user_name,
                applicant_department_id=req.applicant_department_id,
                flow_version_id=flow_version_id,
                route_rule_id=route_rule_id,
                status=status,
                reason=req.reason,
                payload_snapshot=req.payload_snapshot,
                detail_snapshot=detail_snapshot,
                current_node_name=current_node_name,
            )
        ) as (instance, writer):
            exception_detail: dict[str, Any] = {
                "scenario_code": req.scenario_code,
                "business_key": req.business_key,
                "current_node_name": current_node_name,
            }
            if node is not None:
                exception_detail.update(
                    {
                        "node_code": getattr(node, "node_code", None),
                        "node_name": getattr(node, "node_name", None),
                        "node_order": getattr(node, "node_order", None),
                        "node_mode": getattr(node, "node_mode", None),
                    }
                )
            await writer.create_exception(
                ApprovalException(
                    tenant_id=req.tenant_id,
                    instance_id=instance.id,
                    exception_type=exception_type,
                    detail=exception_detail,
                )
            )
        # Audit the submission even when the instance lands in exception state — every
        # instance creation must leave a trace per the approval module compliance rule.
        await AuditLogDao.ainsert_v2(
            tenant_id=req.tenant_id,
            operator_id=req.applicant_user_id,
            operator_tenant_id=req.tenant_id,
            action="approval.request.submit",
            target_type="approval_instance",
            target_id=str(instance.id),
            reason=req.reason,
            metadata={
                "instance_id": instance.id,
                "scenario_code": req.scenario_code,
                "handler": handler_key,
                "payload_snapshot": req.payload_snapshot,
                "business_resource_type": req.business_resource_type,
                "business_resource_id": req.business_resource_id,
                "instance_status": status,
                "exception_type": exception_type,
                "flow_version_id": flow_version_id,
                "route_rule_id": route_rule_id,
                "current_node_name": current_node_name,
            },
            operator_name=req.applicant_user_name,
            object_name=business_name,
            note=scenario_name,
            ip_address=req.ip_address,
        )
        # Notify tenant admins so they can handle the exception
        await self._notify_admins_of_exception(
            tenant_id=req.tenant_id,
            applicant_user_id=req.applicant_user_id,
            exception_type=exception_type,
            business_name=instance.business_name,
            instance_id=instance.id,
        )
        return ApprovalGateResult(
            decision=ApprovalGateDecision.EXCEPTION,
            instance_id=instance.id,
            exception_type=exception_type,
        )

    @staticmethod
    def _dispatch_outbox_task(outbox_id: int) -> None:
        try:
            from bisheng.worker.approval.tasks import execute_approval_outbox

            execute_approval_outbox.delay(outbox_id)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("failed to dispatch approval outbox task: outbox_id=%s", outbox_id)

    @staticmethod
    async def _notify_admins_of_exception(
        *,
        tenant_id: int,
        applicant_user_id: int,
        exception_type: str,
        business_name: str,
        instance_id: int,
    ) -> None:
        from bisheng.approval.domain.services.approval_notification_service import ApprovalNotificationService

        await ApprovalNotificationService.notify_admins(
            tenant_id=tenant_id,
            applicant_user_id=applicant_user_id,
            action_code=f"approval_exception_{exception_type}",
            business_name=business_name,
            instance_id=instance_id,
        )

    async def _match_first_route(self, route_rules: list[Any], req: ApprovalGateRequest) -> Any | None:
        """Evaluate route conditions top-to-bottom; return the first matching enabled route.

        match_config format (stored on ApprovalRouteRule):
          {}                              → catch-all (no condition), always matches
          {"field": "applicant_role",
           "value": "admin"}             → matches if 'admin' ∈ user's identity labels
          {"field": "applicant_user",
           "user_ids": [701, 702]}       → matches if the applicant is listed
                                           (an empty list matches nobody)
          {"field": "publish_app",
           "app_ids": ["..."]}           → matches if the app being published is listed
          {"field": "all_of",
           "conditions": [{...}, {...}]} → matches if every condition above matches
                                           (empty or malformed matches nobody)
          {"field": "<payload_key>",
           "value": "<expected>"}        → matches if payload_snapshot[field] == expected

        applicant_role condition uses "包含即命中" semantics:
          a user may have multiple labels simultaneously (e.g. admin + dept_admin).
          The condition matches if the user has AT LEAST the specified label.

        Supported applicant_role values:
          "admin"        → 系统管理员 (AdminRole=1)
          "tenant_admin" → 租户管理员
          "dept_admin"   → 部门管理员
          "regular_user" → 普通用户 (catch-all, every user has this label)
        """
        user_labels: frozenset[str] | None = None  # lazily resolved; shared across routes

        async def matches(condition: dict) -> bool:
            nonlocal user_labels
            field = condition.get("field", "")
            if field == "applicant_user":
                listed = {int(v) for v in condition.get("user_ids") or [] if str(v).isdigit()}
                return req.applicant_user_id in listed
            if field == "publish_app":
                return req.business_resource_type == "app" and req.business_resource_id in (
                    condition.get("app_ids") or []
                )
            expected = str(condition.get("value", ""))
            if field == "applicant_role":
                if user_labels is None:
                    user_labels = await _get_user_role_labels(req.applicant_user_id, req.tenant_id)
                return expected in user_labels
            # Payload-based condition: compare against payload_snapshot field
            payload_val = req.payload_snapshot.get(field)
            return payload_val is not None and str(payload_val) == expected

        for route in route_rules:
            if not getattr(route, "enabled", True):
                continue
            match_config = getattr(route, "match_config", {}) or {}
            field = match_config.get("field", "")
            if not field:
                return route  # catch-all branch
            conditions = all_of_conditions(match_config) if field == "all_of" else [match_config]
            for condition in conditions:
                if not await matches(condition):
                    break
            else:
                if conditions:
                    return route

        return None

    def _forbids_pass(self, scenario_code: str, route: Any) -> bool:
        """Whether this scenario refuses ``route`` as a ``pass`` route.

        Read off the preset rather than a list of codes kept here. A scenario the
        registry does not know (created by hand in the admin surface) makes no
        such promise and is not restricted.
        """
        get_preset = getattr(self.registry, "get_preset", None)
        if get_preset is None:
            return False
        preset = get_preset(scenario_code)
        if not getattr(preset, "pass_requires_condition", False):
            return False
        return pass_route_is_unconditional(getattr(route, "match_config", None) or {})

    @staticmethod
    def _decision_from_instance_status(status: str) -> ApprovalGateDecision:
        if status == ApprovalInstanceStatus.EXECUTE_FAILED:
            # Reserve the failed execution for recovery instead of promising a
            # pending approval or starting a second execution on reapplication.
            raise ApprovalExecutionFailedError()
        if status == ApprovalInstanceStatus.EXCEPTION:
            return ApprovalGateDecision.EXCEPTION
        return ApprovalGateDecision.PENDING
