"""Deterministic F048 OpenFGA authorization model builder.

The builder only produces JSON and checksums. Publishing is an explicit
maintenance/Catalog operation; importing this module has no OpenFGA side
effects.
"""

from __future__ import annotations

import copy
import json
from hashlib import sha256
from typing import Any

# Naming rule on this branch (2026-09-16): the release line owns the model
# version numbers; `3.0-vibe` never takes one. The name here is the release-line
# version this model is built on plus `-app`, the only thing this branch adds
# (the hosted-app `app` resource type). When a release-line model change is
# merged in, replace the number in front and keep the suffix. The name is only a
# readable label written into `authorization_model_release.model_version`; the
# runtime decides by checksum and never compares names, so a rename alone needs
# no re-publish.
#
# Why the rule exists — the numbers collided three times while two lines both
# bumped them:
# - v3: `3.0-vibe` (2026-08-18, visibility projection + `app`) and
#   `feat/3.0.0-beta2` (2026-09-04, F053's `service_account` subject) each named
#   their own shape v3.
# - v4: on the beta line, F053's technical markers (f6bf9f51f, beta1,
#   2026-09-09) and the contextual department membership each claimed a v4.
#   Two release folders own a feature numbered F054 —
#   `features/v3.0.0-beta1/054-contextual-department-membership` and
#   `features/v3.0.0/054-app-domain-runtime` (hosted apps); comments here name
#   the folder, never the bare number.
# - v5: `feat/3.0.0-beta1` cut v5 = v4 plus contextual department membership
#   (07c1c3b3a, 2026-09-11; `department#subtree_member` is `_this()`, supplied
#   per request by the trusted organization adapter), while `3.0-vibe` had
#   already called "v4 plus `app`" v5. The merge on 2026-09-15 was named v6.
#
# Current shape: release-line `f048-v5` plus `app`. `app` is modelled like the
# other flat, never-system-shared types (`channel`, `dashboard`), so it inherits
# the service-account subjects, the technical markers and contextual department
# membership without special cases. Environments that published it as `f048-v6`
# (114, 2026-09-15) hold the same model — checksum 3266b35a…, unchanged by the
# rename — and need no action.
# F118 retains the predecessor label and identifies its use-retirement shape.
# F022 adds the two enterprise market types (`dsh_market_plugin`,
# `dsh_market_workbench`); release-line numbering stays with the release line,
# so the branch only appends its suffix. Existing environments must publish it
# during a maintenance window (F022 upgrade-guide.md), never at startup.
# F003 (v3.1.0) scopes `publish` / `unpublish` to the two market types (enable /
# disable at manager level); same maintenance-window publication as F022.
# F017 (v3.2.0-beta2) adds `data_source`; publish it in a maintenance window as well.
MODEL_VERSION = "f048-v6-app-f118-f022-f003-f017"

DEFAULT_ACTION_CODES: tuple[str, ...] = (
    "manage_permission",
    "rename",
    "edit",
    "create_folder",
    "upload_file",
    "move",
    "download",
    "delete",
    "share",
    "publish",
    "unpublish",
)

MIGRATED_RESOURCE_TYPES: tuple[str, ...] = (
    "knowledge_space",
    "knowledge_library",
    "folder",
    "knowledge_file",
    "workflow",
    "assistant",
    "tool",
    "linsight_skill",
    "channel",
    "dashboard",
    # F054 hosted applications. Must be added together with the twin list in
    # permission/domain/services/catalog_policy.py: this one shapes the OpenFGA
    # model (miss it and every tuple write 400s), that one validates Catalog
    # rows on every snapshot load (miss it and Catalog reads raise outright).
    "app",
    # F022 enterprise market plugins and workbenches. Same twin-list rule as
    # `app`; both are system-owned with a revocable all-member grant.
    "dsh_market_plugin",
    "dsh_market_workbench",
    # F017 (v3.2.0-beta2) data sources: owned by their creator, granted as use or manage.
    "data_source",
)

OWNER_PROJECTION_RESOURCE_TYPES: tuple[str, ...] = ()

LEGACY_RESOURCE_TYPES: tuple[str, ...] = ("llm_server", "llm_model")

_OPENFGA_EMPTY_DEFAULTS: dict[str, object] = {
    "condition": "",
    "module": "",
    "object": "",
    "source_info": None,
}

