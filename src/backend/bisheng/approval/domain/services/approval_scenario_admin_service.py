from __future__ import annotations

from uuid import uuid4

from loguru import logger

from bisheng.approval.domain.models.approval_scenario import (
    ApprovalFlowDefinition,
    ApprovalFlowVersion,
    ApprovalNodeDefinition,
    ApprovalRouteRule,
    ApprovalScenario,
)
from bisheng.approval.domain.repositories.app_candidate_repository import AppCandidateRepository
from bisheng.approval.domain.repositories.approval_query_repository import ApprovalQueryRepository
from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository
from bisheng.approval.domain.repositories.publish_app_repository import PublishAppRepository
from bisheng.approval.domain.services.approval_gate import all_of_conditions, pass_route_is_unconditional
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.common.errcode.approval import (
    ApprovalFlowInUseByRoutesError,
    ApprovalRouteConditionIncompleteError,
    ApprovalRouteConditionInvalidError,
    ApprovalScenarioForbidsPassRouteError,
)
from bisheng.database.models.audit_log import AuditLogDao


class ApprovalScenarioAdminService:
    @classmethod
    async def _audit(
        cls,
        *,
        tenant_id: int,
        operator_user_id: int | None,
        operator_user_name: str | None,
        action: str,
        target_type: str,
        target_id: int,
        object_name: str | None,
        scenario_id: int | None,
        metadata: dict | None = None,
        note: str | None = None,
    ) -> None:
        """Write one admin-change audit row; a failed write never fails the change (F027).

        ``note`` (and a missing ``object_name``) default to the scenario name, as the
        other approval writers do.
        """
        if operator_user_id is None:
            return
        try:
            scenario = await ApprovalScenarioRepository.get_scenario(scenario_id) if scenario_id else None
            await AuditLogDao.ainsert_v2(
                tenant_id=tenant_id,
                operator_id=operator_user_id,
                operator_tenant_id=tenant_id,
                action=action,
                target_type=target_type,
                target_id=str(target_id),
                metadata={"scenario_code": scenario.scenario_code if scenario else None, **(metadata or {})},
                operator_name=operator_user_name,
                object_name=object_name or (scenario.scenario_name if scenario else None),
                note=note or (scenario.scenario_name if scenario else None),
            )
        except Exception:
            logger.exception("approval audit write failed action={} target_id={}", action, target_id)

    @classmethod
    async def list_presets(cls):
        return [item.model_dump() for item in ApprovalRegistry.with_default_presets().list_presets()]

    @classmethod
    async def list_scenarios(cls, *, tenant_id: int):
        rows = await ApprovalScenarioRepository.list_scenarios(tenant_id)
        return [row.model_dump() for row in rows]

    @classmethod
    async def create_scenario(
        cls,
        *,
        tenant_id: int,
        payload: dict,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ):
        scenario_code = str(payload["scenario_code"])
        existing = await ApprovalScenarioRepository.get_scenario_by_code(tenant_id, scenario_code)
        if existing:
            return existing.model_dump()
        row = await ApprovalScenarioRepository.create_scenario(
            ApprovalScenario(
                tenant_id=tenant_id,
                scenario_code=scenario_code,
                scenario_name=payload["scenario_name"],
                enabled=bool(payload.get("enabled", False)),
                display_name=payload.get("display_name"),
            )
        )
        if operator_user_id is not None:
            await AuditLogDao.ainsert_v2(
                tenant_id=tenant_id,
                operator_id=operator_user_id,
                operator_tenant_id=tenant_id,
                action="approval.scenario.create",
                target_type="approval_scenario",
                target_id=str(row.id),
                metadata={"scenario_code": row.scenario_code, "enabled": row.enabled},
                operator_name=operator_user_name,
                note=row.scenario_name,
            )
        return row.model_dump()

    @classmethod
    async def update_scenario(
        cls,
        *,
        tenant_id: int,
        scenario_id: int,
        payload: dict,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
        ip_address: str | None = None,
    ):
        row = await ApprovalScenarioRepository.get_scenario(scenario_id)
        if row is None or row.tenant_id != tenant_id:
            raise ValueError(f"scenario not found: {scenario_id}")
        before_enabled = row.enabled
        if payload.get("scenario_name"):
            row.scenario_name = payload["scenario_name"]
        if "enabled" in payload:
            row.enabled = bool(payload["enabled"])
        if "display_name" in payload:
            row.display_name = payload["display_name"]
        updated = await ApprovalScenarioRepository.update_scenario(row)
        if operator_user_id is not None and "enabled" in payload and bool(payload["enabled"]) != bool(before_enabled):
            await AuditLogDao.ainsert_v2(
                tenant_id=tenant_id,
                operator_id=operator_user_id,
                operator_tenant_id=tenant_id,
                action="approval.scenario.toggle",
                target_type="approval_scenario",
                target_id=str(updated.id),
                reason=payload.get("toggle_reason"),
                metadata={
                    "scenario_code": updated.scenario_code,
                    "before_enabled": bool(before_enabled),
                    "after_enabled": bool(updated.enabled),
                },
                operator_name=operator_user_name,
                object_name=updated.scenario_name,
                note=updated.scenario_name,
                ip_address=ip_address,
            )
        return updated.model_dump()

    @classmethod
    async def list_routes(cls, *, tenant_id: int, scenario_id: int):
        rows = await ApprovalScenarioRepository.list_route_rules(tenant_id, scenario_id)
        return [row.model_dump() for row in rows]

    @classmethod
    async def _assert_route_type_allowed(cls, *, scenario_id: int, route_type: str | None, match_config: dict) -> None:
        """Refuse an unconditional ``pass`` route where the preset requires a condition.

        Callers pass the values the row will hold after the change, so that an
        update touching only the condition cannot turn a named exemption into a
        catch-all one. An unknown scenario code is left alone: hand-made
        scenarios carry no such promise.
        """
        if route_type != "pass" or not pass_route_is_unconditional(match_config):
            return
        scenario = await ApprovalScenarioRepository.get_scenario(scenario_id)
        if scenario is None:
            return
        preset = ApprovalRegistry.with_default_presets().get_preset(scenario.scenario_code)
        if preset is not None and preset.pass_requires_condition:
            raise ApprovalScenarioForbidsPassRouteError()

    @classmethod
    async def list_app_options(cls, *, tenant_id: int, keyword: str, page: int, limit: int) -> dict:
        data, total = await PublishAppRepository.search(tenant_id, keyword=keyword, page=page, limit=limit)
        return {"data": data, "total": total}

    @classmethod
    async def _normalize_match_config(cls, tenant_id: int, match_config: dict | None) -> dict:
        """Check every condition of a branch before it is stored.

        An ``applicant_user`` list must hold valid users of this tenant (18121);
        anything else incomplete or foreign answers 18122.
        """
        match_config = dict(match_config or {})
        field = match_config.get("field")
        if not field:
            return match_config
        if field == "all_of":
            conditions = all_of_conditions(match_config)
            if len(conditions) < 2 or len({condition["field"] for condition in conditions}) != len(conditions):
                raise ApprovalRouteConditionIncompleteError()
            return {
                "field": "all_of",
                "conditions": [await cls._normalize_match_config(tenant_id, condition) for condition in conditions],
            }
        if field == "publish_app":
            app_ids = match_config.get("app_ids")
            if not isinstance(app_ids, list) or not app_ids or not all(isinstance(v, str) for v in app_ids):
                raise ApprovalRouteConditionIncompleteError()
            app_ids = list(dict.fromkeys(app_ids))
            names = await PublishAppRepository.names(tenant_id, app_ids)
            if set(names) != set(app_ids):
                raise ApprovalRouteConditionIncompleteError()
            return {"field": field, "app_ids": app_ids, "app_names": [names[app_id] for app_id in app_ids]}
        if field != "applicant_user":
            if match_config.get("value") in (None, ""):
                raise ApprovalRouteConditionIncompleteError()
            return match_config
        try:
            ids = list(dict.fromkeys(int(v) for v in match_config.get("user_ids") or []))
        except (TypeError, ValueError):
            raise ApprovalRouteConditionInvalidError() from None
        if not ids or set(await AppCandidateRepository.eligible_ids(tenant_id, ids)) != set(ids):
            raise ApprovalRouteConditionInvalidError()
        match_config["user_ids"] = ids
        return match_config

    @classmethod
    async def create_route(
        cls,
        *,
        tenant_id: int,
        scenario_id: int,
        payload: dict,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ):
        match_config = await cls._normalize_match_config(tenant_id, payload.get("match_config"))
        await cls._assert_route_type_allowed(
            scenario_id=scenario_id, route_type=payload.get("route_type"), match_config=match_config
        )
        row = await ApprovalScenarioRepository.create_route_rule(
            ApprovalRouteRule(
                tenant_id=tenant_id,
                scenario_id=scenario_id,
                route_name=payload["route_name"],
                route_type=payload["route_type"],
                sort_order=int(payload.get("sort_order", 0)),
                flow_definition_id=payload.get("flow_definition_id"),
                match_config=match_config,
            )
        )
        await cls._audit(
            tenant_id=tenant_id,
            operator_user_id=operator_user_id,
            operator_user_name=operator_user_name,
            action="approval.route.create",
            target_type="approval_route",
            target_id=row.id,
            object_name=row.route_name,
            scenario_id=scenario_id,
            metadata={"route_type": row.route_type, "flow_definition_id": row.flow_definition_id},
        )
        return row.model_dump()

    @classmethod
    async def update_route(
        cls,
        *,
        tenant_id: int,
        route_rule_id: int,
        payload: dict,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ):
        row = await ApprovalScenarioRepository.get_route_rule(route_rule_id)
        if row is None or row.tenant_id != tenant_id:
            raise ValueError(f"route not found: {route_rule_id}")
        match_config = (
            await cls._normalize_match_config(tenant_id, payload["match_config"])
            if "match_config" in payload
            else (row.match_config or {})
        )
        await cls._assert_route_type_allowed(
            scenario_id=row.scenario_id,
            route_type=payload.get("route_type") or row.route_type,
            match_config=match_config,
        )
        if payload.get("route_name"):
            row.route_name = payload["route_name"]
        if payload.get("route_type"):
            row.route_type = payload["route_type"]
        if "sort_order" in payload:
            row.sort_order = int(payload["sort_order"])
        if "flow_definition_id" in payload:
            row.flow_definition_id = payload["flow_definition_id"]
        if "match_config" in payload:
            row.match_config = match_config
        if "enabled" in payload:
            row.enabled = bool(payload["enabled"])
        updated = await ApprovalScenarioRepository.update_route_rule(row)
        await cls._audit(
            tenant_id=tenant_id,
            operator_user_id=operator_user_id,
            operator_user_name=operator_user_name,
            action="approval.route.update",
            target_type="approval_route",
            target_id=updated.id,
            object_name=updated.route_name,
            scenario_id=updated.scenario_id,
            metadata={"changed_fields": sorted(payload)},
        )
        return updated.model_dump()

    @classmethod
    async def list_flows(cls, *, tenant_id: int, scenario_id: int):
        rows = await ApprovalScenarioRepository.list_flow_definitions(tenant_id, scenario_id)
        return [row.model_dump() for row in rows]

    @classmethod
    async def create_flow(
        cls,
        *,
        tenant_id: int,
        scenario_id: int,
        payload: dict,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ):
        flow = await ApprovalScenarioRepository.create_flow_definition(
            ApprovalFlowDefinition(
                tenant_id=tenant_id,
                scenario_id=scenario_id,
                flow_code=payload.get("flow_code") or f"flow_{uuid4().hex[:8]}",
                flow_name=payload["flow_name"],
                is_active=bool(payload.get("is_active", True)),
            )
        )
        await ApprovalScenarioRepository.create_flow_version(
            ApprovalFlowVersion(
                tenant_id=tenant_id,
                flow_definition_id=flow.id,
                version_no=1,
                is_active=True,
                definition_snapshot={},
            )
        )
        await cls._audit(
            tenant_id=tenant_id,
            operator_user_id=operator_user_id,
            operator_user_name=operator_user_name,
            action="approval.flow.create",
            target_type="approval_flow",
            target_id=flow.id,
            object_name=flow.flow_name,
            scenario_id=scenario_id,
        )
        return flow.model_dump()

    @classmethod
    async def update_flow(
        cls,
        *,
        tenant_id: int,
        flow_definition_id: int,
        payload: dict,
    ):
        row = await ApprovalScenarioRepository.get_flow_definition(flow_definition_id)
        if row is None or row.tenant_id != tenant_id:
            raise ValueError(f"flow not found: {flow_definition_id}")
        if payload.get("flow_name"):
            row.flow_name = payload["flow_name"]
        # flow_code is auto-generated and not user-editable
        if "is_active" in payload:
            row.is_active = bool(payload["is_active"])
        updated = await ApprovalScenarioRepository.update_flow_definition(row)
        return updated.model_dump()

    @classmethod
    async def list_nodes(cls, *, tenant_id: int, flow_definition_id: int):
        flow = await ApprovalScenarioRepository.get_flow_definition(flow_definition_id)
        if flow is None or (tenant_id is not None and flow.tenant_id != tenant_id):
            raise ValueError(f"flow not found: {flow_definition_id}")
        version = await ApprovalScenarioRepository.get_active_flow_version(flow.tenant_id, flow_definition_id)
        if version is None:
            return []
        rows = await ApprovalScenarioRepository.list_node_definitions(flow.tenant_id, version.id)
        return [row.model_dump() for row in rows]

    @classmethod
    async def delete_scenario(
        cls,
        *,
        tenant_id: int,
        scenario_id: int,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ) -> None:
        row = await ApprovalScenarioRepository.get_scenario(scenario_id)
        if row is None or row.tenant_id != tenant_id:
            raise ValueError(f"scenario not found: {scenario_id}")
        await ApprovalScenarioRepository.delete_scenario(scenario_id)
        # The scenario row is gone now, so pass its code and name directly.
        await cls._audit(
            tenant_id=tenant_id,
            operator_user_id=operator_user_id,
            operator_user_name=operator_user_name,
            action="approval.scenario.delete",
            target_type="approval_scenario",
            target_id=scenario_id,
            object_name=row.scenario_name,
            scenario_id=None,
            metadata={"scenario_code": row.scenario_code},
            note=row.scenario_name,
        )

    @classmethod
    async def delete_route(
        cls,
        *,
        tenant_id: int,
        route_rule_id: int,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ) -> None:
        row = await ApprovalScenarioRepository.get_route_rule(route_rule_id)
        if row is None or row.tenant_id != tenant_id:
            raise ValueError(f"route not found: {route_rule_id}")
        await ApprovalScenarioRepository.delete_route_rule(route_rule_id)
        await cls._audit(
            tenant_id=tenant_id,
            operator_user_id=operator_user_id,
            operator_user_name=operator_user_name,
            action="approval.route.delete",
            target_type="approval_route",
            target_id=route_rule_id,
            object_name=row.route_name,
            scenario_id=row.scenario_id,
        )

    @classmethod
    async def reorder_routes(
        cls,
        *,
        tenant_id: int,
        scenario_id: int,
        ordered_route_ids: list[int],
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ) -> None:
        existing = await ApprovalScenarioRepository.list_route_rules(tenant_id, scenario_id)
        existing_ids = {r.id for r in existing}
        for rid in ordered_route_ids:
            if rid not in existing_ids:
                raise ValueError(f"route {rid} does not belong to scenario {scenario_id}")
        await ApprovalScenarioRepository.bulk_update_route_sort_order(ordered_route_ids)
        route_names = {r.id: r.route_name for r in existing}
        await cls._audit(
            tenant_id=tenant_id,
            operator_user_id=operator_user_id,
            operator_user_name=operator_user_name,
            action="approval.route.reorder",
            target_type="approval_scenario",
            target_id=scenario_id,
            object_name=None,
            scenario_id=scenario_id,
            metadata={"ordered_route_ids": ordered_route_ids},
            note="新顺序=" + " > ".join(route_names[rid] for rid in ordered_route_ids),
        )

    @classmethod
    async def delete_flow(
        cls,
        *,
        tenant_id: int,
        flow_definition_id: int,
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
    ) -> None:
        row = await ApprovalScenarioRepository.get_flow_definition(flow_definition_id)
        if row is None or row.tenant_id != tenant_id:
            raise ValueError(f"flow not found: {flow_definition_id}")
        referencing_routes = await ApprovalScenarioRepository.list_route_rules_by_flow_definition(
            tenant_id, flow_definition_id
        )
        if referencing_routes:
            raise ApprovalFlowInUseByRoutesError()
        await ApprovalScenarioRepository.delete_flow_definition(flow_definition_id)
        await cls._audit(
            tenant_id=tenant_id,
            operator_user_id=operator_user_id,
            operator_user_name=operator_user_name,
            action="approval.flow.delete",
            target_type="approval_flow",
            target_id=flow_definition_id,
            object_name=row.flow_name,
            scenario_id=row.scenario_id,
        )

    @classmethod
    async def get_flow_version(cls, *, tenant_id: int, flow_definition_id: int, flow_version_id: int):
        flow = await ApprovalScenarioRepository.get_flow_definition(flow_definition_id)
        if flow is None or flow.tenant_id != tenant_id:
            raise ValueError(f"flow not found: {flow_definition_id}")
        version = await ApprovalScenarioRepository.get_flow_version(flow_version_id)
        if version is None or version.flow_definition_id != flow_definition_id:
            raise ValueError(f"version not found: {flow_version_id}")
        nodes = await ApprovalScenarioRepository.list_node_definitions(tenant_id, version.id)
        return {**version.model_dump(), "nodes": [n.model_dump() for n in nodes]}

    @classmethod
    async def set_flow_nodes(
        cls,
        *,
        tenant_id: int,
        flow_definition_id: int,
        nodes_payload: list[dict],
        operator_user_id: int | None = None,
        operator_user_name: str | None = None,
        ip_address: str | None = None,
    ):
        flow = await ApprovalScenarioRepository.get_flow_definition(flow_definition_id)
        if flow is None or flow.tenant_id != tenant_id:
            raise ValueError(f"flow not found: {flow_definition_id}")
        current_version = await ApprovalScenarioRepository.get_active_flow_version(tenant_id, flow_definition_id)
        before_snapshot: dict | None = None
        if current_version:
            before_snapshot = current_version.definition_snapshot or {}
            current_version.is_active = False
            await ApprovalScenarioRepository.update_flow_version(current_version)
            new_version_no = current_version.version_no + 1
        else:
            new_version_no = 1
        new_version = await ApprovalScenarioRepository.create_flow_version(
            ApprovalFlowVersion(
                tenant_id=tenant_id,
                flow_definition_id=flow_definition_id,
                version_no=new_version_no,
                is_active=True,
                definition_snapshot={"nodes": nodes_payload},
            )
        )
        created = []
        for idx, node_data in enumerate(nodes_payload):
            row = await ApprovalScenarioRepository.create_node_definition(
                ApprovalNodeDefinition(
                    tenant_id=tenant_id,
                    flow_version_id=new_version.id,
                    node_code=node_data.get("node_code", f"node_{idx}"),
                    node_name=node_data.get("node_name", f"Node {idx + 1}"),
                    node_order=node_data.get("node_order", idx),
                    node_mode=node_data.get("node_mode", "or"),
                    approver_config=node_data.get("approver_config") or {},
                    extra_config=node_data.get("extra_config") or {},
                )
            )
            created.append(row.model_dump())
        if operator_user_id is not None:
            scenario_code: str | None = None
            scenario_name: str | None = None
            try:
                scenario = await ApprovalScenarioRepository.get_scenario(flow.scenario_id)
                if scenario is not None:
                    scenario_code = scenario.scenario_code
                    scenario_name = scenario.scenario_name
            except Exception:
                scenario_code = None
                scenario_name = None
            await AuditLogDao.ainsert_v2(
                tenant_id=tenant_id,
                operator_id=operator_user_id,
                operator_tenant_id=tenant_id,
                action="approval.flow.update",
                target_type="approval_flow",
                target_id=str(flow_definition_id),
                metadata={
                    "flow_definition_id": flow_definition_id,
                    "scenario_code": scenario_code,
                    "before_snapshot": before_snapshot,
                    "after_snapshot": {"nodes": nodes_payload},
                },
                operator_name=operator_user_name,
                object_name=flow.flow_name,
                note=scenario_name,
                ip_address=ip_address,
            )
        return {"flow_version_id": new_version.id, "version_no": new_version_no, "nodes": created}

    @classmethod
    async def list_open_exceptions(cls, *, tenant_id: int):
        from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository

        rows = await ApprovalQueryRepository.list_open_exceptions(tenant_id)
        result = []
        for row in rows:
            item = row.model_dump()
            instance = await ApprovalInstanceRepository.get_instance(row.instance_id)
            if instance:
                item["business_name"] = instance.business_name
                item["scenario_code"] = instance.scenario_code
                if instance.scenario_code == "app_publish_request" and row.exception_type == "execute_failed":
                    from bisheng.approval.domain.services.approval_runtime_handler_factory import build_runtime_handler

                    handler = await build_runtime_handler(instance.scenario_code)
                    item["can_mark_manually_completed"] = await handler.can_mark_manually_completed(instance)
                item["scenario_name"] = instance.scenario_name
                item["applicant_user_name"] = instance.applicant_user_name
            result.append(item)
        return result
