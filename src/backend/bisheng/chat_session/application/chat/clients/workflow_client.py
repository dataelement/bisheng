import asyncio
import inspect
import json
from contextlib import nullcontext

from fastapi import HTTPException, Request, WebSocket
from loguru import logger

from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.v1.schema.workflow import WorkflowEventType
from bisheng.chat_session.application.chat.clients.base import BaseClient, ensure_client_execution_lease
from bisheng.chat_session.domain.chat import ChatSessionService
from bisheng.common.chat.types import WorkType
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.chat import WorkflowOfflineError
from bisheng.common.errcode.flow import WorkFlowInvalidUserInputError, WorkFlowTaskOtherError
from bisheng.common.errcode.http_error import NotFoundError, UnAuthorizedError
from bisheng.common.errcode.knowledge import ReferenceCoverageNotReadyError, ResourceReferenceInvalidError
from bisheng.common.errcode.workstation import DepartmentDailyChatConcurrentLimitError
from bisheng.common.interfaces.resource_execution import WorkflowExecutionPort
from bisheng.database.models.flow import FlowDao, FlowStatus
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.database.models.session import MessageSession
from bisheng.permission.application.business_authorization import require_business_action
from bisheng.utils import generate_uuid, get_request_ip
from bisheng.worker.workflow.redis_callback import RedisCallback
from bisheng.worker.workflow.tasks import continue_workflow, execute_workflow, workflow_stateful_worker
from bisheng.workflow.common.workflow import WorkflowStatus

WORKFLOW_STATUS_CHECK_FINISHED = {
    "event": "workflow_status_checked",
    "status": "finished",
}