RESOURCE_ACTION_SCOPES: dict[str, frozenset[str]] = {
    "manage_permission": frozenset(MIGRATED_RESOURCE_TYPES),
    "rename": frozenset({"folder", "knowledge_file"}),
    "edit": frozenset(
        {
            "knowledge_space",
            "folder",
            "knowledge_file",
            "knowledge_library",
            "workflow",
            "assistant",
            "tool",
            "linsight_skill",
            "channel",
            "dashboard",
            "app",
        }
    ),
    "create_folder": frozenset({"knowledge_space", "folder"}),
    "upload_file": frozenset({"knowledge_space", "folder"}),
    "move": frozenset({"folder", "knowledge_file"}),
    "download": frozenset({"folder", "knowledge_file"}),
    "delete": frozenset(MIGRATED_RESOURCE_TYPES),
    "share": frozenset({"knowledge_space", "knowledge_file", "workflow", "assistant", "app"}),
    "publish": frozenset({"workflow", "assistant", "app", "dsh_market_plugin", "dsh_market_workbench"}),
    "unpublish": frozenset({"workflow", "assistant", "app", "dsh_market_plugin", "dsh_market_workbench"}),
}

PARENT_TYPES: dict[str, tuple[str, ...]] = {
    "folder": (
        "knowledge_space",
        "knowledge_library",
        "folder",
    ),
    "knowledge_file": (
        "folder",
        "knowledge_space",
        "knowledge_library",
    ),
}

SYSTEM_SHARED_ACTION_TYPES: dict[str, frozenset[str]] = {
    "download": frozenset({"knowledge_space", "folder", "knowledge_file"}),
}

# These resource types are enumerated directly by ListObjects.  Folder and
# file visibility stays compositional because their list endpoints fetch a
# business candidate page first and then BatchCheck inherited permissions.
FLAT_VISIBLE_RESOURCE_TYPES: frozenset[str] = frozenset(set(MIGRATED_RESOURCE_TYPES) - set(PARENT_TYPES)) | frozenset(
    OWNER_PROJECTION_RESOURCE_TYPES
)


def _this() -> dict:
    return {"this": {}}


def _computed(relation: str) -> dict:
    return {"computedUserset": {"relation": relation}}


def _from(tupleset: str, relation: str) -> dict:
    return {
        "tupleToUserset": {
            "tupleset": {"relation": tupleset},
            "computedUserset": {"relation": relation},
        }
    }


def _union(*children: dict) -> dict:
    if len(children) == 1:
        return children[0]
    return {"union": {"child": list(children)}}


def _intersection(*children: dict) -> dict:
    return {"intersection": {"child": list(children)}}


def _wildcard_user_type() -> dict:
    return {"type": "user", "wildcard": {}}


TECHNICAL_MARKER_SUBJECTS: tuple[str, ...] = ("user:*", "service_account:*")


def _technical_marker_subject_types() -> list[dict]:
    """Subjects gated by Catalog and resource-state markers."""

    return [{"type": subject.removesuffix(":*"), "wildcard": {}} for subject in TECHNICAL_MARKER_SUBJECTS]


def _subject_types() -> list[dict]:
    return [
        {"type": "user"},
        {"type": "service_account"},
        {"type": "department", "relation": "member"},
        {"type": "department", "relation": "subtree_member"},
        {"type": "user_group", "relation": "member"},
        {"type": "user_group", "relation": "admin"},
    ]


def _visible_subject_types() -> list[dict]:
    """Subjects that canonical owner adapters may flatten into visibility."""

    return [
        *_subject_types(),
        {"type": "tenant", "relation": "member"},
        _wildcard_user_type(),
    ]


def _base_type_definitions() -> list[dict]:
    return [
        {"type": "user", "relations": {}, "metadata": None},
        {"type": "service_account", "relations": {}, "metadata": None},
        {
            "type": "system",
            "relations": {"super_admin": _this()},
            "metadata": {"relations": {"super_admin": {"directly_related_user_types": [{"type": "user"}]}}},
        },
        {
            "type": "tenant",
            "relations": {
                "admin": _this(),
                "member": _this(),
                "shared_to": _this(),
            },
            "metadata": {
                "relations": {
                    "admin": {"directly_related_user_types": [{"type": "user"}]},
                    "member": {"directly_related_user_types": [{"type": "user"}]},
                    "shared_to": {"directly_related_user_types": [{"type": "tenant"}]},
                }
            },
        },
        {
            "type": "department",
            "relations": {
                "parent": _this(),
                "child": _this(),
                "admin": _union(_this(), _from("parent", "admin")),
                "member": _this(),
                # Membership is supplied by the trusted organization adapter
                # as request-local tuples; never expand the child hierarchy.
                "subtree_member": _this(),
            },
            "metadata": {
                "relations": {
                    "parent": {"directly_related_user_types": [{"type": "department"}]},
                    "child": {"directly_related_user_types": [{"type": "department"}]},
                    "admin": {"directly_related_user_types": [{"type": "user"}]},
                    "member": {"directly_related_user_types": [{"type": "user"}]},
                    "subtree_member": {"directly_related_user_types": [{"type": "user"}]},
                }
            },
        },
        {
            "type": "user_group",
            "relations": {
                "admin": _this(),
                "member": _union(_this(), _computed("admin")),
            },
            "metadata": {
                "relations": {
                    "admin": {"directly_related_user_types": [{"type": "user"}]},
                    "member": {"directly_related_user_types": [{"type": "user"}]},
                }
            },
        },
    ]


