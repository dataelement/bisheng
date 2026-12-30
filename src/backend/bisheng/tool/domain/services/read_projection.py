"""Copy-only credential projection for tool list/read responses."""

import json
from copy import deepcopy

from bisheng.common.errcode.tool import ToolCredentialTargetChangedError
from bisheng.tool.domain.const import ToolPresetType
from bisheng_langchain.gpts.tools.code_interpreter.runtime_limit import runtime_limit
from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_DESCRIPTION, IMAGE_TOOL_KEYS

MASK = "********"
_SECRET_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "api_secret",
        "password",
        "db_password",
        "secret",
        "secret_key",
        "access_token",
        "authorization",
        "token",
        "client_secret",
    }
)


def _secret_key(key: object) -> bool:
    name = str(key).lower().replace("-", "_")
    return name in _SECRET_KEYS or name.endswith(("_api_key", "_secret", "_password", "_access_key"))


def mask_configuration(value):
    """Handle nested lists and JSON-encoded configs without changing the source."""
    if isinstance(value, dict):
        return {key: MASK if _secret_key(key) and item else mask_configuration(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask_configuration(item) for item in value]
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (ValueError, TypeError):
            return value
        if isinstance(decoded, dict | list):
            return json.dumps(mask_configuration(decoded), ensure_ascii=False)
    return value


def _child_identity_extra(child: dict) -> str | None:
    """Desktop resolves custom tool invocation names from these public identifiers."""
    field = {
        ToolPresetType.API.value: "operationId",
        ToolPresetType.MCP.value: "name",
    }.get(child.get("is_preset"))
    if field is None:
        return None
    extra = child.get("extra")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            return None
    name = extra.get(field) if isinstance(extra, dict) else None
    return json.dumps({field: name}, ensure_ascii=False) if isinstance(name, str) and name else None


def tool_read_view(model, *, include_configuration: bool):
    """The editor may inspect config shape; use-only callers only need metadata.

    Build from ``model_dump`` rather than mutating a ``model_copy`` of a live
    SQLAlchemy instance: assigning ``extra`` on a copied ORM graph can raise
    ``ObjectDereferencedError`` once the parent has been garbage-collected.
    """
    data = model.model_dump()
    data["api_key"] = MASK if data.get("api_key") else data.get("api_key")
    data["extra"] = mask_configuration(data.get("extra")) if include_configuration else "{}"
    data["openapi_schema"] = mask_configuration(data.get("openapi_schema")) if include_configuration else ""
    for child in data.get("children") or []:
        if isinstance(child, dict):
            if (
                data.get("is_preset") == ToolPresetType.PRESET.value
                and child.get("is_preset") == ToolPresetType.PRESET.value
                and child.get("tool_key") in IMAGE_TOOL_KEYS
            ):
                child["desc"] = IMAGE_DESCRIPTION
                params = child.get("api_params") or []
                if not any(p.get("name") == "image_refs" for p in params):
                    child["api_params"] = [
                        *params,
                        {
                            "name": "image_refs",
                            "in": "query",
                            "description": "参考图",
                            "required": False,
                            "schema": {"type": "array", "items": {"type": "string"}},
                        },
                    ]
            if (
                data.get("is_preset") == ToolPresetType.PRESET.value
                and child.get("tool_key") == "bisheng_code_interpreter"
            ):
                config = json.loads(model.extra or "{}")
                seconds = runtime_limit(config if isinstance(config, dict) else {})
                child["desc"] = f"支持执行 Python 和 Shell 代码。单次最多运行 {seconds} 秒，脚本完成后立即返回。"
            child["extra"] = (
                mask_configuration(child.get("extra")) if include_configuration else _child_identity_extra(child)
            )
    return type(model).model_validate(data)


def restore_masked_configuration(submitted, original, *, same_target=True):
    """Restore masks by exact field/list position, only for recognized secrets."""
    if isinstance(submitted, str) and isinstance(original, str):
        try:
            new_data, old_data = json.loads(submitted), json.loads(original)
        except (ValueError, TypeError):
            return submitted
        if isinstance(new_data, dict | list) and isinstance(old_data, type(new_data)):
            return json.dumps(
                restore_masked_configuration(new_data, old_data, same_target=same_target), ensure_ascii=False
            )
    if isinstance(submitted, dict) and isinstance(original, dict):
        # MCP connects during discovery. Bind nested headers to this server's
        # actual URL, even if the parent tool's server_host did not change.
        same_target = same_target and submitted.get("url") == original.get("url")
        result = {}
        for key, value in submitted.items():
            if _secret_key(key) and value == MASK and key in original:
                if not same_target:
                    raise ToolCredentialTargetChangedError()
                result[key] = original[key]
            else:
                result[key] = restore_masked_configuration(value, original.get(key), same_target=same_target)
        return result
    if isinstance(submitted, list) and isinstance(original, list):
        return [
            restore_masked_configuration(value, original[i] if i < len(original) else None, same_target=same_target)
            for i, value in enumerate(submitted)
        ]
    return submitted


def merge_masked_configuration(original: dict, submitted: dict) -> dict:
    """Merge a partial editor config recursively; lists remain explicit replacements."""
    if not isinstance(original, dict) or not isinstance(submitted, dict):
        raise ValueError("Tool configuration must be an object")
    result = deepcopy(original)
    for key, value in submitted.items():
        old = original.get(key)
        if isinstance(old, dict) and isinstance(value, dict):
            result[key] = merge_masked_configuration(old, value)
        elif _secret_key(key) and value == MASK and key in original:
            result[key] = deepcopy(old)
        else:
            result[key] = restore_masked_configuration(value, old)
    return result


def preserved_api_key(submitted, original, *, same_target):
    """A mask only authorizes reuse at the saved service address."""
    if submitted != MASK:
        return submitted
    if not same_target and original:
        raise ToolCredentialTargetChangedError()
    return original
