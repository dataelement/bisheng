"""Visitor-only read views. Execution and editor models remain server-side."""

from copy import deepcopy

from fastapi.encoders import jsonable_encoder

from bisheng.workflow.domain.services.read_projection import workflow_graph_view

_DISPLAY_FIELDS = frozenset(
    {"id", "name", "description", "desc", "logo", "status", "flow_type", "create_time", "update_time"}
)


def _select(data: dict, fields: frozenset[str]) -> dict:
    if not isinstance(data, dict):
        return {}
    return {key: deepcopy(value) for key, value in data.items() if key in fields}


def public_workflow_view(data: object) -> dict:
    """Only the public HTTP adapter uses this; never persist the result."""
    payload = jsonable_encoder(data)
    result = _select(payload, _DISPLAY_FIELDS | {"guide_word", "guide_question"})
    result["data"] = workflow_graph_view(payload.get("data"))
    result["can_share"] = False
    return result


def public_assistant_view(data: object) -> dict:
    """Linked apps are metadata only, even when an unpublished graph is linked."""
    payload = jsonable_encoder(data)
    # Keep the published app's user-facing guidance, not author/runtime settings.
    result = _select(
        payload, _DISPLAY_FIELDS | {"guide_word", "guide_question", "opening_remarks", "suggested_questions"}
    )
    for collection in ("flow_list", "tool_list", "knowledge_list"):
        result[collection] = [
            _select(item, _DISPLAY_FIELDS) for item in payload.get(collection, []) if isinstance(item, dict)
        ]
    result["can_share"] = False
    return result