def _catalog_release_type() -> dict:
    return {
        "type": "permission_catalog_release",
        "relations": {"active": _this()},
        "metadata": {
            "relations": {
                "active": {
                    "directly_related_user_types": _technical_marker_subject_types(),
                }
            }
        },
    }


def _model_release_type(action_codes: tuple[str, ...]) -> dict:
    relations: dict[str, dict] = {
        "catalog": _this(),
        "enabled_marker": _this(),
        "published": _from("catalog", "active"),
        "active": _intersection(
            _computed("enabled_marker"),
            _computed("published"),
        ),
    }
    metadata: dict[str, dict] = {
        "catalog": {"directly_related_user_types": [{"type": "permission_catalog_release"}]},
        "enabled_marker": {
            "directly_related_user_types": _technical_marker_subject_types(),
        },
    }
    for action in action_codes:
        marker = f"{action}_marker"
        relations[marker] = _this()
        relations[f"can_{action}"] = _intersection(
            _computed("published"),
            _computed(marker),
        )
        metadata[marker] = {
            "directly_related_user_types": _technical_marker_subject_types(),
        }
    for level in range(1, 5):
        marker = f"grant_level_{level}_marker"
        relations[marker] = _this()
        relations[f"can_grant_level_{level}"] = _intersection(
            _computed("published"),
            _computed(marker),
        )
        metadata[marker] = {
            "directly_related_user_types": _technical_marker_subject_types(),
        }
    return {
        "type": "permission_model_release",
        "relations": relations,
        "metadata": {"relations": metadata},
    }


def _permission_model_type(action_codes: tuple[str, ...]) -> dict:
    relations = {
        "release": _this(),
        "active": _from("release", "active"),
    }
    metadata = {"release": {"directly_related_user_types": [{"type": "permission_model_release"}]}}
    for action in action_codes:
        relations[f"can_{action}"] = _from("release", f"can_{action}")
    for level in range(1, 5):
        relations[f"can_grant_level_{level}"] = _from(
            "release",
            f"can_grant_level_{level}",
        )
    return {
        "type": "permission_model",
        "relations": relations,
        "metadata": {"relations": metadata},
    }


def _permission_grant_type(action_codes: tuple[str, ...]) -> dict:
    relations = {
        "model": _this(),
        "ordinary_assignee": _this(),
        "protected_assignee": _this(),
    }
    metadata = {
        "model": {"directly_related_user_types": [{"type": "permission_model"}]},
        "ordinary_assignee": {
            "directly_related_user_types": [*_subject_types(), {"type": "tenant", "relation": "member"}]
        },
        "protected_assignee": {"directly_related_user_types": [{"type": "user"}]},
    }
    for action in action_codes:
        relations[f"ordinary_can_{action}"] = _intersection(
            _computed("ordinary_assignee"),
            _from("model", f"can_{action}"),
        )
        relations[f"protected_can_{action}"] = _intersection(
            _computed("protected_assignee"),
            _from("model", f"can_{action}"),
        )
    for level in range(1, 5):
        relations[f"ordinary_can_grant_level_{level}"] = _intersection(
            _computed("ordinary_assignee"),
            _from("model", f"can_grant_level_{level}"),
        )
        relations[f"protected_can_grant_level_{level}"] = _intersection(
            _computed("protected_assignee"),
            _from("model", f"can_grant_level_{level}"),
        )
    return {
        "type": "permission_grant",
        "relations": relations,
        "metadata": {"relations": metadata},
    }


