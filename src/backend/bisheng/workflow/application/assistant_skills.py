"""Canonical node selections backed by server-owned workflow grants.

The graph keeps its selected IDs and display summaries. The shared binding
table proves their origin; historical versions keep their original grants.
"""

from copy import deepcopy

from bisheng.assistant.domain.repositories.runtime_repository import RuntimeRepository
from bisheng.assistant.domain.services.skill_binding_service import SkillBindingService
from bisheng.common.errcode.assistant import AssistantSkillUnavailableError
from bisheng.linsight.application.assistant_skill_contracts import SkillBindingSummary
from bisheng.linsight.application.assistant_skills import AssistantSkillsPort


def skill_parameter(node):
    return next(
        (
            param
            for group in node.get("data", {}).get("group_params") or []
            for param in group.get("params", [])
            if param.get("key") == "skill_bindings"
        ),
        None,
    )


class WorkflowAssistantSkills:
    def __init__(self, *, port=None):
        self.port = port or AssistantSkillsPort()
        self.bindings = SkillBindingService(port=self.port)

    @staticmethod
    def owner_key(workflow_id):
        return "workflow:" + str(workflow_id)

    async def normalize(self, session, workflow_id, graph, editor, *, old_graph=None):
        result = deepcopy(graph)
        if not any(
            skill_parameter(node) is not None
            for node in (graph or {}).get("nodes", []) + (old_graph or {}).get("nodes", [])
        ):
            return result
        grants = await self.bindings.load(session, self.owner_key(workflow_id))
        by_id = {item.skill_id: item for item in grants}
        old_nodes = {
            node.get("data", {}).get("id", node.get("id")): node for node in (old_graph or {}).get("nodes", [])
        }
        for node in result.get("nodes", []):
            if node.get("data", {}).get("type") != "agent":
                continue
            node_id = node["data"].get("id", node.get("id"))
            old = skill_parameter(old_nodes.get(node_id, {}))
            # JSON owner/kind are never accepted as authority, including fields
            # stored before this feature existed. Only a real prior grant can
            # be retained by a collaborator who cannot select that skill now.
            retained = [
                by_id[item["skill_id"]]
                for item in (old or {}).get("value") or []
                if isinstance(item, dict) and item.get("skill_id") in by_id
            ]
            param = skill_parameter(node)
            if param is None:
                if old is None:
                    continue
                groups = node["data"].setdefault("group_params", [])
                groups.append({"name": "skills", "params": [deepcopy(old)]})
                param = groups[-1]["params"][0]
            values = param.get("value")
            ids = (
                [item.get("skill_id") if isinstance(item, dict) else item for item in values]
                if values is not None
                else [item.skill_id for item in retained]
            )
            selected = await self.port.validate_new_bindings(ids, editor, retained)
            param["value"] = [item.model_dump() for item in selected]
            for item in selected:
                by_id[item.skill_id] = item
        # Keep grants used by immutable published/older versions. Removing a
        # selection clears only that graph's references, never another version.
        await RuntimeRepository().areplace_bindings(
            session, self.owner_key(workflow_id), list(by_id.values()), editor.user_id
        )
        return result

    async def preview(self, session, workflow_id, graph, editor, *, version_id=None):
        if not any(skill_parameter(node) is not None for node in graph.get("nodes", [])):
            return graph
        from bisheng.core.context.tenant import get_current_tenant_id
        from bisheng.workflow.domain.repositories.workflow_version_repository import WorkflowVersionRepository

        root = await WorkflowVersionRepository.aget_root(session, workflow_id, get_current_tenant_id())
        if version_id is not None:
            version = await WorkflowVersionRepository.aget_version(session, root, int(version_id))
        else:
            versions = await WorkflowVersionRepository.alist_versions(session, root)
            version = max(versions, key=lambda item: item.id) if versions else None
        return await self.normalize(session, workflow_id, graph, editor, old_graph=version.data if version else None)

    async def resolve(self, session, workflow_id, values):
        configured = [SkillBindingSummary.model_validate(item) for item in values or []]
        if not configured:
            return []
        grants = {item.skill_id: item for item in await self.bindings.load(session, self.owner_key(workflow_id))}
        for item in configured:
            original = grants.get(item.skill_id)
            if original is None or original.owner_user_id != item.owner_user_id or original.kind != item.kind:
                raise AssistantSkillUnavailableError(skill_name=item.name, kind=item.kind, status="unavailable")
        return configured

    async def inspect(self, session, workflow_id, graph, editor, *, version_id=None):
        """Read-only diagnostics; a candidate list never grants an old binding."""
        nodes = [
            node
            for node in graph.get("nodes", [])
            if node.get("data", {}).get("type") == "agent" and skill_parameter(node) is not None
        ]
        if not nodes:
            return []
        from bisheng.core.context.tenant import get_current_tenant_id
        from bisheng.workflow.domain.repositories.workflow_version_repository import WorkflowVersionRepository

        root = await WorkflowVersionRepository.aget_root(session, workflow_id, get_current_tenant_id())
        versions = await WorkflowVersionRepository.alist_versions(session, root)
        version = (
            next((item for item in versions if item.id == version_id), None)
            if version_id
            else max(versions, key=lambda item: item.id)
            if versions
            else None
        )
        old_nodes = (
            {node.get("data", {}).get("id", node.get("id")): node for node in (version.data or {}).get("nodes", [])}
            if version
            else {}
        )
        grants = {item.skill_id: item for item in await self.bindings.load(session, self.owner_key(workflow_id))}
        selected, locations, errors = {}, [], []
        candidates = None
        for node in nodes:
            data = node.get("data", {})
            node_id = data.get("id", node.get("id"))
            old = skill_parameter(old_nodes.get(node_id, {}))
            retained = {
                item.get("skill_id") for item in (old or {}).get("value", []) if isinstance(item, dict)
            } & grants.keys()
            for value in skill_parameter(node).get("value") or []:
                ident = value.get("skill_id") if isinstance(value, dict) else value
                location = {
                    "node_id": node_id,
                    "node_name": data.get("name", ""),
                    "parameter_key": "skill_bindings",
                    "resource_type": "skill",
                    "target_id": str(ident),
                    "state": "unavailable",
                }
                if type(ident) is not int or ident <= 0:
                    errors.append(location)
                    continue
                if ident in retained:
                    binding = grants[ident]
                else:
                    if candidates is None:
                        candidates = {item.skill_id: item for item in await self.port.candidates(editor)}
                    binding = candidates.get(ident)
                if binding is None:
                    errors.append(location)
                    continue
                selected[ident] = binding
                locations.append((ident, location))
        states = {
            item.skill_id: item.status
            for item in await self.port.binding_states(list(selected.values()), source_tenant_id=root.tenant_id)
        }
        return errors + [location for ident, location in locations if states.get(ident) != "enabled"]
