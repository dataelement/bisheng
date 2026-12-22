import json
import os
import time
import zipfile
from io import BytesIO
from typing import Annotated, Literal, Union
from urllib import parse

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Query, Request, UploadFile
from loguru import logger
from sse_starlette import EventSourceResponse
from starlette.responses import StreamingResponse
from starlette.websockets import WebSocket

from bisheng.api.services.invite_code.invite_code import InviteCodeService
from bisheng.api.v1.schemas import UnifiedResponseModel, resp_200
from bisheng.citation.domain.services.citation_handle_service import strip_citation_handles
from bisheng.citation.domain.services.citation_prompt_helper import strip_citation_markers
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.http_error import NotFoundError, UnAuthorizedError
from bisheng.common.errcode.linsight import (
    FileUploadError,
    LinsightQuestionError,
    LinsightQueueStatusError,
    LinsightSessionVersionRunningError,
    LinsightStartTaskError,
    LinsightUseUpError,
)
from bisheng.common.errcode.server import InvalidOperationError, ResourceDownloadError
from bisheng.common.errcode.workstation import DepartmentDailyChatConcurrentLimitError
from bisheng.common.schemas.telemetry.event_data_schema import ApplicationAliveEventData, ApplicationProcessEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.config_service import settings
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.context.tenant import bypass_tenant_filter_if, get_current_tenant_id
from bisheng.core.logger import trace_id_var
from bisheng.core.session_activity import business_activity
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.database.models.session import MessageSessionDao, SensitiveStatus
from bisheng.department.domain.services.department_flow_service import (
    DepartmentFlowService,
    SlotOutcome,
    lease_id_from_headers,
)
from bisheng.linsight.domain import utils as linsight_execute_utils
from bisheng.linsight.domain.models.linsight_execute_task import ExecuteTaskStatusEnum
from bisheng.linsight.domain.models.linsight_session_version import (
    LinsightSessionVersionDao,
    SessionVersionStatusEnum,
    get_run_thread_id,
)
from bisheng.linsight.domain.models.linsight_sop import LinsightSOPDao
from bisheng.linsight.domain.schemas.linsight_schema import (
    DownloadFilesSchema,
    LinsightQuestionSubmitSchema,
    SubmitFileSchema,
)
from bisheng.linsight.domain.services.artifact_preview_service import LinsightArtifactPreviewService
from bisheng.linsight.domain.services.deliverable_download_service import (
    deliverable_workspace_path,
    find_deliverable,
    workspace_fetcher,
)
from bisheng.linsight.domain.services.md_image_refs import build_markdown_bundle, inline_local_images
from bisheng.linsight.domain.services.memory_turns import register_memory_session
from bisheng.linsight.domain.services.message_stream_handle import MessageStreamHandle
from bisheng.linsight.domain.services.state_message_manager import (
    LinsightStateMessageManager,
    MessageData,
    MessageEventType,
)
from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl
from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService
from bisheng.share_link.domain.models.share_link import ShareLink
from bisheng.share_link.domain.services.share_token_dependencies import header_share_token_parser
from bisheng.utils import util

router = APIRouter()


