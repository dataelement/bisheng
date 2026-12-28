import time
import uuid
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse
from loguru import logger
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from bisheng.api.services.workflow import WorkFlowService
from bisheng.api.v1.schema.workflow import WorkflowEvent, WorkflowEventType, WorkflowStream
from bisheng.api.v1.schemas import resp_200
from bisheng.assistant.application.runtime import AssistantRuntimeApplication, InvalidFileRange
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.errcode.http_error import ServerError
from bisheng.common.errcode.workstation import DepartmentDailyChatConcurrentLimitError
from bisheng.common.schemas.telemetry.event_data_schema import ApplicationAliveEventData
from bisheng.common.services import telemetry_service
from bisheng.core.logger import trace_id_var
from bisheng.department.domain.services.department_flow_service import DepartmentFlowService, SlotOutcome
from bisheng.memory.domain.services.gate import MemoryGate
from bisheng.open_api.domain.context import OpenApiExecutionSnapshot, get_current_open_api_principal
from bisheng.open_api.domain.scopes import open_api_scope
from bisheng.open_api.domain.services.session_subject_service import session_subject_from_principal
from bisheng.open_endpoints.domain.schemas.workflow import OpenWorkflowInvokeRequest
from bisheng.open_endpoints.domain.utils import get_open_api_operator, get_open_api_operator_async
from bisheng.permission.application.business_authorization import require_business_action
from bisheng.workflow.domain.services.published_workflow_service import PublishedWorkflowService

router = APIRouter(prefix="/workflow", tags=["OpenAPI", "Workflow"])


@router.get("/{workflow_id}/files/{file_id}")
@open_api_scope("workflow:invoke", session=True)
async def download_assistant_node_file(workflow_id: UUID, file_id: str, request: Request):
    operator = await get_open_api_operator_async()
    identifier = workflow_id.hex
    await PublishedWorkflowService.get_workflow(identifier)
    await require_business_action(operator, resource_type="workflow", resource_id=identifier, action="visible")
    principal = get_current_open_api_principal()
    if principal is None:
        raise ServerError(msg="Open API execution identity is missing")
    try:
        opened = await AssistantRuntimeApplication().open_file(
            file_id,
            operator,
            range_header=request.headers.get("range"),
            open_subject=session_subject_from_principal(principal),
            workflow_id=identifier,
        )
    except InvalidFileRange as exc:
        raise HTTPException(
            status_code=416, detail="Invalid byte range", headers={"Content-Range": f"bytes */{exc.size}"}
        ) from exc
    return StreamingResponse(
        opened["iterator"],
        status_code=opened["status_code"],
        headers=opened["headers"],
        media_type=opened["media_type"],
        background=BackgroundTask(opened["close"]),
    )


@router.post("/invoke")
@open_api_scope("workflow:invoke", session=True)
async def invoke_workflow(body: OpenWorkflowInvokeRequest):
    login_user = get_open_api_operator()
    workflow_id = body.workflow_id.hex
    workflow_info = await PublishedWorkflowService.get_workflow(workflow_id)
    await require_business_action(
        login_user,
        resource_type="workflow",
        resource_id=workflow_id,
        action="visible",
    )

    principal = get_current_open_api_principal()
    if principal is None:
        raise ServerError(msg="Open API execution identity is missing")
    session_subject = session_subject_from_principal(principal)

    execution_snapshot = OpenApiExecutionSnapshot.from_principal(
        principal,
        trace_id=str(trace_id_var.get() or uuid.uuid4().hex),
    )

    async def register_memory_session(chat_id: str) -> None:
        await MemoryGate.open(chat_id, login_user)

    # Department concurrency: the open API has no page lease, so this call holds
    # one execution lease from enqueue until the last event has been delivered.
    flow_outcome, flow_lease = await DepartmentFlowService.ensure_lease(login_user)
    if flow_outcome is SlotOutcome.REJECTED:
        # Must run before ``prepare_invocation``, otherwise the workflow is
        # already queued while the caller is told it was refused.
        raise DepartmentDailyChatConcurrentLimitError()
    flow_renew_task = DepartmentFlowService.start_renewal(flow_lease) if flow_lease else None
    try:
        invocation = await PublishedWorkflowService.prepare_invocation(
            workflow_id=workflow_id,
            operator=login_user,
            session_subject=session_subject,
            execution_snapshot=execution_snapshot,
            session_id=body.session_id,
            override=body.override,
            user_input=body.input,
            message_id=body.message_id,
            memory_register=register_memory_session,
        )
    except BaseException:
        # The event generator below never runs when preparation fails; releasing
        # here keeps the slot from lingering for the full lease TTL.
        await DepartmentFlowService.stop_renewal(flow_renew_task, flow_lease)
        raise
    session_id = invocation.session_id
    logger.debug(f"waiting workflow over or input: {workflow_id}, {session_id}")

    async def handle_workflow_event(event_list: list):
        try:
            async for output in PublishedWorkflowService.iter_events(invocation, stream=bool(body.stream)):
                event = (
                    WorkflowEvent(event=WorkflowEventType.Close.value)
                    if output.close
                    else WorkFlowService.convert_chat_response_to_workflow_event(output.data)
                )
                workflow_stream = WorkflowStream(session_id=session_id, data=event)
                event_list.append(workflow_stream.data)
                yield f"data: {workflow_stream.model_dump_json()}\n\n"
        finally:
            # Release at the real end of the stream, not when the endpoint
            # returns: a streaming response starts after this function returns.
            # The non-streaming path drains this generator too, so the release
            # happens exactly once.
            await DepartmentFlowService.stop_renewal(flow_renew_task, flow_lease)

    res = []
    # Non-streaming returns a cumulative list of events
    if not body.stream:
        async for _ in handle_workflow_event(res):
            pass
        end_time = time.time()
        await telemetry_service.log_event(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.APPLICATION_ALIVE,
            trace_id=trace_id_var.get(),
            event_data=ApplicationAliveEventData(
                app_id=workflow_id,
                app_name=workflow_info.name,
                app_type=ApplicationTypeEnum.WORKFLOW,
                chat_id=session_id,
                start_time=int(invocation.start_time),
                end_time=int(end_time),
            ),
        )
        return resp_200(data={"session_id": session_id, "events": res})
    try:
        return StreamingResponse(handle_workflow_event(res), media_type="text/event-stream")
    except Exception as exc:
        logger.exception(f"invoke_workflow error: {exc!s}")
        return JSONResponse(status_code=500, content=str(exc))
    finally:
        end_time = time.time()
        await telemetry_service.log_event(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.APPLICATION_ALIVE,
            trace_id=trace_id_var.get(),
            event_data=ApplicationAliveEventData(
                app_id=workflow_id,
                app_name=workflow_info.name,
                app_type=ApplicationTypeEnum.WORKFLOW,
                chat_id=session_id,
                start_time=int(invocation.start_time),
                end_time=int(end_time),
            ),
        )


@router.post("/stop")
@open_api_scope("workflow:invoke", session=True)
async def stop_workflow(
    workflow_id: UUID = Body(..., description="Workflow UniqueID"),
    session_id: str = Body(description="SessionsID,Once,workflowUnique identifier of the call"),
):
    workflow_id = workflow_id.hex
    login_user = await get_open_api_operator_async()
    principal = get_current_open_api_principal()
    if principal is None:
        raise ServerError(msg="Open API execution identity is missing")
    await PublishedWorkflowService.stop(
        workflow_id=workflow_id,
        session_id=session_id,
        operator_user_id=login_user.user_id,
        session_subject=session_subject_from_principal(principal),
    )
    return resp_200()