def _system_relation(
    *,
    type_name: str,
    parent_types: tuple[str, ...],
    action: str,
) -> dict:
    children: list[dict] = [_computed(f"system_{action}_marker")]
    if type_name in SYSTEM_SHARED_ACTION_TYPES[action]:
        children.append(_from("shared_with", "member"))
    if parent_types:
        children.append(_from("parent", f"system_can_{action}"))
    return _union(*children)


def _system_visible_relation(*, parent_types: tuple[str, ...]) -> dict:
    children: list[dict] = [
        _from("shared_with", "member"),
    ]
    if parent_types:
        children.append(_from("parent", "system_visible"))
    return _union(*children)


def _resource_type(type_name: str, action_codes: tuple[str, ...]) -> dict:
    parent_types = PARENT_TYPES.get(type_name, ())
    relations: dict[str, dict] = {
        "grant": _this(),
        "permission_enabled": _this(),
        "custom_mode": _this(),
        "shared_with": _this(),
        "public_reader": _this(),
        "system_download_marker": _this(),
        "system_use_marker": _this(),
    }
    metadata: dict[str, dict] = {
        "grant": {"directly_related_user_types": [{"type": "permission_grant"}]},
        "permission_enabled": {
            "directly_related_user_types": _technical_marker_subject_types(),
        },
        "custom_mode": {
            "directly_related_user_types": _technical_marker_subject_types(),
        },
        "shared_with": {"directly_related_user_types": [{"type": "tenant"}]},
        "public_reader": {"directly_related_user_types": [_wildcard_user_type()]},
        "system_download_marker": {"directly_related_user_types": [_wildcard_user_type()]},
        "system_use_marker": {"directly_related_user_types": [_wildcard_user_type()]},
    }
    if parent_types:
        relations["parent"] = _this()
        relations["inherit_mode"] = _this()
        metadata["parent"] = {"directly_related_user_types": [{"type": parent_type} for parent_type in parent_types]}
        metadata["inherit_mode"] = {
            "directly_related_user_types": _technical_marker_subject_types(),
        }

    relations["system_visible"] = _system_visible_relation(
        parent_types=parent_types,
    )
    if type_name in FLAT_VISIBLE_RESOURCE_TYPES:
        # Keep the top-level hot path as one direct relation so reverse
        # enumeration is proportional to the user's visible set. Public and
        # tenant-shared predicates stay as a second shallow system branch.
        relations["visible"] = _union(
            _this(),
            _computed("system_visible"),
        )
    else:
        # Child resources are checked from business candidates.  Their local
        # custom grants remain direct, while ordinary inheritance and system
        # visibility stay in the graph instead of being fanned out to every
        # descendant.
        relations["inherited_visible"] = _intersection(
            _from("parent", "visible"),
            _computed("inherit_mode"),
        )
        relations["visible"] = _union(
            _this(),
            _computed("inherited_visible"),
            _computed("system_visible"),
        )
    metadata["visible"] = {
        "directly_related_user_types": _visible_subject_types(),
    }

    for action in action_codes:
        relations[f"ordinary_can_{action}_from_grant"] = _from(
            "grant",
            f"ordinary_can_{action}",
        )
        relations[f"protected_can_{action}_from_grant"] = _from(
            "grant",
            f"protected_can_{action}",
        )
        relations[f"ordinary_custom_can_{action}"] = _intersection(
            _computed(f"ordinary_can_{action}_from_grant"),
            _computed("custom_mode"),
        )
        action_children = [
            _computed(f"protected_can_{action}_from_grant"),
            _computed(f"ordinary_custom_can_{action}"),
        ]
        if parent_types:
            inherited = f"inherited_can_{action}"
            relations[inherited] = _intersection(
                _from("parent", f"can_{action}"),
                _computed("inherit_mode"),
            )
            action_children.append(_computed(inherited))
        if action in SYSTEM_SHARED_ACTION_TYPES:
            system_relation = f"system_can_{action}"
            relations[system_relation] = _system_relation(
                type_name=type_name,
                parent_types=parent_types,
                action=action,
            )
            action_children.append(_computed(system_relation))
        relations[f"can_{action}"] = _intersection(
            _computed("permission_enabled"),
            _union(*action_children),
        )

    for level in range(1, 5):
        ordinary = f"ordinary_can_grant_level_{level}_from_grant"
        protected = f"protected_can_grant_level_{level}_from_grant"
        ordinary_custom = f"ordinary_custom_can_grant_level_{level}"
        relations[ordinary] = _from(
            "grant",
            f"ordinary_can_grant_level_{level}",
        )
        relations[protected] = _from(
            "grant",
            f"protected_can_grant_level_{level}",
        )
        relations[ordinary_custom] = _intersection(
            _computed(ordinary),
            _computed("custom_mode"),
        )
        grant_children = [
            _computed(protected),
            _computed(ordinary_custom),
        ]
        if parent_types:
            inherited = f"inherited_can_grant_level_{level}"
            relations[inherited] = _intersection(
                _from("parent", f"can_grant_level_{level}"),
                _computed("inherit_mode"),
            )
            grant_children.append(_computed(inherited))
        relations[f"can_grant_level_{level}"] = _intersection(
            _computed("permission_enabled"),
            _union(*grant_children),
        )

    return {
        "type": type_name,
        "relations": relations,
        "metadata": {"relations": metadata},
    }


