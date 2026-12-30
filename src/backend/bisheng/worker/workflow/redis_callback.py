import asyncio
import json
import os
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import nullcontext
from copy import deepcopy

from langchain_core.documents import Document
from loguru import logger

from bisheng.api.v1.schema.workflow import WorkflowEventType
from bisheng.api.v1.schemas import ChatResponse
from bisheng.chat_session.application.conversation_persistence import ConversationPersistence
from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema, CitationType
from bisheng.citation.domain.services.citation_prompt_helper import (
    attach_temp_object_names,
    collect_rag_citation_registry_items,
    save_message_citations_sync,
    select_registry_items_for_persistence,
    strip_unregistered_citation_markers,
)
from bisheng.common.chat.utils import SourceType, sync_judge_source
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.errcode.flow import (
    WorkFlowInvalidUserInputError,
    WorkFlowNodeRunMaxTimesError,
    WorkFlowNodeUpdateError,
    WorkFlowTaskBusyError,
    WorkFlowTaskOtherError,
    WorkFlowVersionUpdateError,
    WorkFlowWaitUserTimeoutError,
)
from bisheng.common.schemas.telemetry.event_data_schema import NewMessageSessionEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.config_service import settings
from bisheng.common.utils.title_generator import generate_conversation_title_sync
from bisheng.core.cache.redis_manager import get_redis_client_sync
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.chat_attachment import promote_chat_attachments_sync
from bisheng.database.models.flow import FlowDao, FlowType
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.database.models.session import MessageSession, MessageSessionDao
from bisheng.llm.domain import LLMService
from bisheng.utils.threadpool import thread_pool
from bisheng.workflow.callback.base_callback import BaseCallback
from bisheng.workflow.callback.event import (
    GuideQuestionData,
    GuideWordData,
    NodeEndData,
    NodeStartData,
    OutputMsgChooseData,
    OutputMsgData,
    OutputMsgInputData,
    StreamMsgData,
    StreamMsgOverData,
    UserInputData,
)
from bisheng.workflow.common.workflow import WorkflowStatus