class WorkflowClient(BaseClient):
    def __init__(
        self,
        request: Request,
        client_key: str,
        client_id: str,
        chat_id: str,
        user_id: int,
        login_user: UserPayload,
        work_type: WorkType,
        websocket: WebSocket,
        **kwargs,
    ):
        super().__init__(request, client_key, client_id, chat_id, user_id, login_user, work_type, websocket, **kwargs)

        self.workflow: RedisCallback | None = None
        self.latest_history: ChatMessage | None = None
        self.hash_key = None
        self.ws_closed = False
        self.run_lock = asyncio.Lock()
        from bisheng.chat_session.domain.session_subject import SessionSubject

        self.session_subject = kwargs.get("session_subject") or SessionSubject.natural_person(
            tenant_id=login_user.tenant_id, user_id=login_user.user_id
        )
        self.execution_snapshot = kwargs.get("execution_snapshot")
        self.execution_port = kwargs.get("workflow_execution_port")

    async def close(self, force_stop=False):
        # If the user is not actively stopping, setwsTurn the flag off, but there is no need to abortworkflowExecution
        if not force_stop:
            self.ws_closed = True
        # Non-Session Mode OffworkflowImplementation, Session mode determines if the user took the initiative to close
        if self.workflow:
            if force_stop or not self.chat_id:
                await self.workflow.async_set_workflow_stop()
                workflow_over = await self.workflow_run()
                while not workflow_over:
                    if self.ws_closed:
                        break
                    workflow_over = await self.workflow_run()
                    await asyncio.sleep(0.5)
        else:
            await self.send_response("processing", "close", "")
        await super().close()

    async def _handle_message(self, message: dict[any, any]):
        try:
            await self._dispatch_message(message)
        except BaseErrorCode as error:
            logger.opt(exception=True).warning("workflow request rejected")
            await self._report_request_error(error)
        except HTTPException as error:
            logger.opt(exception=True).warning("workflow request authorization failed")
            error_type = {403: UnAuthorizedError, 404: NotFoundError}.get(error.status_code, WorkFlowTaskOtherError)
            await self._report_request_error(error_type())
        except Exception:
            logger.exception("workflow request failed")
            # Internal exception details can contain credentials or provider URLs.
            await self._report_request_error(WorkFlowTaskOtherError())

    async def _report_request_error(self, error: BaseErrorCode):
        await error.websocket_close_message(websocket=self.websocket, close_ws=False)
        await self.send_response("processing", "close", "")

    def _new_workflow_callback(self, unique_id: str):
        # The endpoint supplied this snapshot. Browser messages cannot select
        # a persistence channel; use the same channel for WS and worker writes.
        return RedisCallback(
            unique_id,
            self.client_id,
            self.chat_id,
            self.user_id,
            source="api" if self.execution_snapshot is not None else "platform",
        )

    async def _dispatch_message(self, message: dict[any, any]):
        if message.get("flow_id", self.client_id) != self.client_id:
            raise ResourceReferenceInvalidError(reason="workflow_connection_root_mismatch")
        if message.get("action") in {"input", "stop"}:
            if message.get("chat_id", self.chat_id) != self.chat_id:
                raise NotFoundError.http_exception()
            if self.chat_id and self.session_subject is not None:
                session = await ChatSessionService.get_subject_session(self.chat_id, self.session_subject)
                if session.flow_id != self.client_id:
                    raise NotFoundError.http_exception()
        if message.get("action") == "init_data":
            # InisialisasiworkflowDATA
            await self.init_workflow(message)
        elif message.get("action") == "check_status":
            await self.check_status(message)
        elif message.get("action") == "input":
            await self.handle_user_input(message.get("data"))
        elif message.get("action") == "stop":
            await self.close(force_stop=True)
            # await self.stop_handle_message(message)
        else:
            logger.warning("Unsupported workflow action workflow_id={}", self.client_id)

    async def init_history(self):
        port = self.kwargs.get("conversation_persistence")
        scope = port.scope(self.chat_id, self.client_id, self.user_id) if port and self.chat_id else nullcontext()
        with scope:
            await self._init_history_in_scope()

    async def _init_history_in_scope(self):
        if not self.chat_id:
            return
        self.latest_history = await ChatMessageDao.aget_latest_message_by_chatid(self.chat_id)
        if not self.latest_history:
            # The user clicks New Session to log the audit
            AuditLogService.create_chat_workflow(self.login_user, get_request_ip(self.request), self.client_id)

    async def check_status(self, message: dict, is_init: bool = False) -> (bool, str):
        """
        bool: Indicates if re-execution is requiredworkflow
        """
        # chat ws connection first handle
        if message.get("flow_id", self.client_id) != self.client_id:
            raise ResourceReferenceInvalidError(reason="workflow_connection_root_mismatch")
        workflow_id = self.client_id
        chat_id = message.get("chat_id", self.chat_id) or ""
        if chat_id and self.session_subject is not None:
            session = await ChatSessionService.get_subject_session_if_exists(
                chat_id,
                self.session_subject,
            )
            if session is not None and session.flow_id != workflow_id:
                raise NotFoundError.http_exception()
            if session is None:
                workflow_db = FlowDao.get_flow_by_id(workflow_id)
                if workflow_db is None:
                    raise NotFoundError.http_exception()
                await ChatSessionService.create_subject_session(
                    MessageSession(
                        chat_id=chat_id,
                        flow_id=workflow_id,
                        flow_name=workflow_db.name,
                        flow_type=workflow_db.flow_type,
                        user_id=self.user_id,
                    ),
                    self.session_subject,
                )
        if not chat_id and self.execution_snapshot is None:
            await require_business_action(
                self.login_user, resource_type="workflow", resource_id=workflow_id, action="edit"
            )
        # Commit the connection target only after ownership/flow checks pass.
        self.chat_id = chat_id
        if self.chat_id and self.memory_register is not None:
            await self._register_memory_session()
        unique_id = generate_uuid()
        if self.chat_id:
            await self.init_history()
            unique_id = f"{self.chat_id}_async_task_id"
        logger.debug(f"init workflow with unique_id: {unique_id}, workflow_id: {workflow_id}, chat_id: {self.chat_id}")
        self.workflow = self._new_workflow_callback(unique_id)
        if not await self.ensure_workflow_available(workflow_id):
            return False, unique_id

        status_info = self.workflow.get_workflow_status()
        if not status_info:
            # Indicates that the last run was completed
            self.workflow = None
            if self.latest_history and not is_init:
                # Let the front-end terminate the last run
                await self.send_response("processing", "close", WORKFLOW_STATUS_CHECK_FINISHED)
            return True, unique_id

        terminal_statuses = [WorkflowStatus.FAILED.value, WorkflowStatus.SUCCESS.value]
        if status_info["status"] in terminal_statuses:
            close_message = WORKFLOW_STATUS_CHECK_FINISHED if self.latest_history and not is_init else ""
            workflow_over = await self.workflow_run(close_message=close_message)
            return workflow_over, unique_id

        # Indicates that the session is still running
        if status_info["status"] == WorkflowStatus.INPUT.value and self.latest_history:
            # If it is a state waiting for user input, you need to resend the last input message to the front-end
            if self.latest_history.category in [
                WorkflowEventType.UserInput.value,
                WorkflowEventType.OutputWithInput.value,
                WorkflowEventType.OutputWithChoose.value,
            ]:
                send_message = self.latest_history.model_dump()
                send_message["message"] = json.loads(send_message["message"])
                send_message["message_id"] = send_message.pop("id")
                await self.send_json(send_message)

        await self.send_response("processing", "begin", "")
        logger.debug("init workflow over, continue run workflow")
        await self.workflow_run()
        return False, unique_id

    async def _register_memory_session(self) -> None:
        """F132: call the callback injected by the logged-in endpoint (never set for guest/open)."""
        try:
            result = self.memory_register(self.chat_id)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception("memory session registration failed chat_id={}", self.chat_id)

    async def get_execute_worker(self) -> str | None:
        if not self.hash_key:
            self.hash_key = self.chat_id if self.chat_id else generate_uuid()
        return await workflow_stateful_worker.find_task_node(self.hash_key)

    async def init_workflow(self, message: dict):
        if self.workflow is not None:
            return
        try:
            if not isinstance(self.execution_port, WorkflowExecutionPort):
                raise ReferenceCoverageNotReadyError(reason="workflow_execution_admission_unconfigured")
            # Admission precedes check_status: it may create a chat session.
            # The endpoint-bound Port verifies claims and supplies the actual
            # saved or explicitly authorized preview graph.
            workflow_data = await self.execution_port.prepare_initial(
                claimed_flow_id=message.get("flow_id", self.client_id),
                graph=message.get("data"),
                chat_id=message.get("chat_id"),
                execution_mode=message.get("execution_mode"),
                version_hint=message.get("version_id"),
            )
            workflow_id = self.client_id
            bound_message = {**message, "flow_id": workflow_id}
            flag, unique_id = await self.check_status(bound_message, is_init=True)
            # Description workflow In operation or offline
            if not flag:
                return
            # Department concurrency: a page lease is only re-asserted; without
            # one this connection takes its own execution lease. Checked before
            # the workflow record is created so a rejection leaves no stale
            # WAITING run behind.
            flow_outcome = await ensure_client_execution_lease(self)
            if flow_outcome == "rejected":
                await self._report_request_error(DepartmentDailyChatConcurrentLimitError())
                return
            # Start a new workflow
            self.workflow = self._new_workflow_callback(unique_id)
            await self.workflow.async_set_workflow_data(workflow_data)
            await self.workflow.async_set_workflow_status(WorkflowStatus.WAITING.value)
            # Start asynchronous task
            from bisheng.tool.domain.services.mcp_turn import browser_reference

            queue = await self.get_execute_worker()
            task_options = {}
            if self.execution_snapshot is None:
                if not self.chat_id:
                    task_options.update(
                        memory_debug=True, assistant_context_ids=message.get("assistant_context_ids") or {}
                    )
                ref = browser_reference(self.login_user)
                card_chat = self.chat_id or message.get("mcp_chat_id")
                if ref and isinstance(card_chat, str) and 0 < len(card_chat) <= 256:
                    task_options["mcp_turn"] = {"reference": ref, "chat_id": card_chat, "worker_key": self.hash_key}

            execute_workflow.apply_async(
                [
                    unique_id,
                    workflow_id,
                    self.chat_id,
                    self.user_id,
                    "api" if self.execution_snapshot is not None else "platform",
                    self.execution_snapshot,
                ],
                kwargs=task_options or None,
                queue=queue,
            )
            await self.send_response("processing", "begin", "")
            await self.workflow_run()
        except BaseErrorCode as error:
            self.workflow = None
            await self._report_request_error(error)
            return
        except HTTPException:
            self.workflow = None
            raise
        except Exception:
            logger.exception("init_workflow_error")
            self.workflow = None
            await self._report_request_error(WorkFlowTaskOtherError())
            return

    async def workflow_run(self, close_message: str | dict = ""):
        async with self.run_lock:
            return await self._workflow_run(close_message=close_message)

    async def _workflow_run(self, close_message: str | dict = ""):
        logger.debug("start workflow run")
        if not self.workflow:
            logger.warning("workflow is over by other task")
            return True

        # Needs to constantly evolve fromredisGet inworkflowReturned Message
        async for event in self.workflow.get_response_until_break():
            await self.send_json(event)

        status_info = await self.workflow.async_get_workflow_status()
        if not status_info or status_info["status"] in [WorkflowStatus.FAILED.value, WorkflowStatus.SUCCESS.value]:
            logger.debug(f"workflow is {status_info}, clear workflow object")
            await self.workflow.async_clear_workflow_status()
            self.workflow = None
            await self.send_response("processing", "close", close_message)
            return True

        # Description runs to the state to be entered
        elif status_info["status"] != WorkflowStatus.INPUT.value:
            logger.warning(f"workflow status is unknown: {status_info}")
        return False

    async def ensure_workflow_available(self, workflow_id: str) -> bool:
        # Draft previews may run offline flows, but never deleted ones.
        workflow_db = FlowDao.get_flow_by_id(workflow_id)
        if workflow_db and (
            (not self.chat_id and self.execution_snapshot is None) or workflow_db.status == FlowStatus.ONLINE.value
        ):
            return True

        if self.workflow:
            await self.workflow.async_set_workflow_stop()
            # The worker consumes the stop marker before terminal-state cleanup.
            self.workflow = None
        await WorkflowOfflineError().websocket_close_message(websocket=self.websocket, close_ws=False)
        await self.send_response("processing", "close", "")
        return False

    async def handle_user_input(self, data: dict):
        if not await self.ensure_workflow_available(self.client_id):
            return
        logger.debug("Workflow input received workflow_id={}", self.client_id)
        if not self.workflow:
            await self.send_response("processing", "close", "")
            return
        status_info = await self.workflow.async_get_workflow_status()
        if not status_info:
            self.workflow = None
            await self.send_response("processing", "close", "")
            return
        if status_info["status"] != WorkflowStatus.INPUT.value:
            logger.warning(f"workflow is not input status: {status_info}")
        else:
            # Department concurrency: checked before the input is written, so a
            # rejection leaves the run in INPUT rather than a stranded
            # INPUT_OVER with no worker behind it.
            flow_outcome = await ensure_client_execution_lease(self)
            if flow_outcome == "rejected":
                await self._report_request_error(DepartmentDailyChatConcurrentLimitError())
                return
            user_input = {}
            message_id = None
            new_message = None
            new_files = None
            # Exactly one interrupted node is supported; extra nodes can carry
            # executable parameter mutations and must not be dropped silently.
            if not isinstance(data, dict) or len(data) != 1:
                raise WorkFlowInvalidUserInputError(msg="input must contain exactly one waiting node")
            for node_id, node_info in data.items():
                user_input[node_id] = node_info["data"]
                message_id = node_info.get("message_id")
                new_message = node_info.get("message")
                # Attachments as data — the node reads them from
                # ``dialog_files_content``, this is what the message keeps.
                new_files = node_info.get("files")
                break
            await self.workflow.async_set_user_input(
                user_input,
                message_id=message_id,
                message_content=new_message,
                files=new_files,
                verify_input=True,
            )
            await self.workflow.async_set_workflow_status(WorkflowStatus.INPUT_OVER.value)
            continue_workflow.apply_async(
                [
                    self.workflow.unique_id,
                    self.workflow.workflow_id,
                    self.workflow.chat_id,
                    self.workflow.user_id,
                    "api" if self.execution_snapshot is not None else "platform",
                    self.execution_snapshot,
                ],
                queue=await self.get_execute_worker(),
            )
            await self.workflow_run()
        # await self.workflow_run()
