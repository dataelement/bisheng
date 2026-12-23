"""Workflow display fields shared by viewers, chat shares and visitors."""

from copy import deepcopy

_NODE_FIELDS = frozenset({"id", "type", "position"})
_NODE_DATA_FIELDS = frozenset({"id", "type", "name"})
_EDGE_FIELDS = frozenset({"id", "source", "target", "sourceHandle", "targetHandle", "type"})


def _select(data: dict, fields: frozenset[str]) -> dict:
    if not isinstance(data, dict):
        return {}
    return {key: deepcopy(value) for key, value in data.items() if key in fields}


def workflow_graph_view(graph: object) -> dict:
    if not isinstance(graph, dict):
        return {"nodes": [], "edges": []}
    nodes = []
    for source in graph.get("nodes", []):
        if not isinstance(source, dict):
            continue
        node = _select(source, _NODE_FIELDS)
        data = source.get("data")
        data = data if isinstance(data, dict) else {}
        view = _select(data, _NODE_DATA_FIELDS)
        # The chat input adapter needs tab and parameter identities, not saved
        # values, prompts, credentials, source code or any executable settings.
        if data.get("type") == "input":
            tab = data.get("tab")
            if isinstance(tab, dict):
                view["tab"] = {"value": tab.get("value")}
            view["group_params"] = [
                {
                    "params": [
                        _select(param, frozenset({"key", "tab"}))
                        for param in group.get("params", [])
                        if isinstance(param, dict)
                    ]
                }
                for group in data.get("group_params", [])
                if isinstance(group, dict)
            ]
        node["data"] = view
        nodes.append(node)
    return {
        "nodes": nodes,
        "edges": [_select(edge, _EDGE_FIELDS) for edge in graph.get("edges", []) if isinstance(edge, dict)],
        "viewport": _select(graph.get("viewport", {}), frozenset({"x", "y", "zoom"})),
    }


# Configuration fields only. Code and prompts are part of the copied workflow.
_CREDENTIAL_SUFFIXES = (
    "password",
    "passwd",
    "apikey",
    "secret",
    "secretkey",
    "accesskey",
    "privatekey",
    "token",
    "authorization",
    "credential",
    "credentials",
    "cookie",
    "connectionstring",
)


def _credential_field(name: object) -> bool:
    if not isinstance(name, str):
        return False
    normalized = name.lower().replace("_", "").replace("-", "")
    return normalized in {"dbusername", "dbaddress", "dbname", "databaseurl"} or normalized.endswith(
        _CREDENTIAL_SUFFIXES
    )


def _copy_config(value):
    if isinstance(value, list):
        return [_copy_config(item) for item in value]
    if not isinstance(value, dict):
        return value
    # Nodes store both nested settings and named parameter records.
    sensitive = any(_credential_field(value.get(field)) for field in ("key", "name", "type"))
    return {
        key: ""
        if _credential_field(key) or (sensitive and key in {"value", "default", "defaultValue"})
        else _copy_config(item)
        for key, item in value.items()
    }


def workflow_copy_graph(graph: dict | None) -> dict | None:
    if graph is None:
        return None
    from bisheng.data_source.domain.services.app_binding import reset_identity

    return reset_identity(
        {key: _copy_config(graph[key]) for key in ("nodes", "edges", "viewport") if key in graph}
    )