class RedisCallback(BaseCallback):
    def __init__(self, unique_id: str, workflow_id: str, chat_id: str, user_id: int, **kwargs):
        # F022 INV-T18: Owner tenant of the Flow (set by the celery task entry
        # via tasks.py from FlowDao.get_flow_by_id) — used by sync helpers
        # such as generate_session_title that resolve workbench config in a
        # worker context with no admin-scope ContextVar.
        self.tenant_id = kwargs.pop("tenant_id", None)
        super().__init__()
        # Unique for asynchronous tasksID
        self.unique_id = unique_id
        self.workflow_id = workflow_id
        self.chat_id = chat_id
        self.user_id = user_id
        self.workflow = None
        self.create_session = False
        self.source = kwargs.get("source", "platform")  # only platform or api

        self.new_session = None

        self.redis_client = get_redis_client_sync()
        self.workflow_data_key = f"workflow:{unique_id}:data"
        self.workflow_status_key = f"workflow:{unique_id}:status"
        self.workflow_event_key = f"workflow:{unique_id}:event"
        self.workflow_input_key = f"workflow:{unique_id}:input"
        self.workflow_pending_key = f"workflow:{unique_id}:pending_input"
        self.workflow_stop_key = f"workflow:{unique_id}:stop"
        self.workflow_expire_time = settings.get_workflow_conf().timeout * 60 + 60

    def set_workflow_data(self, data: dict, override: dict | None = None):
        data = self.override_nodes_params(data, override)
        self.redis_client.set(self.workflow_data_key, data, expiration=self.workflow_expire_time)

    @staticmethod
    def override_nodes_params(data: dict, override: dict | None = None) -> dict:
        data = deepcopy(data)
        if not override:
            return data
        if not isinstance(override, dict) or any(not isinstance(value, dict) for value in override.values()):
            raise WorkFlowInvalidUserInputError(msg="override must contain objects per node")
        nodes = {node.get("data", {}).get("id"): node.get("data", {}) for node in data.get("nodes", [])}
        if set(override) - set(nodes):
            raise WorkFlowInvalidUserInputError(msg="override contains undefined nodes")
        for node_id, values in override.items():
            params = [param for group in nodes[node_id].get("group_params", []) for param in group.get("params", [])]
            if set(values) - {param.get("key") for param in params}:
                raise WorkFlowInvalidUserInputError(msg="override contains undefined fields")
            for param in params:
                if param.get("key") in values:
                    param["value"] = deepcopy(values[param["key"]])
        return data

    async def async_set_workflow_data(self, data: dict):
        await self.redis_client.aset(self.workflow_data_key, data, expiration=self.workflow_expire_time)

    def get_workflow_data(self) -> dict:
        return self.redis_client.get(self.workflow_data_key)

    def set_workflow_status(self, status: str, reason: str | None = None):
        self.redis_client.set(
            self.workflow_status_key,
            {"status": status, "reason": reason, "time": time.time()},
            expiration=3600 * 24 * 7,
        )
        if status in [WorkflowStatus.FAILED.value, WorkflowStatus.SUCCESS.value]:
            # Message Events and StatuskeyConsumption may also be required
            self.redis_client.delete(self.workflow_data_key)
            self.redis_client.delete(self.workflow_input_key)

    async def async_set_workflow_status(self, status: str, reason: str | None = None):
        await self.redis_client.aset(
            self.workflow_status_key,
            {"status": status, "reason": reason, "time": time.time()},
            expiration=3600 * 24 * 7,
        )
        if status in [WorkflowStatus.FAILED.value, WorkflowStatus.SUCCESS.value]:
            # Message Events and StatuskeyConsumption may also be required
            await self.redis_client.adelete(self.workflow_data_key)
            await self.redis_client.adelete(self.workflow_input_key)

    def get_workflow_status(self) -> dict | None:
        workflow_status = self.redis_client.get(self.workflow_status_key)
        return workflow_status

    async def async_get_workflow_status(self) -> dict | None:
        workflow_status = await self.redis_client.aget(self.workflow_status_key)
        if workflow_status and (workflow_status.get("reason") or "").startswith("mcp:"):
            from bisheng.workflow.graph.mcp_resume import TTL, _batch_id

            if _batch_id(workflow_status) and time.time() - workflow_status["time"] >= TTL:
                from bisheng.common.errcode.base import encode_workflow_error
                from bisheng.common.errcode.tool import McpOAuthError

                await self.async_set_workflow_status(
                    WorkflowStatus.FAILED.value, encode_workflow_error(McpOAuthError("stale"))
                )
                return await self.redis_client.aget(self.workflow_status_key)
        return workflow_status

    def clear_workflow_status(self):
        self.redis_client.delete(self.workflow_status_key)
        self.redis_client.delete(self.workflow_stop_key)
        self.redis_client.delete(self.workflow_data_key)

    async def async_clear_workflow_status(self):
        await self.redis_client.adelete(self.workflow_status_key)
        await self.redis_client.adelete(self.workflow_stop_key)
        await self.redis_client.adelete(self.workflow_data_key)

    def insert_workflow_response(self, event: dict):
        self.redis_client.rpush(self.workflow_event_key, json.dumps(event), expiration=self.workflow_expire_time)

    def get_workflow_response(self) -> ChatResponse | None:
        response = self.redis_client.lpop(self.workflow_event_key)
        if self.get_workflow_stop():
            self.redis_client.delete(self.workflow_event_key)
            return None
        if response:
            response = ChatResponse(**json.loads(response))
        return response

    async def async_get_workflow_response(self) -> ChatResponse | None:
        response = await self.redis_client.alpop(self.workflow_event_key)
        if await self.async_get_workflow_stop():
            await self.redis_client.adelete(self.workflow_event_key)
            return None
        if response:
            response = ChatResponse(**json.loads(response))
        return response

    def build_chat_response(self, category, category_type, message, extra=None, files=None):
        return ChatResponse(
            user_id=self.user_id,
            chat_id=self.chat_id,
            flow_id=self.workflow_id,
            type=category_type,
            message=message,
            category=category,
            extra=extra,
            files=files,
        )

    def parse_workflow_failed(self, status_info: dict) -> ChatResponse | None:
        from bisheng.common.errcode.base import decode_workflow_error

        decoded_error = decode_workflow_error(status_info.get("reason"))
        if decoded_error is not None:
            return self.build_chat_response(
                WorkflowEventType.Error.value,
                "over",
                message=decoded_error,
            )
        if status_info["reason"].find("-- has run more than the maximum number of times") != -1:
            return self.build_chat_response(
                WorkflowEventType.Error.value,
                "over",
                message=WorkFlowNodeRunMaxTimesError(exception=status_info["reason"].split("--")[0]).to_dict(),
            )
        elif status_info["reason"].find("workflow wait user input timeout") != -1:
            return self.build_chat_response(
                WorkflowEventType.Error.value, "over", message=WorkFlowWaitUserTimeoutError().to_dict()
            )
        elif status_info["reason"].find("-- node params is error") != -1:
            return self.build_chat_response(
                WorkflowEventType.Error.value,
                "over",
                message=WorkFlowNodeUpdateError(exception=status_info["reason"].split("--")[0]).to_dict(),
            )
        elif status_info["reason"].find("-- workflow node is update") != -1:
            return self.build_chat_response(
                WorkflowEventType.Error.value,
                "over",
                message=WorkFlowVersionUpdateError(exception=status_info["reason"].split("--")[0]).to_dict(),
            )
        elif status_info["reason"].find("stop by user") != -1:
            return None
        else:
            return self.build_chat_response(
                WorkflowEventType.Error.value, "over", WorkFlowTaskOtherError(exception=status_info["reason"]).to_dict()
            )

    def sync_get_response_until_break(self) -> Iterator[ChatResponse]:
        while True:
            # get workflow status
            status_info = self.get_workflow_status()
            if not status_info:
                yield self.build_chat_response(
                    WorkflowEventType.Error.value,
                    "over",
                    message=WorkFlowTaskOtherError(exception=Exception("workflow status not found")).to_dict(),
                )
                break
            elif status_info["status"] in [WorkflowStatus.FAILED.value, WorkflowStatus.SUCCESS.value]:
                while True:
                    chat_response = self.get_workflow_response()
                    if not chat_response:
                        break
                    yield chat_response
                if status_info["status"] == WorkflowStatus.FAILED.value:
                    error_resp = self.parse_workflow_failed(status_info)
                    if error_resp:
                        yield error_resp
                break
            elif status_info["status"] == WorkflowStatus.INPUT.value:
                while True:
                    chat_response = self.get_workflow_response()
                    if not chat_response:
                        break
                    yield chat_response
                break
            elif (
                status_info["status"] in [WorkflowStatus.WAITING.value, WorkflowStatus.INPUT_OVER.value]
                and time.time() - status_info["time"] > 10
            ):
                # 10No status update received in seconds, descriptionworkflowNot started, could becelery workerThreads full
                self.set_workflow_status(WorkflowStatus.FAILED.value, "workflow task execute busy")
                yield self.build_chat_response(
                    WorkflowEventType.Error.value, "over", message=WorkFlowTaskBusyError().to_dict()
                )
                break
            elif time.time() - status_info["time"] > 86400:
                yield self.build_chat_response(
                    WorkflowEventType.Error.value,
                    "over",
                    WorkFlowTaskOtherError(exception=Exception("workflow status not update over 1 day")).to_dict(),
                )
                self.set_workflow_status(WorkflowStatus.FAILED.value, "workflow status not update over 1 day")
                self.set_workflow_stop()
                break
            else:
                chat_response = self.get_workflow_response()
                if not chat_response:
                    time.sleep(1)
                    continue
                yield chat_response

    async def get_response_until_break(self) -> AsyncIterator[ChatResponse]:
        """Continuous accessworkflowright of privacyresponseuntil the end of the run is encountered or pending entry"""
        while True:
            # get workflow status
            status_info = await self.async_get_workflow_status()
            if not status_info:
                yield self.build_chat_response(
                    WorkflowEventType.Error.value,
                    "over",
                    message=WorkFlowTaskOtherError(exception=Exception("workflow status not found")).to_dict(),
                )
                break
            elif status_info["status"] in [WorkflowStatus.FAILED.value, WorkflowStatus.SUCCESS.value]:
                while True:
                    chat_response = await self.async_get_workflow_response()
                    if not chat_response:
                        break
                    yield chat_response
                if status_info["status"] == WorkflowStatus.FAILED.value:
                    error_resp = self.parse_workflow_failed(status_info)
                    if error_resp:
                        yield error_resp
                break
            elif status_info["status"] == WorkflowStatus.INPUT.value:
                while True:
                    chat_response = await self.async_get_workflow_response()
                    if not chat_response:
                        break
                    yield chat_response
                break
            elif (
                status_info["status"] in [WorkflowStatus.WAITING.value, WorkflowStatus.INPUT_OVER.value]
                and time.time() - status_info["time"] > 10
            ):
                # 10No status update received in seconds, descriptionworkflowNot started, could becelery workerThreads full
                await self.async_set_workflow_status(WorkflowStatus.FAILED.value, "workflow task execute busy")
                yield self.build_chat_response(
                    WorkflowEventType.Error.value, "over", message=WorkFlowTaskBusyError().to_dict()
                )
                break
            elif time.time() - status_info["time"] > 86400:
                yield self.build_chat_response(
                    WorkflowEventType.Error.value,
                    "over",
                    message=WorkFlowTaskOtherError(
                        exception=Exception("workflow status not update over 1 day")
                    ).to_dict(),
                )
                await self.async_set_workflow_status(
                    WorkflowStatus.FAILED.value, "workflow status not update over 1 day"
                )
                await self.async_set_workflow_stop()
                break
            else:
                chat_response = await self.async_get_workflow_response()
                if not chat_response:
                    waiting_for_user = (status_info.get("reason") or "").startswith("mcp:")
                    await asyncio.sleep(0.5 if waiting_for_user else 0.01)
                    continue
                yield chat_response

    def _remember_pending_input(self, response: ChatResponse):
        self.redis_client.set(
            self.workflow_pending_key,
            {"message": response.message, "message_id": response.message_id},
            expiration=self.workflow_expire_time,
        )

    def _verify_pending_input(self, pending: dict | None, data: dict, message_id: int | None):
        if not pending or message_id != pending.get("message_id"):
            raise WorkFlowInvalidUserInputError(msg="input does not match the current waiting message")
        message = pending["message"]
        if "input_schema" in message:
            self._verify_input_schema(message, data)
        else:
            values = self._verify_node_input(message, data)
            if not message.get("key") or set(values) != {message["key"]}:
                raise WorkFlowInvalidUserInputError(msg="input contains undefined fields")

    def set_user_input(
        self, data: dict, message_id: int | None = None, message_content: str | None = None, verify_input: bool = False
    ):
        if verify_input:
            self._verify_pending_input(self.redis_client.get(self.workflow_pending_key), data, message_id)
        port = (
            ConversationPersistence(self.user_id)
            if getattr(self, "source", None) == "platform" and self.chat_id
            else None
        )
        scope = port.scope(self.chat_id, self.workflow_id, self.user_id) if port else nullcontext()
        with scope:
            if self.chat_id and message_id:
                message_db = self._own_message(ChatMessageDao.get_message_by_id(message_id), verify_input)
                self.update_old_message(data, message_db, message_content, verify_input)
            # Notify Asynchronous Task User Input
            self.redis_client.set(self.workflow_input_key, data, expiration=self.workflow_expire_time)
            return

    async def async_set_user_input(
        self,
        data: dict,
        message_id: int | None = None,
        message_content: str | None = None,
        verify_input: bool = False,
        files: list | None = None,
    ):
        if verify_input:
            self._verify_pending_input(await self.redis_client.aget(self.workflow_pending_key), data, message_id)
        port = (
            ConversationPersistence(self.user_id)
            if getattr(self, "source", None) == "platform" and self.chat_id
            else None
        )
        scope = port.scope(self.chat_id, self.workflow_id, self.user_id) if port else nullcontext()
        with scope:
            if self.chat_id and message_id:
                message_db = self._own_message(await ChatMessageDao.aget_message_by_id(message_id), verify_input)
                await self.async_update_old_message(data, message_db, message_content, verify_input, files)
            # Notify Asynchronous Task User Input
            await self.redis_client.aset(self.workflow_input_key, data, expiration=self.workflow_expire_time)
            return

    def _own_message(self, message_db: ChatMessage | None, verify_input: bool) -> ChatMessage | None:
        """When verifying caller input, a message of another session counts as not found."""
        if (getattr(self, "source", None) == "platform" or verify_input) and (
            message_db is None
            or message_db.chat_id != self.chat_id
            or message_db.flow_id != self.workflow_id
            or message_db.user_id != self.user_id
        ):
            raise WorkFlowInvalidUserInputError(msg="message_id does not belong to this conversation")
        return message_db

    @staticmethod
    def _verify_node_input(input_schema_message: dict, user_input: dict) -> dict:
        """Return the input of the waiting node; the caller input must be an object per node."""
        node_id = input_schema_message["node_id"]
        if not isinstance(user_input, dict) or set(user_input) != {node_id}:
            raise WorkFlowInvalidUserInputError(msg=f"input does not contain the waiting node {node_id}")
        node_input = user_input[node_id]
        if not isinstance(node_input, dict):
            raise WorkFlowInvalidUserInputError(msg=f"input of node {node_id} must be an object")
        return node_input

    @classmethod
    def _verify_input_schema(cls, input_schema_message: dict, user_input: dict):
        """Verify that the user input matches the input schema"""
        user_input = cls._verify_node_input(input_schema_message, user_input)
        input_schema = input_schema_message["input_schema"]
        if input_schema["tab"] == "form_input":
            user_input_keys = dict.fromkeys(user_input.keys())
            for key_info in input_schema["value"]:
                key = key_info["key"]
                if key not in user_input:
                    raise WorkFlowInvalidUserInputError(msg=f"key {key} not found in user input")
                user_input_keys.pop(key)
            if user_input_keys:
                raise WorkFlowInvalidUserInputError(msg=f"extra key {list(user_input_keys.keys())} found in user input")
        else:
            if input_schema["key"] not in user_input:
                raise WorkFlowInvalidUserInputError(msg=f"key {input_schema['key']} not found in user input")
            extra_keys = set(user_input) - {input_schema["key"], "dialog_files_content"}
            if extra_keys:
                raise WorkFlowInvalidUserInputError(msg=f"extra key {sorted(extra_keys)} found in user input")

    _INPUT_CATEGORIES = frozenset(
        {
            WorkflowEventType.UserInput.value,
            WorkflowEventType.OutputWithInput.value,
            WorkflowEventType.OutputWithChoose.value,
        }
    )

    @classmethod
    def _update_old_message(
        cls,
        user_input: dict,
        message_db: ChatMessage,
        message_content: str,
        verify_input: bool = False,
        files: list | None = None,
    ):
        """
        if ChatResponse is not None: add new message
        if ChatMessage is not None: update old message
        return ChatResponse | None, ChatMessage | None
        """
        if not message_db:
            if verify_input:
                raise WorkFlowInvalidUserInputError(msg="message_id does not match a message in this session")
            return None
        # Update the input and selection of the user in the output to be entered message
        old_message = json.loads(message_db.message)
        if verify_input:
            if message_db.category not in cls._INPUT_CATEGORIES:
                raise WorkFlowInvalidUserInputError(msg="message_id does not refer to a message that waits for input")
            if message_db.category != WorkflowEventType.UserInput.value:
                node_input = cls._verify_node_input(old_message, user_input)
                if set(node_input) != {old_message["key"]}:
                    raise WorkFlowInvalidUserInputError(msg="input contains missing or undefined fields")
        if message_db.category == WorkflowEventType.OutputWithInput.value:
            old_message["hisValue"] = user_input[old_message["node_id"]][old_message["key"]]
        elif message_db.category == WorkflowEventType.OutputWithChoose.value:
            old_message["hisValue"] = user_input[old_message["node_id"]][old_message["key"]]
        elif message_db.category == WorkflowEventType.UserInput.value:
            if verify_input:
                cls._verify_input_schema(old_message, user_input)
            user_input = user_input[old_message["node_id"]]

            # If the front-end passes user input, the front-end content is used.
            if message_content:
                user_input_message = message_content
            # Instructions are form inputs
            elif old_message["input_schema"]["tab"] == "form_input":
                user_input_message = ""
                for key_info in old_message["input_schema"]["value"]:
                    user_input_message += f"{key_info['value']}:{user_input.get(key_info['key'], '')}\n"
            else:
                # Description Dialog Input, Uploaded file information needs to be added, It is related to the data structure of the input node.
                user_input_message = user_input[old_message["input_schema"]["key"]]
                dialog_files_content = user_input.get("dialog_files_content", [])
                for one in dialog_files_content:
                    user_input_message += f"\n{os.path.basename(one).split('?')[0]}"
            return ChatResponse(
                message=user_input_message,
                category="question",
                # Carry the attachments as data, not just as filenames appended
                # to the text — that is what lets them render and be kept.
                files=files or [],
            ), None
        message_db.message = json.dumps(old_message, ensure_ascii=False)
        return None, message_db

    def update_old_message(
        self,
        user_input: dict,
        message_db: ChatMessage,
        message_content: str,
        verify_input: bool = False,
        files: list | None = None,
    ):
        chat_response, message = self._update_old_message(user_input, message_db, message_content, verify_input, files)
        if chat_response:
            self.save_chat_message(chat_response)
            return
        if message:
            ChatMessageDao.update_message_model(message)

    async def async_update_old_message(
        self,
        user_input: dict,
        message_db: ChatMessage,
        message_content: str,
        verify_input: bool = False,
        files: list | None = None,
    ):
        chat_response, message = self._update_old_message(user_input, message_db, message_content, verify_input, files)
        if chat_response:
            self.save_chat_message(chat_response)
            return
        if message:
            await ChatMessageDao.aupdate_message_model(message)

    def get_user_input(self) -> dict | None:
        ret = self.redis_client.get(self.workflow_input_key)
        if ret:
            self.redis_client.delete(self.workflow_input_key)
        return ret

    def set_workflow_stop(self):
        from bisheng.worker.workflow.tasks import stop_workflow

        self.redis_client.set(self.workflow_stop_key, 1, expiration=3600 * 24)
        stop_workflow.delay(self.unique_id, self.workflow_id, self.chat_id, self.user_id)

    async def async_set_workflow_stop(self):
        from bisheng.worker.workflow.tasks import stop_workflow

        await self.redis_client.aset(self.workflow_stop_key, 1, expiration=3600 * 24)
        stop_workflow.delay(self.unique_id, self.workflow_id, self.chat_id, self.user_id)

    def get_workflow_stop(self) -> bool | None:
        """In order to stop in timeworkflow, Do not cache memory"""
        return self.redis_client.get(self.workflow_stop_key) == 1

    async def async_get_workflow_stop(self) -> bool | None:
        """In order to stop in timeworkflow, Do not cache memory"""
        return await self.redis_client.aget(self.workflow_stop_key) == 1

    def send_chat_response(self, chat_response: ChatResponse):
        """Send a chat message"""
        self.insert_workflow_response(chat_response.dict())

        # Determine if it needs to be stoppedworkflow, Don't judge when streaming, queries are too frequent and can't be stoppedworkflow
        if chat_response.category == WorkflowEventType.StreamMsg.value:
            return
        if self.workflow and self.get_workflow_stop():
            self.workflow.stop()

    def save_chat_message(
        self,
        chat_response: ChatResponse,
        source_documents=None,
        citation_registry_items: list[CitationRegistryItemSchema] | None = None,
    ) -> int | str | None:
        """save chat message to database
        return message id
        """
        if not self.chat_id:
            items = self._finalize_citation_items(
                chat_response,
                source_documents=source_documents,
                citation_registry_items=citation_registry_items,
            )
            save_message_citations_sync(
                message_id=None,
                items=items,
                chat_id=self.chat_id,
                flow_id=self.workflow_id,
            )
            # Generate a fake messageidPrevent duplicate front-end message rendering
            return uuid.uuid4().hex

        # Judgment traceability
        if source_documents:
            result = {}
            extra = {}
            if isinstance(source_documents, Document):
                result = source_documents
            source, result = sync_judge_source(result, source_documents, self.chat_id, extra)
            # File citations use the registry; source=1 is reserved for historical keyword recall.
            chat_response.source = SourceType.NOT_SUPPORT.value if source == SourceType.FILE.value else source
            chat_response.extra = json.dumps(extra, ensure_ascii=False)

        # Attachments the user sent become permanent here, not at upload time —
        # uploads sit in the temp bucket, which clears itself every 3 days.
        # Only the user's own files: what the workflow produced is out of scope.
        # Keyed on category, not is_bot: that field defaults to True, so a
        # question would have been skipped.
        if chat_response.category == "question":
            promote_chat_attachments_sync(chat_response.files, self.user_id)

        # Resolve citations BEFORE the insert: the stored answer must not keep a
        # marker the registry cannot back, so the same item set decides both what
        # is persisted and what survives in the text.
        items = self._finalize_citation_items(
            chat_response,
            source_documents=source_documents,
            citation_registry_items=citation_registry_items,
        )

        port = ConversationPersistence(self.user_id) if getattr(self, "source", None) == "platform" else None
        scope = port.scope(self.chat_id, self.workflow_id, self.user_id) if port else nullcontext()
        with scope:
            template = None
            # Platform prompts are persisted too: create their parent in the
            # same transaction, before Gateway can intercept the first input.
            needs_session = not self.create_session and (
                port is not None or chat_response.category != WorkflowEventType.UserInput.value
            )
            if needs_session and MessageSessionDao.get_one(self.chat_id) is None:
                db_workflow = FlowDao.get_flow_by_id(self.workflow_id)
                template = MessageSession(
                    chat_id=self.chat_id,
                    flow_id=self.workflow_id,
                    flow_name=db_workflow.name,
                    flow_type=FlowType.WORKFLOW.value,
                    user_id=self.user_id,
                )
            row = ChatMessage(
                user_id=self.user_id,
                chat_id=self.chat_id,
                flow_id=self.workflow_id,
                type=chat_response.type,
                is_bot=chat_response.is_bot,
                source=chat_response.source,
                message=chat_response.message
                if isinstance(chat_response.message, str)
                else json.dumps(chat_response.message, ensure_ascii=False),
                extra=chat_response.extra,
                category=chat_response.category,
                files=json.dumps(chat_response.files, ensure_ascii=False),
            )
            if port:
                message, created = port.save(row, template)
            else:
                message = ChatMessageDao.insert_one(row)
                created = MessageSessionDao.insert_one(template) if template is not None else None
            save_message_citations_sync(
                message_id=message.id,
                items=items,
                chat_id=self.chat_id,
                flow_id=self.workflow_id,
            )
            if created is not None:
                self.new_session = created
                telemetry_service.log_event_sync(
                    user_id=self.user_id,
                    event_type=BaseTelemetryTypeEnum.NEW_MESSAGE_SESSION,
                    trace_id=trace_id_var.get(),
                    event_data=NewMessageSessionEventData(
                        session_id=self.chat_id,
                        app_id=self.workflow_id,
                        source=self.source,
                        app_name=created.flow_name,
                        app_type=ApplicationTypeEnum.WORKFLOW,
                    ),
                )
            if needs_session:
                self.create_session = True

        # A greeting can create the session before the user submits anything.
        # Only a persisted question contains content suitable for its title.
        if chat_response.category == "question":
            thread_pool.submit(f"workflow_generate_title_{self.chat_id}", self.generate_session_title)

        return message.id

    @staticmethod
    def _scrub_fabricated_citations(message, items):
        """Drop citation markers the registry cannot back, before the answer is stored.

        The prompt forbids inventing a source id, but nothing enforced it: an
        invented id still renders as a footnote whose detail endpoint 404s, so
        the reader is told "溯源详情加载失败" for what is actually a hallucination.
        Strip those markers where the answer is finalized instead of teaching
        every reader to distrust the ones that remain.

        Mirrors ``_extract_message_text``: a workflow answer arrives either as a
        bare string or as a dict whose ``msg`` holds it.
        """
        if isinstance(message, str):
            return strip_unregistered_citation_markers(message, items)
        if isinstance(message, dict) and isinstance(message.get("msg"), str):
            scrubbed = strip_unregistered_citation_markers(message["msg"], items)
            if scrubbed != message["msg"]:
                return {**message, "msg": scrubbed}
        return message

    def _finalize_citation_items(
        self,
        chat_response: ChatResponse,
        source_documents=None,
        citation_registry_items: list[CitationRegistryItemSchema] | None = None,
    ) -> list[CitationRegistryItemSchema]:
        """Scrub invented markers, then persist only what the (scrubbed) answer cites.

        Canvas debug has no chat_id and used to skip the scrub, so a model that
        copied the prompt example ``knowledgesearch_18f5868b:0`` rendered a
        dead superscript. Scrub against the full registry first: unknown ids
        that sit next to a real citation are dropped; an answer that cited
        nothing registered is rewritten onto this round's ``tempsearch_`` /
        ``knowledgesearch_`` keys so the superscript still opens the file.
        """
        raw_items = list(citation_registry_items or [])
        if not raw_items and source_documents:
            documents = source_documents if isinstance(source_documents, list) else [source_documents]
            raw_items = collect_rag_citation_registry_items(documents)
        chat_response.message = self._scrub_fabricated_citations(chat_response.message, raw_items)
        items = select_registry_items_for_persistence(raw_items, self._extract_message_text(chat_response.message))
        items = self._attach_temp_object_names(items)
        if hasattr(chat_response, "citation_registry_items"):
            chat_response.citation_registry_items = items
        if hasattr(chat_response, "citations"):
            chat_response.citations = items
        return items

    @staticmethod
    def _resolve_citation_items(
        answer_text: str,
        source_documents=None,
        citation_registry_items: list[CitationRegistryItemSchema] | None = None,
    ) -> list[CitationRegistryItemSchema]:
        items = list(citation_registry_items or [])
        if not items and source_documents:
            documents = source_documents if isinstance(source_documents, list) else [source_documents]
            items = collect_rag_citation_registry_items(documents)
        return select_registry_items_for_persistence(items, answer_text)

    def _load_question_attachment_files(self) -> list[dict]:
        """Question-message files already promoted by F043, used to fill objectName."""
        files: list[dict] = []
        if not self.chat_id:
            return files
        try:
            messages = ChatMessageDao.get_messages_by_chat_id(self.chat_id, category_list=["question"], limit=20)
            for message in messages:
                raw = message.files
                parsed = json.loads(raw) if isinstance(raw, str) else (raw or [])
                if isinstance(parsed, list):
                    files.extend(file for file in parsed if isinstance(file, dict))
        except Exception:
            logger.exception("failed to load question attachments for temp citations")
        return files

    def _attach_temp_object_names(
        self,
        items: list[CitationRegistryItemSchema],
    ) -> list[CitationRegistryItemSchema]:
        """Write F043 object keys onto cited temp items before they are persisted."""
        if not items:
            return items
        try:
            return attach_temp_object_names(items, self._load_question_attachment_files(), self.user_id)
        except Exception:
            logger.exception("failed to attach temp object names; dropping temp citations")
            return [item for item in items if item.type != CitationType.TEMP]

    @staticmethod
    def _extract_message_text(message: str | dict | list | None) -> str:
        if isinstance(message, str):
            return message
        if isinstance(message, dict):
            msg = message.get("msg")
            if isinstance(msg, str):
                return msg
            return json.dumps(message, ensure_ascii=False)
        if message is None:
            return ""
        return json.dumps(message, ensure_ascii=False)

    def generate_session_title(self):
        target = getattr(self, "tenant_id", None)
        scope = tenant_execution_scope(target) if target is not None else nullcontext()
        with scope:
            self._generate_session_title_in_execution_scope()

    def _generate_session_title_in_execution_scope(self):
        port = ConversationPersistence(self.user_id) if getattr(self, "source", None) == "platform" else None
        scope = port.scope(self.chat_id, self.workflow_id, self.user_id) if port else nullcontext()
        with scope:
            session = MessageSessionDao.get_one(self.chat_id)
            if not session or session.is_delete:
                return
            if session.name:
                return

            input_message = ChatMessageDao.get_messages_by_chat_id(self.chat_id, ["question"], 1)
            if not input_message or not input_message[0].message:
                return
            question = input_message[0].message

        llm = LLMService.get_optional_chat_title_llm_sync(
            user_id=self.user_id,
            app_name="workflow_chat_title",
            tenant_id=self.tenant_id,
        )
        if llm is None:
            return
        title = generate_conversation_title_sync(question=question, llm=llm)
        updated = MessageSessionDao.update_session_name_sync(
            session.chat_id, title, only_if_default=True, tenant_id=session.tenant_id
        )
        if updated and self.new_session:
            self.new_session.name = title

    def on_node_start(self, data: NodeStartData):
        """node start event"""
        logger.debug("Workflow node start workflow_id={} node_id={}", self.workflow_id, data.node_id)
        self.send_chat_response(
            ChatResponse(
                message=data.dict(),
                category=WorkflowEventType.NodeRun.value,
                type="start",
                flow_id=self.workflow_id,
                chat_id=self.chat_id,
            )
        )

    def on_node_end(self, data: NodeEndData):
        """node end event"""
        logger.debug("Workflow node end workflow_id={} node_id={}", self.workflow_id, data.node_id)
        self.send_chat_response(
            ChatResponse(
                message=data.dict(),
                category=WorkflowEventType.NodeRun.value,
                type="end",
                flow_id=self.workflow_id,
                chat_id=self.chat_id,
            )
        )

    def on_user_input(self, data: UserInputData):
        """user input event"""
        chat_response = ChatResponse(
            message=data.dict(),
            category=WorkflowEventType.UserInput.value,
            type="over",
            flow_id=self.workflow_id,
            chat_id=self.chat_id,
        )
        msg_id = self.save_chat_message(chat_response)
        if msg_id:
            chat_response.message_id = msg_id
        self._remember_pending_input(chat_response)
        self.send_chat_response(chat_response)

    def on_guide_word(self, data: GuideWordData):
        """guide word event"""
        self.send_chat_response(
            ChatResponse(
                message=data.dict(),
                category=WorkflowEventType.GuideWord.value,
                type="over",
                flow_id=self.workflow_id,
                chat_id=self.chat_id,
            )
        )

    def on_guide_question(self, data: GuideQuestionData):
        """guide question event"""
        self.send_chat_response(
            ChatResponse(
                message=data.dict(),
                category=WorkflowEventType.GuideQuestion.value,
                type="over",
                flow_id=self.workflow_id,
                chat_id=self.chat_id,
            )
        )

    def on_output_msg(self, data: OutputMsgData):
        message = data.dict(exclude={"source_documents", "citation_registry_items"})
        if data.runtime_warnings:
            message["runtime_warnings"] = data.runtime_warnings
        chat_response = ChatResponse(
            message=message,
            category=WorkflowEventType.OutputMsg.value,
            extra="",
            type="over",
            flow_id=self.workflow_id,
            chat_id=self.chat_id,
            files=data.files,
            citations=data.citation_registry_items,
            citation_registry_items=data.citation_registry_items,
        )
        msg_id = self.save_chat_message(
            chat_response,
            source_documents=data.source_documents,
            citation_registry_items=data.citation_registry_items,
        )
        if msg_id:
            chat_response.message_id = msg_id
        self.send_chat_response(chat_response)

    def on_stream_msg(self, data: StreamMsgData):
        self.send_chat_response(
            ChatResponse(
                message=data.dict(),
                category=WorkflowEventType.StreamMsg.value,
                extra="",
                type="stream",
                flow_id=self.workflow_id,
                chat_id=self.chat_id,
            )
        )

    def on_stream_over(self, data: StreamMsgOverData):
        logger.debug("Workflow stream over workflow_id={} node_id={}", self.workflow_id, data.node_id)
        # Replaceminioright of privacysharePrefix bynginxShare  ugly solve
        minio_share = settings.get_minio_conf().sharepoint
        data.msg = data.msg.replace(f"http://{minio_share}", "")
        message = data.dict(exclude={"source_documents", "citation_registry_items"})
        if data.runtime_warnings:
            message["runtime_warnings"] = data.runtime_warnings
        chat_response = ChatResponse(
            message=message,
            category=WorkflowEventType.StreamMsg.value,
            extra="",
            type="end",
            flow_id=self.workflow_id,
            chat_id=self.chat_id,
            citations=data.citation_registry_items,
            citation_registry_items=data.citation_registry_items,
            files=data.files,
        )
        msg_id = self.save_chat_message(
            chat_response,
            source_documents=data.source_documents,
            citation_registry_items=data.citation_registry_items,
        )
        if msg_id:
            chat_response.message_id = msg_id
        self.send_chat_response(chat_response)

    def on_output_choose(self, data: OutputMsgChooseData):
        chat_response = ChatResponse(
            message=data.dict(exclude={"source_documents", "citation_registry_items"}),
            category=WorkflowEventType.OutputWithChoose.value,
            extra="",
            type="over",
            flow_id=self.workflow_id,
            chat_id=self.chat_id,
            files=data.files,
            citations=data.citation_registry_items,
            citation_registry_items=data.citation_registry_items,
        )
        msg_id = self.save_chat_message(
            chat_response,
            source_documents=data.source_documents,
            citation_registry_items=data.citation_registry_items,
        )
        if msg_id:
            chat_response.message_id = msg_id
        self._remember_pending_input(chat_response)
        self.send_chat_response(chat_response)

    def on_output_input(self, data: OutputMsgInputData):
        chat_response = ChatResponse(
            message=data.dict(exclude={"source_documents", "citation_registry_items"}),
            category=WorkflowEventType.OutputWithInput.value,
            extra="",
            type="over",
            flow_id=self.workflow_id,
            chat_id=self.chat_id,
            files=data.files,
            citations=data.citation_registry_items,
            citation_registry_items=data.citation_registry_items,
        )
        msg_id = self.save_chat_message(
            chat_response,
            source_documents=data.source_documents,
            citation_registry_items=data.citation_registry_items,
        )
        if msg_id:
            chat_response.message_id = msg_id
        self._remember_pending_input(chat_response)
        self.send_chat_response(chat_response)
