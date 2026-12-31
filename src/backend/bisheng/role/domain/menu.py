"""Translate one role's stored menu to and from the public selection."""

from collections.abc import Iterable

from bisheng.database.models.role_access import WebMenuResource

UPLOAD = WebMenuResource.UPLOAD_PERSONAL_SKILL.value
# Roles created before the upload switch have neither key. Never regrant an explicit opt-out.
UPLOAD_OFF = "upload_personal_skill_off"


def _has_capabilities(keys: set[str]) -> bool:
    return "capabilities" in keys and ("workstation" in keys or "frontend" in keys)


def stored_role_menu(menu_ids: list[str]) -> list[str]:
    keys = set(menu_ids)
    result = [key for key in menu_ids if key not in (UPLOAD, UPLOAD_OFF)]
    if _has_capabilities(keys):
        result.append(UPLOAD if UPLOAD in keys else UPLOAD_OFF)
    return result


def public_role_menu(menu_ids: Iterable[str]) -> list[str]:
    keys = dict.fromkeys(menu_ids)
    if _has_capabilities(set(keys)) and UPLOAD_OFF not in keys:
        keys[UPLOAD] = None
    else:
        keys.pop(UPLOAD, None)
    keys.pop(UPLOAD_OFF, None)
    return list(keys)
