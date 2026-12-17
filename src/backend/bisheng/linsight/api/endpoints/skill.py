"""Tenant custom skill management API (F035 Track D, contract C3 + 2026-06-12 increment).

Management endpoints require tenant admin; ``/skill/selectable`` serves the
end-user picker with plain login auth. built-in skills are not addressable
here — unknown names answer 11053 without leaking existence (design §7.5).
"""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.linsight import SkillFileTooLargeError, SkillValidationError
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, get_current_tenant_id
from bisheng.linsight.domain.schemas.skill_schema import (
    SkillAutoEnabledUpdate,
    SkillCreateForm,
    SkillDefaultCheckedUpdate,
    SkillGiteeImportRequest,
    SkillGitHubImportRequest,
    SkillRecommendationUpdate,
    SkillStatusUpdate,
    SkillUsageModeUpdate,
)
from bisheng.linsight.domain.services.skill_service import SkillService
from bisheng.linsight.domain.services.skill_store import (
    resolve_skill_unpacked_limit,
    resolve_skill_upload_limit,
    slugify_pinyin,
)

router = APIRouter(prefix="/skill", tags=["LinsightSkill"])


def _current_tenant_id() -> int:
    return get_current_tenant_id() or DEFAULT_TENANT_ID


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read()
    limit = await resolve_skill_upload_limit()
    if len(data) > limit:
        raise SkillFileTooLargeError(limit_mb=limit // (1024 * 1024))
    return data


def _require_form(
    display_name: str | None, name: str | None, description: str | None, content: str | None
) -> SkillCreateForm:
    missing = [
        label
        for label, value in (
            ("display_name", display_name),
            ("name", name),
            ("description", description),
            ("content", content),
        )
        if not value
    ]
    if missing:
        raise SkillValidationError(msg=f"missing required fields: {', '.join(missing)}")
    return SkillCreateForm(display_name=display_name, name=name, description=description, content=content)


@router.get("", summary="Tenant custom skill list (management)")
async def list_skills(
    keyword: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    page_data = await SkillService().get_page(keyword=keyword, enabled=enabled, page=page, page_size=page_size)
    return resp_200(page_data)


@router.get("/selectable", summary="Enabled skills for the end-user picker")
async def selectable_skills(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    return resp_200(await SkillService().get_selectable(login_user.user_id))


@router.get("/runtime/catalog", summary="Skills available to the current user's runtime")
async def runtime_skill_catalog(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    return resp_200(await SkillService().get_runtime_catalog(login_user.user_id))


@router.get("/runtime/{skill_id}/bundle", summary="Authorized versioned skill bundle")
async def runtime_skill_bundle(
    skill_id: int,
    version: str = Query(..., pattern=r"^[a-f0-9]{64}$"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Response:
    bundle = await SkillService().get_runtime_bundle(_current_tenant_id(), skill_id, version, login_user.user_id)
    return Response(
        bundle,
        media_type="application/zip",
        headers={
            "Cache-Control": "no-store",
            "X-Skill-Archive-Sha256": hashlib.sha256(bundle).hexdigest(),
        },
    )


@router.get("/slugify", summary="Suggest a skill ID from a display name (pypinyin)")
async def slugify_skill_name(
    text: str = Query(..., max_length=255),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    # Single source of truth with the SOP migration script (skill_store.slugify_pinyin).
    return resp_200({"slug": slugify_pinyin(text)})


@router.get("/upload-limit", summary="Effective skill upload size caps (drives the upload dialog)")
async def get_upload_limit(login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Declared before /{name} so the literal path is not swallowed by the name route."""
    max_size = await resolve_skill_upload_limit()
    max_unpacked = await resolve_skill_unpacked_limit()
    return resp_200(
        data={
            "max_size_bytes": max_size,
            "max_size_mb": max_size // (1024 * 1024),
            "max_unpacked_bytes": max_unpacked,
            "max_unpacked_mb": max_unpacked // (1024 * 1024),
        }
    )


@router.get("/{name}", summary="Skill detail (frontmatter + body + bundle file tree)")
async def get_skill(
    name: str,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    return resp_200(await SkillService().get_detail(_current_tenant_id(), name))


@router.get("/{name}/file", summary="Read a bundle asset (read-only)")
async def get_skill_file(
    name: str,
    path: str = Query(..., description="Bundle-relative file path"),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    return resp_200(await SkillService().read_bundle_file(_current_tenant_id(), name, path))


@router.post("", summary="Create skill: multipart (.md/.zip/.skill) or form fields")
async def create_skill(
    file: UploadFile | None = File(default=None),
    display_name: str | None = Form(default=None),
    name: str | None = Form(default=None),
    description: str | None = Form(default=None),
    content: str | None = Form(default=None),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    service = SkillService()
    tenant_id = _current_tenant_id()
    if file is not None:
        data = await _read_upload(file)
        detail = await service.create_from_upload(tenant_id, login_user.user_id, file.filename or "", data)
    else:
        form = _require_form(display_name, name, description, content)
        detail = await service.create_from_form(tenant_id, login_user.user_id, form)
    return resp_200(detail)


@router.post("/import-github", summary="Import a skill from a public GitHub directory URL")
async def import_skill_from_github(
    payload: SkillGitHubImportRequest,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    detail = await SkillService().create_from_github(_current_tenant_id(), login_user.user_id, payload.url)
    return resp_200(detail)


@router.post("/import-gitee", summary="Import a skill from a public Gitee directory URL")
async def import_skill_from_gitee(
    payload: SkillGiteeImportRequest,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    detail = await SkillService().create_from_gitee(_current_tenant_id(), login_user.user_id, payload.url)
    return resp_200(detail)


@router.put("/{name}", summary="Edit skill: form (SKILL.md only) or multipart (whole-bundle replace)")
async def update_skill(
    name: str,
    file: UploadFile | None = File(default=None),
    display_name: str | None = Form(default=None),
    description: str | None = Form(default=None),
    content: str | None = Form(default=None),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    service = SkillService()
    tenant_id = _current_tenant_id()
    if file is not None:
        data = await _read_upload(file)
        detail = await service.update_from_upload(tenant_id, name, file.filename or "", data)
    else:
        form = _require_form(display_name, name, description, content)
        detail = await service.update_from_form(tenant_id, name, form)
    return resp_200(detail)


@router.patch("/{name}/status", summary="Enable / disable skill")
async def set_skill_status(
    name: str,
    payload: SkillStatusUpdate,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    cleared = await SkillService().set_status(name, payload.enabled)
    return resp_200({"ok": True, "recommendation_cleared": cleared})


@router.patch("/{name}/recommended", summary="Recommend an enterprise skill on the new chat page")
async def set_skill_recommended(
    name: str,
    payload: SkillRecommendationUpdate,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    await SkillService().set_recommended(name, payload.recommended)
    return resp_200({"ok": True})


@router.patch("/{name}/default-checked", summary="Preselect / un-preselect skill in the end-user picker")
async def set_skill_default_checked(
    name: str,
    payload: SkillDefaultCheckedUpdate,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    await SkillService().set_default_checked(name, payload.default_checked)
    return resp_200({"ok": True})


@router.patch("/{name}/auto-enabled", summary="Auto-enable a skill: hidden from end-user pickers, always available")
async def set_skill_auto_enabled(
    name: str,
    payload: SkillAutoEnabledUpdate,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    cleared = await SkillService().set_auto_enabled(name, payload.auto_enabled)
    return resp_200({"ok": True, "recommendation_cleared": cleared})


@router.patch("/{name}/usage-mode", summary="Set how users get an enterprise skill in workbench chat")
async def set_skill_usage_mode(
    name: str,
    payload: SkillUsageModeUpdate,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    return resp_200(await SkillService().set_usage_mode(name, payload.usage_mode))


@router.delete("/{name}", summary="Delete skill (whole bundle dir)")
async def delete_skill(
    name: str,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
) -> UnifiedResponseModel:
    await SkillService().delete(_current_tenant_id(), name)
    return resp_200({"ok": True})
