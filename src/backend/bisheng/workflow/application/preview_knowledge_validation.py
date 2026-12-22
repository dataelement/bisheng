"""Preserve preview binding authorization while returning every failing slot."""

import json

from bisheng.common.errcode.knowledge import ResourceReferenceInvalidError
from bisheng.permission.application.business_authorization import batch_check_business_actions
from bisheng.resource_reference.application.contracts import TargetType
from bisheng.resource_reference.application.error_details import reference_error_details
from bisheng.workflow.domain.services.reference_extractor import extract_workflow_version_references


async def require_preview_knowledge(
    session, identity, references, graph, repository, *, root=None, version=None, for_update=False
):
    shared_slots = set()
    for node in graph.get("nodes", []):
        data = node.get("data", {})
        params = {
            item["key"]: item.get("value") for group in data.get("group_params", []) for item in group.get("params", [])
        }
        if data.get("type") == "agent" and not params.get("user_auth", False):
            shared_slots.add(f"node:{data.get('id')}.knowledge_id")
    retained = set()
    if version is not None:
        retained = set(extract_workflow_version_references(json.loads(version.data_json)))
    shared = {ref for ref in references if ref in retained and ref.slot_key in shared_slots}
    targets = {ref.target for ref in references if ref.target.target_type == TargetType.KNOWLEDGE_SPACE}
    kinds = await repository.aget_knowledge_resource_types(
        session, [target.target_id for target in targets], for_update=for_update
    )
    failed = {
        target: "unavailable"
        for target in targets
        if target.target_id in kinds and kinds[target.target_id] not in {0, 1, 3}
    }
    failed_references = {ref for ref in references if ref.target in failed}
    for kind, allowed_types in (("knowledge_space", {3}), ("knowledge_library", {0, 1})):
        ids = tuple(
            sorted(
                {
                    ref.target.target_id
                    for ref in references
                    if ref.target in targets and ref not in shared and kinds.get(ref.target.target_id) in allowed_types
                }
            )
        )
        if not ids:
            continue
        actions = await batch_check_business_actions(
            identity, resource_type=kind, resource_ids=ids, actions=("visible",)
        )
        failed.update(
            {
                target: "unavailable"
                for target in targets
                if target.target_id in ids and "visible" not in actions.get(target.target_id, ())
            }
        )
        failed_references.update(ref for ref in references if ref not in shared and ref.target in failed)
    if shared:
        from bisheng.knowledge.domain.services.workflow_knowledge_authorization import aauthorized_knowledge_ids

        allowed = await aauthorized_knowledge_ids(
            identity_user_id=root.user_id,
            tenant_id=root.tenant_id,
            knowledge_ids=[int(ref.target.target_id) for ref in shared],
            access_scope="shared",
        )
        failed.update({ref.target: "unavailable" for ref in shared if int(ref.target.target_id) not in allowed})
        failed_references.update(ref for ref in shared if int(ref.target.target_id) not in allowed)
    if failed:
        # A C3-filtered absence cannot distinguish a missing resource from a foreign one.
        failed.update({target: "unavailable" for target in targets if target.target_id not in kinds})
        failed_references.update(
            ref for ref in references if ref.target.target_id not in kinds and ref.target in targets
        )
        raise ResourceReferenceInvalidError(
            reason="reference_target_invalid",
            reference_errors=reference_error_details(
                tuple(ref for ref in references if ref in failed_references),
                failed,
                graph,
                limit=None,
                include_parameter=True,
            ),
        )
    # Absent rows proceed only to the issued target-fact reader. It distinguishes
    # actual missing/foreign targets and rejects both before any execution.