def _legacy_resource_type(type_name: str) -> dict:
    relations = {
        "owner": _this(),
        "manager": _union(_this(), _computed("owner")),
        "editor": _union(_this(), _computed("manager")),
        "viewer": _union(
            _this(),
            _computed("editor"),
            _from("shared_with", "member"),
        ),
        "shared_with": _this(),
        "can_manage": _computed("manager"),
        "can_edit": _computed("editor"),
        "can_read": _computed("viewer"),
        "can_delete": _computed("owner"),
    }
    metadata = {
        "owner": {"directly_related_user_types": [{"type": "user"}]},
        "manager": {"directly_related_user_types": _subject_types()},
        "editor": {"directly_related_user_types": _subject_types()},
        "viewer": {"directly_related_user_types": _subject_types()},
        "shared_with": {"directly_related_user_types": [{"type": "tenant"}]},
    }
    return {
        "type": type_name,
        "relations": relations,
        "metadata": {"relations": metadata},
    }


def build_authorization_model_f048(
    action_codes: tuple[str, ...] = DEFAULT_ACTION_CODES,
) -> dict:
    """Build a fresh, deterministic model without publishing it."""

    normalized_actions = tuple(sorted(set(action_codes)))
    if not normalized_actions:
        raise ValueError("F048 authorization model requires at least one action")
    if {"use", "use_kb"} & set(normalized_actions):
        raise ValueError("The independent use action is retired")
    if any(
        not action or action != action.strip().casefold() or not action.replace("_", "").isalnum()
        for action in normalized_actions
    ):
        raise ValueError("F048 action codes must be normalized lowercase identifiers")

    type_definitions = _base_type_definitions()
    type_definitions.extend(
        (
            _catalog_release_type(),
            _model_release_type(normalized_actions),
            _permission_model_type(normalized_actions),
            _permission_grant_type(normalized_actions),
        )
    )
    type_definitions.extend(
        _resource_type(resource_type, normalized_actions)
        for resource_type in (
            *MIGRATED_RESOURCE_TYPES,
            *OWNER_PROJECTION_RESOURCE_TYPES,
        )
    )
    type_definitions.extend(_legacy_resource_type(resource_type) for resource_type in LEGACY_RESOURCE_TYPES)
    return {
        "schema_version": "1.1",
        "type_definitions": type_definitions,
    }


def canonicalize_authorization_model(model: dict[str, Any]) -> dict[str, Any]:
    """Remove empty protobuf defaults added by OpenFGA model responses."""

    def canonicalize(value: Any) -> Any:
        if isinstance(value, list):
            return [canonicalize(item) for item in value]
        if not isinstance(value, dict):
            return value
        return {
            key: canonicalize(item)
            for key, item in value.items()
            if key not in _OPENFGA_EMPTY_DEFAULTS or item != _OPENFGA_EMPTY_DEFAULTS[key]
        }

    return canonicalize(model)


def authorization_model_checksum(model: dict[str, Any]) -> str:
    """Return the lowercase SHA-256 of canonical model JSON."""

    canonical = json.dumps(
        canonicalize_authorization_model(model),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(canonical.encode()).hexdigest()


def required_relations_checksum(model: dict) -> str:
    """Checksum the type/relation surface used by runtime readiness."""

    surface = {definition["type"]: sorted(definition.get("relations", {})) for definition in model["type_definitions"]}
    canonical = json.dumps(surface, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode()).hexdigest()


def get_authorization_model_f048() -> dict:
    """Return an isolated model copy for release tooling."""

    return copy.deepcopy(build_authorization_model_f048())
