"""Authenticated Desktop title updates, without model admission or billing."""

import json

from fastapi import APIRouter, Depends, Request
from loguru import logger
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from bisheng.common.errcode.dsh import DshInternalErrorError, DshInvalidRequestError
from bisheng.dsh.api.dependencies import get_settings
from bisheng.dsh.api.endpoints.models import desktop_principal
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.audit_policy_runtime import read_user_audit_snapshot
from bisheng.dsh.domain.repositories.model_audit_title import DshModelAuditTitleRepository
from bisheng.dsh.domain.schemas.model_audit_title import AuditTitleUpdate
from bisheng.dsh.domain.services.model_audit_setting import DshModelAuditSettingService
from bisheng.dsh.domain.services.model_audit_title import DshModelAuditTitleService
from bisheng.dsh.operations_runtime import repository_scope

router = APIRouter(route_class=DshRoute)


def title_service(settings=Depends(get_settings)):
    modes = DshModelAuditSettingService(
        read_user_audit_snapshot, timeout_seconds=settings.audit_mode_read_timeout_seconds
    )
    return DshModelAuditTitleService(modes, lambda: repository_scope(DshModelAuditTitleRepository))


@router.post("/dsh/audit/conversations/title")
async def update_title(request: Request, principal=Depends(desktop_principal), service=Depends(title_service)):
    if request.url.query or request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
        raise DshInvalidRequestError()
    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise DshInvalidRequestError()
            raw.extend(chunk)
        command = AuditTitleUpdate.model_validate(json.loads(raw))
    except (ValueError, ValidationError, UnicodeError, RecursionError):
        raise DshInvalidRequestError() from None
    try:
        return await service.update(principal, command)
    except (SQLAlchemyError, RuntimeError, TimeoutError) as error:
        logger.warning("DSH audit title unavailable ({})", type(error).__name__)
        raise DshInternalErrorError() from None
