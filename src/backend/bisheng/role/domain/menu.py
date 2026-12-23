"""Translate one role's stored menu to and from the public selection."""

from collections.abc import Iterable

from bisheng.database.models.role_access import WebMenuResource

UPLOAD = WebMenuResource.UPLOAD_PERSONAL_SKILL.value
# Roles created before the upload switch have neither key. Never regrant an explicit opt-out.
UPLOAD_OFF = "upload_personal_skill_off"
CREATE_DATA_SOURCE = WebMenuResource.CREATE_DATA_SOURCE.value


def _has_home(keys: set[str]) -> bool:
    return "home" in keys and ("workstation" in keys or "frontend" in keys)


def _has_knowledge(keys: set[str]) -> bool:
    return "knowledge" in keys and ("admin" in keys or "backend" in keys)


# Switches that are on until a role turns them off: (key, stored opt-out, whether the parent is on).
_DEFAULT_ON = (
    (UPLOAD, UPLOAD_OFF, _has_home),
    (CREATE_DATA_SOURCE, "create_data_source_off", _has_knowledge),
)
_MANAGED = {key for on, off, _ in _DEFAULT_ON for key in (on, off)}


def stored_role_menu(menu_ids: list[str]) -> list[str]:
    keys = set(menu_ids)
    result = [key for key in menu_ids if key not in _MANAGED]
    result.extend(on if on in keys else off for on, off, parent in _DEFAULT_ON if parent(keys))
    return result


def public_role_menu(menu_ids: Iterable[str]) -> list[str]:
    keys = dict.fromkeys(menu_ids)
    for on, off, parent in _DEFAULT_ON:
        if parent(set(keys)) and off not in keys:
            keys[on] = None
        else:
            keys.pop(on, None)
        keys.pop(off, None)
    return list(keys)
