"""API-key authenticated assistant adapters."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketException
from fastapi import status as http_status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse
from loguru import logger

from bisheng.api.services.assistant import AssistantService
from bisheng.api.v1.chat import chat_manager
from bisheng.api.v1.schemas import OpenAIChatCompletionReq
from bisheng.assistant.domain.services.published_assistant_service import PublishedAssistantService
from bisheng.chat_session.application.chat.client import ChatMessageExecution
from bisheng.common.chat.types import WorkType
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError
from bisheng.common.errcode.workstation import DepartmentDailyChatConcurrentLimitError
from bisheng.common.schemas.api import PageData, resp_200
from bisheng.common.schemas.telemetry.event_data_schema import ApplicationAliveEventData, ApplicationProcessEventData
from bisheng.common.services import telemetry_service
from bisheng.core.logger import trace_id_var
from bisheng.department.domain.services.department_flow_service import (
    DepartmentFlowService,
    SlotOutcome,
)
from bisheng.open_api.application.access_context import open_api_access_context, validate_bearer
from bisheng.open_api.domain.context import OpenApiExecutionSnapshot, get_current_open_api_principal
from bisheng.open_api.domain.http_status import openai_stream_error
from bisheng.open_api.domain.scopes import OpenApiScopeMarker, open_api_scope
from bisheng.open_api.domain.services.credential_watcher import watch_websocket_credential
from bisheng.open_api.domain.services.session_subject_service import session_subject_from_principal
from bisheng.open_endpoints.domain.streaming import STREAM_RESPONSE_HEADERS, stream_with_heartbeat
from bisheng.open_endpoints.domain.utils import get_open_api_operator
from bisheng.utils import get_request_ip

router = APIRouter(prefix="/assistant", tags=["OpenAPI", "Assistant"])


def _assistant_id_from_model(model: str) -> str:
    """`model` carries the assistant ID; a malformed ID is a 400 field error."""
    try:
        return UUID(model).hex
    except (TypeError, ValueError, AttributeError):
        raise RequestValidationError(
            [
                {
                    "type": "uuid_parsing",
                    "loc": ("body", "model"),
                    "msg": "Input should be a valid UUID (the assistant ID)",
                    "input": model,
                }
            ]
        ) from None


async def _stream_with_error_event(
    stream: AsyncIterator[str],
    request: Request,
    heartbeat_event: str,
    renew_task=None,
    lease=None,
) -> AsyncIterator[str]:
    """Follow the OpenAI streaming error convention when the stream fails midway:
    send one `data: {"error": {...}}` event, then `data: [DONE]`.

    Idle gaps emit ``heartbeat_event`` so a reverse proxy does not treat the
    stream as a dead connection. The department execution lease is released
    when the stream really ends — the endpoint has long returned by then.
    """
    try:
        async for item in stream_with_heartbeat(request, stream, heartbeat_event=heartbeat_event):
            yield item
    except Exception as exc:
        logger.opt(exception=True).error("assistant streaming failed")
        yield f"data: {json.dumps(openai_stream_error(exc), ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
    finally:
        await DepartmentFlowService.stop_renewal(renew_task, lease)


@router.post("/chat/completions")
@open_api_scope("assistant:invoke", session=True)
async def assistant_chat_completions(request: Request, req_data: OpenAIChatCompletionReq):
    assistant_id = _assistant_id_from_model(req_data.model)
    logger.info(
        "act=assistant_chat_completions assistant_id={} stream={} ip={}",
        req_data.model,
        req_data.stream,
        get_request_ip(request),
    )
    try:
        operator = get_open_api_operator()
        started = time.time()
        # Department concurrency: no page lease on the open API. Non-streaming
        # covers ``complete``; streaming hands the same lease to the generator.
        flow_outcome, flow_lease = await DepartmentFlowService.ensure_lease(operator)
        if flow_outcome is SlotOutcome.REJECTED:
            raise DepartmentDailyChatConcurrentLimitError()
        flow_renew_task = DepartmentFlowService.start_renewal(flow_lease) if flow_lease else None
        try:
            completion, assistant_info = await PublishedAssistantService.complete(
                assistant_id=assistant_id,
                model=req_data.model,
                messages=req_data.messages,
                stream=req_data.stream,
                temperature=req_data.temperature,
                operator=operator,
            )
        except BaseException:
            # The streaming generator never runs when ``complete`` fails, so the
            # lease must be released here.
            await DepartmentFlowService.stop_renewal(flow_renew_task, flow_lease)
            raise
        if completion.stream is not None:
            # Released inside the generator, when the stream really ends.
            return StreamingResponse(
                _stream_with_error_event(
                    completion.stream,
                    request,
                    completion.heartbeat_event or ": ping\n\n",
                    flow_renew_task,
                    flow_lease,
                ),
                media_type="text/event-stream",
                headers=STREAM_RESPONSE_HEADERS,
            )
        # Non-streaming: ``complete`` already produced the whole answer.
        await DepartmentFlowService.stop_renewal(flow_renew_task, flow_lease)
        return completion.payload
    except Exception:
        logger.opt(exception=True).error("assistant completion failed")
        raise
    finally:
        if "operator" in locals() and "assistant_info" in locals():
            ended = time.time()
            await telemetry_service.log_event(
                user_id=operator.user_id,
                event_type=BaseTelemetryTypeEnum.APPLICATION_ALIVE,
                trace_id=trace_id_var.get(),
                event_data=ApplicationAliveEventData(
                    app_id=assistant_id,
                    app_name=assistant_info.name,
                    app_type=ApplicationTypeEnum.ASSISTANT,
                    chat_id="",
                    start_time=int(started),
                    end_time=int(ended),
                ),
            )
            await telemetry_service.log_event(
                user_id=operator.user_id,
                event_type=BaseTelemetryTypeEnum.APPLICATION_PROCESS,
                trace_id=trace_id_var.get(),
                event_data=ApplicationProcessEventData(
                    app_id=assistant_id,
                    app_name=assistant_info.name,
                    app_type=ApplicationTypeEnum.ASSISTANT,
                    chat_id="",
                    start_time=int(started),
                    end_time=int(ended),
                    process_time=int((ended - started) * 1000),
                ),
            )


@router.get("/info/{assistant_id}")
@open_api_scope("assistant:read")
async def get_assistant_info(request: Request, assistant_id: UUID):
    normalized_id = assistant_id.hex
    logger.info("act=get_open_api_operator assistant_id={} ip={}", normalized_id, get_request_ip(request))
    data = await PublishedAssistantService.get_info(normalized_id, get_open_api_operator())
    return resp_200(data=data)


@router.get("/list", status_code=200)
@open_api_scope("assistant:read")
async def get_assistant_list(
    request: Request,
    name: str | None = Query(default=None, description="assistant name, fuzzy matching"),
    tag_id: int | None = Query(default=None, description="label ID"),
    page: int = Query(default=1, gt=0, description="Page"),
    limit: int = Query(default=10, gt=0, description="Listings Per Page"),
    status: int | None = Query(default=None, description="Online status"),
):
    logger.info("open_api_get_list ip={}", request.client.host if request.client else "")
    data, total = await AssistantService.get_assistant(
        get_open_api_operator(),
        name,
        status,
        tag_id,
        page,
        limit,
    )
    return resp_200(PageData(data=data, total=total))


@router.websocket("/chat/{assistant_id}")
@open_api_scope("assistant:invoke", session=True)
async def chat(
    *,
    websocket: WebSocket,
    assistant_id: str,
    chat_id: str | None = None,
    flow_lease_id: str | None = None,
):
    logger.info("act=assistant_chat_ws assistant_id={} ip={}", assistant_id, get_request_ip(websocket))
    operator = get_open_api_operator()
    try:
        principal = get_current_open_api_principal()
        if principal is None:
            raise HTTPException(status_code=500, detail="Open API execution identity is missing")
        session_subject = session_subject_from_principal(principal)

        @asynccontextmanager
        async def message_admission():
            async with open_api_access_context(
                authorization=websocket.headers.get("Authorization"),
                headers=websocket.headers.items(),
                marker=OpenApiScopeMarker(scope="assistant:invoke", modes=frozenset({"S", "D"}), session=True),
                on_behalf_of=websocket.headers.get("X-On-Behalf-Of"),
                end_user=websocket.headers.get("X-End-User"),
                credential_validator=validate_bearer,
            ) as refreshed:
                refreshed_subject = session_subject_from_principal(refreshed)
                # Compatibility owner may change; the durable session partition may not.
                for field in ("tenant_id", "subject_type", "subject_id", "external_user_id", "resource_id"):
                    if getattr(refreshed_subject, field) != getattr(session_subject, field):
                        raise OpenApiCredentialInvalidError()
                yield ChatMessageExecution(
                    operator=get_open_api_operator(),
                    execution_snapshot=OpenApiExecutionSnapshot.from_principal(
                        refreshed, trace_id=str(trace_id_var.get() or "")
                    ).model_dump(),
                    session_subject=refreshed_subject,
                )

        await PublishedAssistantService.validate_websocket_session(
            assistant_id=assistant_id,
            chat_id=chat_id,
            session_subject=session_subject,
        )
        async with watch_websocket_credential(websocket):
            websocket.state.assistant_source_channel = "assistant_openapi_ws"
            await chat_manager.dispatch_client(
                websocket,
                assistant_id,
                chat_id,
                operator,
                WorkType.GPTS,
                websocket,
                session_subject=session_subject,
                flow_lease_id=flow_lease_id,
                message_admission=message_admission,
            )
    except WebSocketException as exc:
        logger.error("websocket exception: {}", exc)
        await websocket.close(code=http_status.WS_1011_INTERNAL_ERROR, reason=str(exc))
    except Exception as exc:
        logger.opt(exception=True).error("assistant websocket failed")
        message = exc.detail if isinstance(exc, HTTPException) else str(exc)
        code = (
            http_status.WS_1008_POLICY_VIOLATION
            if "Could not validate credentials" in str(exc)
            else http_status.WS_1011_INTERNAL_ERROR
        )
        await websocket.close(code=code, reason=message)
