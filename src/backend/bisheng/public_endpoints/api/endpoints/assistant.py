"""Published assistant HTTP and WebSocket adapters."""

from __future__ import annotations

import secrets
from hashlib import sha256
from uuid import UUID

from fastapi import APIRouter, File, Header, Request, Response, UploadFile, WebSocket
from fastapi import status as http_status
from loguru import logger

from bisheng.api.v1.chat import chat_manager
from bisheng.assistant.application.runtime import AssistantRuntimeApplication
from bisheng.assistant.domain.schemas.runtime import ContextCreateRequest
from bisheng.assistant.domain.services.attachment_service import AttachmentService
from bisheng.assistant.domain.services.published_assistant_service import PublishedAssistantService
from bisheng.common.chat.types import WorkType
from bisheng.common.errcode.assistant import AssistantWorkspaceUnavailableError
from bisheng.common.errcode.public_endpoints import PublicAccessError
from bisheng.common.schemas.api import resp_200
from bisheng.public_endpoints.api.exception_handlers import deny_public_websocket
from bisheng.public_endpoints.domain.services.guest_policy import public_execution
from bisheng.public_endpoints.domain.services.public_projection import public_assistant_view

router = APIRouter(prefix="/assistant", tags=["PublicAPI", "Assistant"])

GUEST_COOKIE = "assistant_guest_nonce"


@router.post("/{assistant_id}/contexts")
async def create_public_context(assistant_id: UUID, body: ContextCreateRequest, request: Request, response: Response):
    identifier = assistant_id.hex
    if body.debug or body.workflow_id or body.node_id or (body.assistant_id and body.assistant_id != identifier):
        raise AssistantWorkspaceUnavailableError()
    nonce = request.cookies.get(GUEST_COOKIE) or secrets.token_urlsafe(32)
    async with public_execution("assistant", identifier) as execution:
        receipt = await AssistantRuntimeApplication().create_context(
            ContextCreateRequest(assistant_id=identifier, chat_id=body.chat_id),
            execution.operator,
            public_subject=execution.session_subject,
            guest_nonce=nonce,
        )
    response.set_cookie(
        GUEST_COOKIE,
        nonce,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        max_age=86400,
        path="/",  # Client API requests may be proxied through /workspace.
    )
    return resp_200(receipt.model_dump())


@router.post("/{assistant_id}/contexts/{context_id}/attachments")
async def upload_public_attachment(
    assistant_id: UUID,
    context_id: str,
    request: Request,
    file: UploadFile = File(...),
    upload_receipt: str = Header(..., alias="X-Assistant-Upload-Receipt"),
):
    nonce = request.cookies.get(GUEST_COOKIE, "")
    maximum = await AttachmentService.current_maximum_bytes()
    async with public_execution("assistant", assistant_id.hex) as execution:
        app = AssistantRuntimeApplication(maximum_bytes=maximum)
        await app.verify_guest(context_id, upload_receipt, nonce, execution.session_subject)
        try:
            data = await file.read(maximum + 1)
            return resp_200(
                await app.upload(
                    context_id,
                    file.filename,
                    data,
                    execution.operator,
                    public_subject=execution.session_subject,
                    guest_nonce=nonce,
                )
            )
        finally:
            await file.close()


@router.get("/info/{assistant_id}")
async def get_assistant_info(request: Request, assistant_id: UUID):
    del request
    normalized_id = assistant_id.hex
    async with public_execution("assistant", normalized_id) as execution:
        data = await PublishedAssistantService.get_info(normalized_id, execution.operator)
        # The anonymous channel exposes no way to create a share link, and a
        # super-admin operator would short-circuit the check to True. Reporting
        # that to a visitor is misleading and leaks whether the app is shareable.
        return resp_200(data=public_assistant_view(data))


@router.websocket("/chat/{assistant_id}")
async def assistant_ws(
    *,
    websocket: WebSocket,
    assistant_id: str,
    chat_id: str | None = None,
    flow_lease_id: str | None = None,
):
    try:
        normalized_id = UUID(assistant_id).hex
        nonce = websocket.cookies.get(GUEST_COOKIE) or secrets.token_urlsafe(32)
        websocket.state.assistant_source_channel = "assistant_public_chat"
        websocket.state.assistant_external_subject_key = sha256(nonce.encode()).hexdigest()
        async with public_execution("assistant", normalized_id) as execution:
            await PublishedAssistantService.validate_websocket_session(
                assistant_id=normalized_id,
                chat_id=chat_id,
                session_subject=execution.session_subject,
            )
            await chat_manager.dispatch_client(
                websocket,
                normalized_id,
                chat_id,
                execution.operator,
                WorkType.GPTS,
                websocket,
                session_subject=execution.session_subject,
                flow_lease_id=flow_lease_id,
            )
    except PublicAccessError as exc:
        await deny_public_websocket(websocket, exc)
    except Exception as exc:
        logger.opt(exception=True).error("public assistant websocket failed")
        await websocket.close(code=http_status.WS_1011_INTERNAL_ERROR, reason=str(exc))