# Inspiration Upload File
@router.post("/workbench/upload-file", summary="Inspiration Upload File", response_model=UnifiedResponseModel)
async def upload_file(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    """
    Inspiration Upload File
    :param background_tasks:
    :param file: files uploaded
    :param login_user: Logged in user information
    :return: Upload results
    """

    try:
        # Call the implementation class to process file uploads
        upload_result = await LinsightWorkbenchImpl.upload_file(file)

        background_tasks.add_task(LinsightWorkbenchImpl.parse_file, upload_result, login_user.user_id)

        result = {
            "file_id": upload_result.get("file_id"),
            "file_name": upload_result.get("original_filename"),
            "parsing_status": upload_result.get("parsing_status"),
        }
    except BaseErrorCode as e:
        # Typed business errors (e.g. the per-file size ceiling) keep their own
        # code so the client can tell "too large" apart from a generic failure.
        return e.return_resp_instance()
    except Exception as e:
        logger.error(f"Upload Failed: {e!s}")
        return FileUploadError.return_resp()
    finally:
        await file.close()

    # Back to upload results
    return resp_200(
        data=result,
        message="Key file uploaded successfully! and start parsing. Please check the resolution status later.",
    )


# Get file resolution status
@router.post(
    "/workbench/file-parsing-status", summary="Get file resolution status", response_model=UnifiedResponseModel
)
async def get_file_parsing_status(
    file_ids: list[str] = Body(..., description="Doc.IDVertical", embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    """
    Get file resolution status
    :param file_ids:
    :param login_user:
    :return:
    """

    # Call the implementation class to get the file parsing state
    key_prefix = LinsightWorkbenchImpl.FILE_INFO_REDIS_KEY_PREFIX

    file_ids = [f"{key_prefix}{file_id}" for file_id in file_ids]

    redis_client = await get_redis_client()

    # Use Redis right of privacy amget Method Get file parsing status in batches
    parsing_status = await redis_client.amget(file_ids)

    return resp_200(data=parsing_status, message="File parsing status retrieved successfully")


@router.post("/workbench/file_download", summary="Inspiration File Download", response_model=UnifiedResponseModel)
async def linsight_file_download(
    file_url: str = Body(..., embed=True),
    session_version_id: str = Body(..., embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    share_link: Union["ShareLink", None] = Depends(header_share_token_parser),
) -> UnifiedResponseModel:
    version = await LinsightArtifactPreviewService.load_accessible_version(session_version_id, login_user, share_link)

    minio_client = await get_minio_storage()
    file_key = LinsightArtifactPreviewService.owned_file_key(version, file_url, minio_client.bucket)
    file_share_url = await minio_client.get_share_link(file_key)
    return resp_200(data={"file_path": file_share_url})


@router.post("/workbench/file_preview", summary="Task Result Slide Preview", response_model=UnifiedResponseModel)
async def linsight_file_preview(
    file_url: str = Body(..., embed=True),
    session_version_id: str = Body(..., embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    share_link: Union["ShareLink", None] = Depends(header_share_token_parser),
) -> UnifiedResponseModel:
    """PDF preview of a task-generated .ppt/.pptx: ready with a signed link, or still converting."""
    version = await LinsightArtifactPreviewService.load_accessible_version(session_version_id, login_user, share_link)
    result = await LinsightArtifactPreviewService.get_pptx_preview(version, file_url)
    return resp_200(data=result)


# Submit an Idea User Issue Request
@router.post("/workbench/submit", summary="Submit an Idea User Issue Request")
@business_activity()
async def submit_linsight_workbench(
    request: Request,
    submit_obj: LinsightQuestionSubmitSchema = Body(..., description="Idea User Issue Submitter"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> EventSourceResponse:
    """
    Submit an Idea User Issue Request
    :param submit_obj:
    :param login_user:
    :return:
    """

    logger.info(f"Users {login_user.user_id} Submit an Idea Question: {submit_obj.question}")

    tenant_id = get_current_tenant_id() or getattr(login_user, "tenant_id", None) or 0
    blocked = SensitiveWordPolicyService.evaluate_workbench_user_text(tenant_id, submit_obj.question or "")
    if blocked:
        logger.warning(
            "workbench content safety hit tenant_id={} mode=input chat_id={}",
            tenant_id,
            submit_obj.session_id or "",
        )

        session_id = submit_obj.session_id if isinstance(submit_obj.session_id, str) else ""
        if session_id:
            MessageSessionDao.update_sensitive_status(session_id, SensitiveStatus.VIOLATIONS)

        async def blocked_generator():
            auto_reply = blocked.auto_reply or ""
            yield {
                "event": "content_safety_blocked",
                "data": json.dumps({"auto_reply": auto_reply, "message": auto_reply}, ensure_ascii=False),
            }

        return EventSourceResponse(blocked_generator())

    async def event_generator():
        """
        Event generator for generatingSSE events
        """
        # A page lease sent by the session page's heartbeat already covers this
        # session, so only renew it here. Without one, hold an execution lease
        # for exactly this submit call.
        execution_lease = None
        execution_task = None
        page_lease_id = lease_id_from_headers(getattr(request, "headers", None))
        if page_lease_id is not None:
            outcome, _ = await DepartmentFlowService.ensure_lease(login_user, page_lease_id)
            if outcome is SlotOutcome.REJECTED:
                yield DepartmentDailyChatConcurrentLimitError().to_sse_event_instance()
                return
        else:
            outcome, execution_lease = await DepartmentFlowService.ensure_lease(login_user)
            if outcome is SlotOutcome.REJECTED:
                yield DepartmentDailyChatConcurrentLimitError().to_sse_event_instance()
                return
            if outcome is SlotOutcome.HELD and execution_lease is not None:
                execution_task = DepartmentFlowService.start_renewal(execution_lease)
        try:
            system_config = await settings.aget_all_config()

            # DapatkanLinsight_invitation_code
            linsight_invitation_code = system_config.get("linsight_invitation_code", False)

            if linsight_invitation_code:
                if await InviteCodeService.use_invite_code(user_id=login_user.user_id) is False:
                    yield LinsightUseUpError().to_sse_event_instance()
                    return

            message_session_model, linsight_session_version_model = await LinsightWorkbenchImpl.submit_user_question(
                submit_obj, login_user
            )
            # F132: login-state entry registers the conversation for long-term memory.
            await register_memory_session(message_session_model.chat_id, login_user)

            response_data = {
                "message_session": message_session_model.model_dump(),
                "linsight_session_version": linsight_session_version_model.public_dump(),
            }
        except BaseErrorCode as e:
            # Typed business errors (folder-upload limits, …) keep their own code so
            # the client can show the right copy instead of a generic submit failure.
            yield FailureContextAdapter.public_sse_event(e)
            return
        except Exception as e:
            yield FailureContextAdapter.public_sse_event(LinsightQuestionError(), cause=e)
            return
        finally:
            # The lease covers the submit only — title generation below runs after
            # the slot is handed back.
            if execution_task is not None or execution_lease is not None:
                await DepartmentFlowService.stop_renewal(execution_task, execution_lease)

        yield {"event": "linsight_workbench_submit", "data": json.dumps(response_data)}

        # Task Title Generation
        title_data = await LinsightWorkbenchImpl.task_title_generate(
            question=submit_obj.question, chat_id=message_session_model.chat_id, login_user=login_user
        )

        linsight_session_version_model.title = title_data.get("task_title")
        await LinsightSessionVersionDao.insert_one(linsight_session_version_model)

        yield {"event": "linsight_workbench_title_generate", "data": json.dumps(title_data)}

    return EventSourceResponse(event_generator())


# workbench to process
@router.post("/workbench/start-execute", summary="Start Executing Reims", response_model=UnifiedResponseModel)
@business_activity()
async def start_execute(
    linsight_session_version_id: str = Body(..., description="Inspiration Conversation VersionID", embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    """
    Start executing a task-mode session (enqueue it for the Linsight worker).
    :param linsight_session_version_id:
    :param login_user:
    :return:
    """

    session_version_model = await LinsightSessionVersionDao.get_by_id(
        linsight_session_version_id=linsight_session_version_id
    )
    if not session_version_model:
        return NotFoundError.return_resp()

    if login_user.user_id != session_version_model.user_id:
        return UnAuthorizedError.return_resp()

    if session_version_model.status in [
        SessionVersionStatusEnum.COMPLETED,
        SessionVersionStatusEnum.TERMINATED,
    ]:
        # A finished session must not be re-run.
        return LinsightSessionVersionRunningError.return_resp()

    if session_version_model.status == SessionVersionStatusEnum.IN_PROGRESS:
        # Already running — report success rather than an error. Submit now
        # enqueues server-side, so by the time the client's start-execute lands
        # the worker has often already picked the session up. Answering with an
        # error there made the frontend's `.catch` mark a perfectly healthy task
        # as failed (taskError + Stoped). "Is it running?" is what the caller
        # actually wants to know, and the answer is yes.
        logger.info(f"start-execute: session {linsight_session_version_id} already running; treating as no-op")
        return resp_200(data=True, message="Ideas execution task is already running")

    await MessageSessionDao.touch_session(session_version_model.session_id)

    # Persist the bot task turn BEFORE enqueueing so a refresh while the task is
    # still QUEUED (status stays NOT_STARTED until the worker dequeues it in
    # _execute_workflow) re-hydrates the task turn from the conversation and keeps
    # showing the 排队中 QueueCard. Without this the category="task" row is written
    # only at execution start, so a queued refresh finds just the user question and
    # the whole task panel (queue badge included) disappears.
    #
    # The order matters: the upsert is find-then-insert with no unique key, and
    # the worker's own start-time call runs the same upsert milliseconds after the
    # enqueue. Persisting AFTER the enqueue raced it — both found no row, both
    # inserted, and the conversation showed the task panel twice. Writing the row
    # first turns the worker's call into a plain in-place update.
    try:
        await linsight_execute_utils.persist_task_turn_message(session_version_model)
    except Exception:
        # Best-effort: the task still runs; only the reload-while-queued view is
        # affected if this fails (the worker writes the row at execution start
        # regardless).
        logger.exception("Failed to persist queued task turn message")

    try:
        await linsight_execute_utils.enqueue_session_for_execution(session_version_model)

    except Exception as e:
        logger.error(f"Failed to start the Ideas task: {e!s}")
        await InviteCodeService.revoke_invite_code(user_id=login_user.user_id)
        return LinsightStartTaskError.return_resp(data=str(e))

    return resp_200(
        data=True, message="Ideas execution task has started, execution results will be returned via message flow"
    )


@router.post("/workbench/continue", summary="Continue a task-mode conversation with a new turn")
@business_activity()
async def continue_conversation(
    session_version_id: str = Body(..., description="Existing session version id to continue", embed=True),
    question: str = Body(..., description="Follow-up user message", embed=True),
    model: Annotated[str | None, Body(min_length=1, description="Current model selection for a retry")] = None,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    """Continue an already-finished task-mode conversation (F035 multi-turn).

    A follow-up turn does NOT create a new session version: it re-enters the same
    session_version + same LangGraph thread so the agent keeps prior context. We
    flip the (terminal) session back to IN_PROGRESS — otherwise the worker's
    non-terminal guard would discard the queue item — then enqueue a
    continue-typed item. Answering a parked ask_user interrupt is a different
    flow (/workbench/user-input, resume); this endpoint is for new turns after a
    round has fully completed.
    """
    session_version_model = await LinsightSessionVersionDao.get_by_id(linsight_session_version_id=session_version_id)
    if not session_version_model:
        return NotFoundError.return_resp()

    if login_user.user_id != session_version_model.user_id:
        return UnAuthorizedError.return_resp()

    if session_version_model.status not in [
        SessionVersionStatusEnum.COMPLETED,
        SessionVersionStatusEnum.FAILED,
    ]:
        # A running / parked session cannot take a new top-level turn; parked
        # tasks are continued via /workbench/user-input instead.
        return LinsightSessionVersionRunningError.return_resp()

    await MessageSessionDao.touch_session(session_version_model.session_id)
    # F132: login-state entry registers the conversation for long-term memory.
    await register_memory_session(session_version_model.session_id, login_user)

    previous_status, previous_model = session_version_model.status, session_version_model.model
    # Persist a retry's model together with the status before the worker can pick it up.
    model_update = {"model": model} if model is not None else {}
    await LinsightSessionVersionDao.batch_update_session_versions_status(
        [session_version_id], SessionVersionStatusEnum.IN_PROGRESS, **model_update
    )

    try:
        from bisheng.linsight.worker import LinsightQueue, encode_queue_item

        redis_client = await get_redis_client()
        queue = LinsightQueue("queue", namespace="linsight", redis=redis_client)
        await queue.put(
            data=encode_queue_item(
                session_version_id,
                continue_question=question,
                tenant_id=session_version_model.tenant_id,
            )
        )
    except Exception as e:
        logger.error(f"Failed to continue the Ideas conversation: {e!s}")
        # Restore the original terminal state and model if dispatch was not accepted.
        await LinsightSessionVersionDao.batch_update_session_versions_status(
            [session_version_id], previous_status, **({"model": previous_model} if model is not None else {})
        )
        return LinsightStartTaskError.return_resp(data=str(e))

    return resp_200(data=True, message="Follow-up turn accepted; results stream via the message flow")


# workbench User input
@router.post("/workbench/user-input", summary="User input Ideas", response_model=UnifiedResponseModel)
@business_activity()
async def user_input(
    session_version_id: str = Body(..., description="Inspiration Conversation VersionID"),
    linsight_execute_task_id: str = Body(..., description="Inspiration Task ExecutionID"),
    input_content: str = Body(..., description="User input"),
    files: list[SubmitFileSchema] | None = Body(None, description="User-uploaded files"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    """
    User input
    :param files:
    :param session_version_id:
    :param input_content:
    :param linsight_execute_task_id:
    :param login_user:
    :return:
    """

    session_version_model = await LinsightSessionVersionDao.get_by_id(linsight_session_version_id=session_version_id)
    if not session_version_model:
        return NotFoundError.return_resp()

    if login_user.user_id != session_version_model.user_id:
        return UnAuthorizedError.return_resp()

    await MessageSessionDao.touch_session(session_version_model.session_id)
    # F132: login-state entry registers the conversation for long-term memory.
    await register_memory_session(session_version_model.session_id, login_user)

    state_message_manager = LinsightStateMessageManager(session_version_id=session_version_id)

    # If there are documents Process files first
    processed_files = await LinsightWorkbenchImpl.human_participate_add_file(session_version_model, files=files)

    # The session pseudo task row (id == session_version_id) now exists (F035
    # problem 2), so set_user_input works for BOTH task-level and session-level
    # clarifies — no special-casing. Persisting the answer marks the
    # call_user_input step is_completed so a refresh after answering shows the
    # answered state (not a re-prompt) and flips status to USER_INPUT_COMPLETED.
    existing_task = await state_message_manager.get_execution_task(linsight_execute_task_id)

    # Idempotency guard: if the task is already USER_INPUT_COMPLETED, a resume
    # payload was already enqueued by the first submit; skip so a double-submit
    # cannot spawn two resume pick-ups for the same thread.
    already_completed = existing_task is not None and existing_task.status == ExecuteTaskStatusEnum.USER_INPUT_COMPLETED

    if not already_completed:
        # Legacy parked sessions created before the pseudo-task row existed have
        # no row for a session-level clarify; the resume reads the answer from the
        # queue item, so persistence is best-effort there (skip when no row).
        if existing_task is not None:
            await state_message_manager.set_user_input(
                task_id=linsight_execute_task_id, user_input=input_content, files=processed_files
            )
            # Push user_input_completed so the live UI collapses the ClarifyCard
            # into an answered intent row and refreshes status (design §3.3 row 5
            # / §4.5). Without this the frontend only stamped completion
            # optimistically — lost on refresh, and the status never refreshed.
            updated_task = await state_message_manager.get_execution_task(linsight_execute_task_id)
            if updated_task is not None:
                await state_message_manager.push_message(
                    MessageData(event_type=MessageEventType.USER_INPUT_COMPLETED, data=updated_task.model_dump())
                )

        # park-and-release (design §4.6): re-enqueue the parked task at the HEAD
        # of the queue so it resumes ahead of newly-queued tasks (PRD §4.4.4). A
        # parked task holds no worker slot; this lpush is what wakes it up.
        from bisheng.linsight.worker import LinsightQueue, encode_queue_item

        redis_client = await get_redis_client()
        queue = LinsightQueue("queue", namespace="linsight", redis=redis_client)
        await queue.put_head(
            encode_queue_item(
                session_version_id,
                resume=True,
                user_input=input_content,
                tenant_id=session_version_model.tenant_id,
            )
        )

    return resp_200(data=True, message="User input submitted")


async def _request_unified_stop(session_version_model) -> None:
    """Ask the unified runtime to stop this run."""
    from bisheng.workstation.domain.services import run_send

    try:
        outcome = await run_send.stop_conversation_run(
            session_version_model.session_id,
            session_version_id=session_version_model.id,
            # The record is terminated by the caller, as before.
            terminate_record=False,
        )
    except Exception:
        # The termination below still stops the run through its record; only the
        # conversation lease may stay held until it lapses or the run ends.
        logger.exception(
            "unified stop failed for session version {} conversation {}",
            session_version_model.id,
            session_version_model.session_id,
        )
        return
    logger.info(
        "terminate-execute: unified stop of session version {} -> {}", session_version_model.id, outcome["status"]
    )


# workbench Termination
@router.post(
    "/workbench/terminate-execute", summary="Termination of execution of Ideas", response_model=UnifiedResponseModel
)
async def terminate_execute(
    linsight_session_version_id: str = Body(..., description="Inspiration Conversation VersionID", embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    """
    Termination of execution of Ideas
    :param linsight_session_version_id:
    :param login_user:
    :return:
    """
    # The logic of executing Spirituality is now terminated
    session_version_model = await LinsightSessionVersionDao.get_by_id(
        linsight_session_version_id=linsight_session_version_id
    )

    if not session_version_model:
        return NotFoundError.return_resp()
    if login_user.user_id != session_version_model.user_id:
        return UnAuthorizedError.return_resp()

    if session_version_model.status == SessionVersionStatusEnum.COMPLETED:
        # return resp_500(code=400, message="Execution cannot be terminated because the Inspiration session version has been completed")
        return InvalidOperationError.return_resp()

    if session_version_model.status == SessionVersionStatusEnum.TERMINATED:
        # return resp_500(code=400, message="Execution terminated for Inspiration session version")
        return InvalidOperationError.return_resp()

    # F004: on the unified runtime the conversation is held through the run
    # lease. Without this a run parked on a question would keep the conversation
    # "waiting" and the next message would be taken as its answer.
    await _request_unified_stop(session_version_model)

    # F073: the termination itself is shared with the Open API; the ownership
    # and state checks above stay here (v1 behaviour unchanged).
    await LinsightWorkbenchImpl.terminate(session_version_model)

    return resp_200(data=True, message="Idea Execution Terminated")


# Get all the Inspiration information for the current session
@router.get(
    "/workbench/session-version-list",
    summary="Get all the Inspiration information for the current session",
    response_model=UnifiedResponseModel,
)
async def get_linsight_session_version_list(
    session_id: str = Query(..., description="SessionsID"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    share_link: Union["ShareLink", None] = Depends(header_share_token_parser),
) -> UnifiedResponseModel:
    """
    Get all the Inspiration information for the current session
    :param share_link:
    :param session_id:
    :param login_user:
    :return:
    """

    with bypass_tenant_filter_if(share_link is not None):
        linsight_session_version_models = await LinsightWorkbenchImpl.get_linsight_session_version_list(session_id)

    if linsight_session_version_models and login_user.user_id != linsight_session_version_models[0].user_id:
        # Access by sharing a link. Two share shapes are valid:
        #  - workbench_chat share: resource_id IS this session id (whole-conversation
        #    share, like the daily /chat/history endpoint) — meta_data carries no
        #    versionId.
        #  - linsight_session share: meta_data.versionId points at one of this
        #    session's versions.
        session_version_ids = [model.id for model in linsight_session_version_models]
        shared_to_session = share_link is not None and share_link.resource_id == session_id
        shared_to_version = (
            share_link is not None
            and share_link.meta_data is not None
            and share_link.meta_data.get("versionId") in session_version_ids
        )
        if not (shared_to_session or shared_to_version):
            return UnAuthorizedError.return_resp()

        # Narrow to a single version ONLY for a single-version (linsight_session)
        # share, whose meta_data explicitly pins a versionId. A whole-conversation
        # (workbench_chat) share carries no versionId — in 2.6 task mode a session
        # holds one session_version per turn, so it must return EVERY turn's version.
        # Filtering it by a missing versionId would collapse the list to empty and
        # break the recipient's task-detail hydration ("任务详情加载失败").
        shared_version_id = share_link.meta_data.get("versionId") if share_link.meta_data else None
        if shared_version_id:
            linsight_session_version_models = [
                model for model in linsight_session_version_models if model.id == shared_version_id
            ]

    # Unified like/dislike via ChatMessage: the task result is itself a
    # category="task" ChatMessage and the verdict lives on that row. Attach each
    # version's linked task message_id + liked so the standalone linsight page can
    # rate through the shared /liked endpoint and re-highlight on reload (same as
    # the in-conversation task turn).
    version_dumps = [model.public_dump() for model in linsight_session_version_models]
    # ChatMessage is tenant-aware too — without the same widening, a cross-tenant
    # share recipient silently loses the like/dislike state.
    with bypass_tenant_filter_if(share_link is not None):
        feedback_map = await linsight_execute_utils.get_task_feedback_by_version(session_id)
    for dump in version_dumps:
        info = feedback_map.get(dump.get("id"))
        dump["message_id"] = info["message_id"] if info else None
        dump["liked"] = info["liked"] if info else 0
    return resp_200(version_dumps)


# Get task execution details
@router.get("/workbench/execute-task-detail", summary="Get task execution details", response_model=UnifiedResponseModel)
async def get_execute_task_detail(
    session_version_id: str = Query(..., description="Inspiration Conversation VersionID"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    share_link: Union["ShareLink", None] = Depends(header_share_token_parser),
) -> UnifiedResponseModel:
    """
    Get task execution details
    :param share_link:
    :param session_version_id:
    :param login_user:
    :return:
    """

    with bypass_tenant_filter_if(share_link is not None):
        execute_task_models = await LinsightWorkbenchImpl.get_execute_task_detail(
            session_version_id, login_user=login_user
        )

        if not execute_task_models:
            return resp_200([])

        linsight_session_version_model = await LinsightSessionVersionDao.get_by_id(session_version_id)

    if login_user.user_id != linsight_session_version_model.user_id:
        # Access by sharing a link. workbench_chat share: resource_id is this
        # version's session (whole-conversation share, no versionId in meta_data);
        # linsight_session share: meta_data.versionId is this version. Either grants.
        shared_to_session = (
            share_link is not None and share_link.resource_id == linsight_session_version_model.session_id
        )
        shared_to_version = (
            share_link is not None
            and share_link.meta_data is not None
            and share_link.meta_data.get("versionId") == session_version_id
        )
        if not (shared_to_session or shared_to_version):
            return UnAuthorizedError.return_resp()

    return resp_200(execute_task_models)


# Creating an Idea Task Message Flow websocket
@router.websocket("/workbench/task-message-stream", name="task_message_stream")
async def task_message_stream(
    websocket: WebSocket,
    session_version_id: str = Query(..., description="Inspiration Conversation VersionID"),
    login_user: UserPayload = Depends(UserPayload.get_login_user_from_ws),
):
    """
    Creating an Idea Task Message Flow websocket
    :param Authorize:
    :param websocket:
    :param session_version_id:
    :return:
    """
    start_time = time.time()
    try:
        message_handler = MessageStreamHandle(websocket=websocket, session_version_id=session_version_id)

        await message_handler.connect()

    except Exception as e:
        await websocket.close(code=1000, reason=str(e))
        return
    finally:
        end_time = time.time()
        session_version_info = await LinsightSessionVersionDao.get_by_id(session_version_id)

        await telemetry_service.log_event(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.APPLICATION_ALIVE,
            trace_id=trace_id_var.get(),
            event_data=ApplicationAliveEventData(
                app_id=ApplicationTypeEnum.LINSIGHT.value,
                app_name=ApplicationTypeEnum.LINSIGHT.value,
                app_type=ApplicationTypeEnum.LINSIGHT,
                chat_id=session_version_info.session_id if session_version_info else "",
                start_time=int(start_time),
                end_time=int(end_time),
            ),
        )
        await telemetry_service.log_event(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.APPLICATION_PROCESS,
            trace_id=trace_id_var.get(),
            event_data=ApplicationProcessEventData(
                app_id=ApplicationTypeEnum.LINSIGHT.value,
                app_name=ApplicationTypeEnum.LINSIGHT.value,
                app_type=ApplicationTypeEnum.LINSIGHT,
                chat_id=session_version_info.session_id if session_version_info else "",
                start_time=int(start_time),
                end_time=int(end_time),
                process_time=int((end_time - start_time) * 1000),
            ),
        )


def _strip_citation_markers_in_zip(zip_bytes: bytes) -> bytes:
    """Rewrite the ``.md`` entries of a download bundle without citation spans.

    The stored report keeps its markers (the preview renders them as badges);
    only the bytes handed to the user lose them, same as the docx / pdf
    conversions. Every other entry is copied through untouched, and a bundle
    with no markdown in it is returned as-is.
    """
    with zipfile.ZipFile(BytesIO(zip_bytes)) as src:
        entries = src.infolist()
        if not any(info.filename.lower().endswith(".md") for info in entries):
            return zip_bytes
        out = BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
            for info in entries:
                data = src.read(info)
                if info.filename.lower().endswith(".md"):
                    try:
                        # F069: unregistered short handles ([S99]) go too.
                        data = strip_citation_handles(strip_citation_markers(data.decode("utf-8"))).encode("utf-8")
                    except UnicodeDecodeError:
                        # Not UTF-8 text, so it cannot carry the PUA markers; ship the bytes as-is.
                        logger.warning(
                            "batch download: {} is not utf-8, citation markers left untouched", info.filename
                        )
                dst.writestr(info, data)
    return out.getvalue()


async def _bake_citations_in_zip(zip_bytes: bytes, login_user) -> bytes:
    """F069 P2: bake the ``.md`` entries of a download bundle for this exporter.

    Markers become visible ``[n]`` with a references section, filtered by the
    exporter's permissions; unresolvable ones are stripped. Every other entry
    is copied through untouched, and a bundle with no markdown is returned as-is.
    """
    from bisheng.citation.domain.services.citation_export_service import bake_citations_for_export

    with zipfile.ZipFile(BytesIO(zip_bytes)) as src:
        entries = src.infolist()
        if not any(info.filename.lower().endswith(".md") for info in entries):
            return zip_bytes
        payloads: list[tuple[zipfile.ZipInfo, bytes]] = []
        for info in entries:
            data = src.read(info)
            if info.filename.lower().endswith(".md"):
                try:
                    data = (await bake_citations_for_export(data.decode("utf-8"), login_user)).encode("utf-8")
                except UnicodeDecodeError:
                    logger.warning("batch download: {} is not utf-8, citation markers left untouched", info.filename)
            payloads.append((info, data))
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info, data in payloads:
            dst.writestr(info, data)
    return out.getvalue()


# Batch Download Task Files
@router.post("/workbench/batch-download-files", summary="Batch Download Task Files")
async def batch_download_files(
    zip_name: str = Body(..., description="Package name"),
    file_info_list: list[DownloadFilesSchema] = Body(..., description="File Information List"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    share_link: Union["ShareLink", None] = Depends(header_share_token_parser),
):
    """
    Batch Download Task Files
    :param zip_name:
    :param file_info_list:
    :param login_user:
    :return:
    """

    # Validate the entire batch before starting concurrent object reads.
    bucket = (await get_minio_storage()).bucket
    versions = {}
    authorized = []
    for item in file_info_list:
        _, key = await LinsightArtifactPreviewService.authorize_export(
            item.file_url, bucket, login_user, share_link, versions=versions
        )
        authorized.append(item.model_copy(update={"file_url": key}))
    try:
        zip_bytes = await LinsightWorkbenchImpl.batch_download_files(authorized)
        zip_bytes = await _bake_citations_in_zip(zip_bytes, login_user)

        zip_name = zip_name if os.path.splitext(zip_name)[-1] == ".zip" else f"{zip_name}.zip"
        # Convert to unicode String
        zip_name = parse.quote(zip_name)
        return StreamingResponse(
            iter([zip_bytes]),
            media_type="application/zip",
            headers={"Content-Disposition": f"attachment; filename={zip_name}"},
        )
    except Exception as e:
        logger.error(f"Failed to download file in bulk: {e!s}")
        return ResourceDownloadError.return_resp(data=str(e))


# Get Queue Queue Status
@router.get("/workbench/queue-status", summary="Get Ideas Queue Queue Status", response_model=UnifiedResponseModel)
async def get_queue_status(
    session_version_id: str = Query(..., description="Inspiration Conversation VersionID"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    """
    Get Ideas Queue Queue Status
    :param session_version_id:
    :param login_user:
    :return:
    """
    from bisheng.linsight.worker import LinsightQueue

    redis_client = await get_redis_client()
    queue = LinsightQueue("queue", namespace="linsight", redis=redis_client)
    try:
        index = await queue.index(session_version_id)
        return resp_200(data={"index": index}, message="Get Ideas queue queue status successfully")
    except Exception as e:
        logger.error(f"Failed to get Ideas queue queue status: {e!s}")
        return LinsightQueueStatusError.return_resp(data=str(e))


# InspirationmdTransferpdf or docx Mengunduh
@router.post("/workbench/download-md-to-pdf-or-docx", summary="InspirationmdTransferpdf or docx Mengunduh")
async def download_md_to_pdf_or_docx(
    file_info: DownloadFilesSchema = Body(..., description="File information"),
    to_type: Literal["pdf", "docx"] = Body(..., description="the target file type of the conversion,pdfORdocx"),
    session_version_id: str | None = Body(
        None, description="Task version owning the md; when given, its workspace images are embedded"
    ),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    share_link: Union["ShareLink", None] = Depends(header_share_token_parser),
):
    """
    InspirationmdTransferpdf or docx Mengunduh
    :param file_info:
    :param to_type:
    :param login_user:
    :return:
    """
    bucket = (await get_minio_storage()).bucket
    version, file_key = await LinsightArtifactPreviewService.authorize_export(
        file_info.file_url, bucket, login_user, share_link, version_id=session_version_id
    )
    try:
        file_name, file_bytes = await LinsightWorkbenchImpl.download_file(
            file_info.model_copy(update={"file_url": file_key})
        )

        # F069 P2: hidden citation spans become visible [n] plus a references
        # section filtered by this user's permissions; unresolvable spans and
        # unregistered short handles ([S99]) are stripped as before.
        from bisheng.citation.domain.services.citation_export_service import bake_citations_for_export

        md_str = await bake_citations_for_export(file_bytes.decode("utf-8"), login_user)

        # Workspace images are inlined as data URIs: the converter's sanitizer
        # drops scheme-less src values, so a plain path would lose the image.
        if session_version_id:
            deliverable = find_deliverable(version, file_key, bucket)
            source_path = deliverable_workspace_path(version, deliverable) if deliverable else None
            if source_path:
                md_str, _ = await inline_local_images(
                    md_str, source_path, workspace_fetcher(get_run_thread_id(version))
                )

        # Filename Removal Extension
        file_name = os.path.splitext(file_name)[0]

        if to_type == "pdf":
            from bisheng.common.utils.markdown_cmpnt.md_to_pdf import md_to_pdf_bytes

            converted_bytes = await util.sync_func_to_async(md_to_pdf_bytes)(md_str)
            file_name = f"{file_name}.pdf"
            content_type = "application/pdf"
        else:
            from bisheng.common.utils.markdown_cmpnt.md_to_docx.markdocx import MarkDocx

            mark_docx = MarkDocx()
            converted_bytes, _ = await util.sync_func_to_async(mark_docx)(md_str)
            file_name = f"{file_name}.docx"
            content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        # Convert to unicode String
        file_name = parse.quote(file_name)
        return StreamingResponse(
            iter([converted_bytes]),
            media_type=content_type,
            headers={"Content-Disposition": f"attachment; filename={file_name}"},
        )
    except Exception as e:
        logger.error(f"This content failed to load: {e!s}")
        return ResourceDownloadError.return_resp(data=str(e))


@router.post("/workbench/download-md-bundle", summary="Download a markdown deliverable with its images")
async def download_md_bundle(
    session_version_id: str = Body(..., embed=True),
    file_url: str = Body(..., embed=True),
    file_name: str = Body(..., embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    share_link: Union["ShareLink", None] = Depends(header_share_token_parser),
):
    """Zip a markdown deliverable with the workspace images it references.

    The md is rewritten to point at ``images/<name>`` inside the zip, so it
    renders when opened locally. When none of its images can be found, the md
    alone is returned (``text/markdown``); the caller tells the two apart by
    the Content-Type.
    """
    version = await LinsightArtifactPreviewService.load_accessible_version(session_version_id, login_user, share_link)
    minio_client = await get_minio_storage()
    file_key = LinsightArtifactPreviewService.owned_file_key(version, file_url, minio_client.bucket)
    deliverable = find_deliverable(version, file_key, minio_client.bucket)
    if deliverable is None:
        raise NotFoundError()
    try:
        _, file_bytes = await LinsightWorkbenchImpl.download_file(
            DownloadFilesSchema(file_name=file_name, file_url=file_key)
        )
        from bisheng.citation.domain.services.citation_export_service import bake_citations_for_export

        md_str = await bake_citations_for_export(file_bytes.decode("utf-8"), login_user)
        source_path = deliverable_workspace_path(version, deliverable)
        bundle = (
            await build_markdown_bundle(md_str, file_name, source_path, workspace_fetcher(get_run_thread_id(version)))
            if source_path
            else None
        )
        if bundle is None:
            content, media_type, out_name = md_str.encode("utf-8"), "text/markdown; charset=utf-8", file_name
        else:
            content, media_type, out_name = bundle, "application/zip", f"{os.path.splitext(file_name)[0]}.zip"
        return StreamingResponse(
            iter([content]),
            media_type=media_type,
            headers={"Content-Disposition": f"attachment; filename={parse.quote(out_name)}"},
        )
    except Exception as e:
        logger.error(f"markdown bundle download failed: {e!s}")
        return ResourceDownloadError.return_resp(data=str(e))


@router.get(
    "/sop/showcase/result",
    summary="Obtain the results of the execution of the selected cases of Lingsi",
    response_model=UnifiedResponseModel,
)
async def get_sop_showcase_result(
    sop_id: int = Query(None, description="SOPUniqueness quantificationID"),
    linsight_version_id: str = Query(None, description="Inspiration Conversation VersionID, use this parameter first"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> UnifiedResponseModel:
    if not linsight_version_id:
        # CorrectionSOPpresence or does it
        existing_sop = await LinsightSOPDao.get_sops_by_ids([sop_id])
        if not existing_sop:
            raise NotFoundError.http_exception(msg="sop not found")
        linsight_version_id = existing_sop[0].linsight_version_id
    if not linsight_version_id:
        return resp_200(data={"version_info": None, "execute_tasks": []})
    version_info = await LinsightSessionVersionDao.get_by_id(linsight_version_id)
    # Outstanding sessions do not return execution results
    if not version_info or version_info.status != SessionVersionStatusEnum.COMPLETED:
        return resp_200(data={"version_info": None, "execute_tasks": []})
    execute_task_models = await LinsightWorkbenchImpl.get_execute_task_detail(linsight_version_id)
    # F073: never echo the Open API submission metadata (caller instructions,
    # credential id). This endpoint does no ownership check; that gap is
    # pre-existing and tracked separately.
    return resp_200(
        data={"version_info": version_info.model_dump(exclude={"api_meta"}), "execute_tasks": execute_task_models}
    )
