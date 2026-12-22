import asyncio
import json
import time
from collections.abc import Callable, Mapping
from copy import copy
from dataclasses import dataclass
from queue import Queue
from types import MappingProxyType

from fastapi import Request, WebSocket
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from loguru import logger

from bisheng.api.services.assistant_agent import AssistantAgent
from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.v1.callback import AsyncGptsDebugCallbackHandler
from bisheng.api.v1.schemas import ChatMessage, ChatResponse
from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
from bisheng.citation.domain.services.citation_prompt_helper import (
    save_message_citations,
    select_registry_items_for_persistence,
    strip_unregistered_citation_markers,
)
from bisheng.common.chat.types import WorkType
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.assistant import AssistantDeletedError, AssistantNotOnlineError, AssistantOtherError
from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError
from bisheng.common.errcode.workstation import DepartmentDailyChatConcurrentLimitError
from bisheng.common.schemas.telemetry.event_data_schema import ApplicationProcessEventData, NewMessageSessionEventData
from bisheng.common.services import telemetry_service
from bisheng.common.utils.title_generator import generate_conversation_title_async
from bisheng.core.logger import trace_id_var
from bisheng.database.models.assistant import AssistantDao, AssistantStatus
from bisheng.database.models.flow import FlowType
from bisheng.database.models.message import ChatMessage as ChatMessageModel
from bisheng.database.models.message import ChatMessageDao
from bisheng.database.models.session import MessageSession, MessageSessionDao
from bisheng.llm.domain import LLMService
from bisheng.utils import get_request_ip
from bisheng_langchain.gpts.message_types import LiberalToolMessage


@dataclass(frozen=True, slots=True)
class ChatMessageExecution:
    operator: UserPayload
    execution_snapshot: Mapping[str, object]
    session_subject: object | None = None

    def __post_init__(self):
        object.__setattr__(self, "execution_snapshot", MappingProxyType(dict(self.execution_snapshot)))


class ChatClient:
    # F132: set by ChatManager.dispatch_client for logged-in connections only.
    memory_register = None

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
        self.request = request
        self.client_key = client_key
        self.client_id = client_id
        self.chat_id = chat_id
        self.user_id = user_id
        self.login_user = login_user
        self.work_type = work_type
        self.websocket = websocket
        self.kwargs = kwargs
        self.session_subject = kwargs.get("session_subject")

        # Business Custom Parameters
        self.db_assistant = None
        self.gpts_agent: AssistantAgent | None = None
        self.gpts_async_callback = None
        self.chat_history = []
        self.new_session = None
        # Incoming when talking to the model Full Historical Dialogue Round Count
        self.latest_history_num = 10
        # Each connection owns the generation tasks that its stop request settles.
        self.message_tasks: set[asyncio.Task] = set()
        self.finalizing_tasks: set[asyncio.Task] = set()
        self.background_tasks: set[asyncio.Task] = set()
        # Department concurrency lease held by this connection (execution lease
        # only — a page lease belongs to the browser tab and is never stored).
        self.execution_lease = None
        self.execution_renew_task = None
        # A queue of streaming outputs to accept the content of the streaming output, processing newquestionEmpty at all times
        self.stream_queue = Queue()

    async def close(self):
        pass

    async def send_message(self, message: str):
        await self.websocket.send_text(message)

    async def send_json(self, message: ChatMessage):
        await self.websocket.send_json(message.dict())

    async def handle_message(self, message: dict[any, any], *, execution_context: ChatMessageExecution | None = None):
        logger.info(f"client_id={self.client_key} handle_message start, message: {message}")
        if self.work_type == WorkType.GPTS:
            if message.get("action") == "stop":
                await self.stop_handle_message(message)
                return
            worker = self
            if execution_context is not None:
                # Identity-bound agents/callbacks belong to this message, never the shared connection.
                worker = copy(self)
                worker.login_user = execution_context.operator
                worker.user_id = execution_context.operator.user_id
                worker.kwargs = {**self.kwargs, "execution_snapshot": execution_context.execution_snapshot}
                worker.session_subject = execution_context.session_subject
                worker.gpts_agent = None
                worker.gpts_async_callback = None
                worker.db_assistant = None
            task = asyncio.create_task(worker.wrapper_task(worker.handle_gpts_message, message))
            self.message_tasks.add(task)
            task.add_done_callback(self.message_tasks.discard)
            task.add_done_callback(self.finalizing_tasks.discard)
            # Enter the generation's cancellation handler before accepting a stop.
            await asyncio.sleep(0)

    async def wrapper_task(self, fn: Callable, *args, **kwargs):
        start_time = time.time()
        try:
            # Execute Handling Functions
            await fn(*args, **kwargs)
        except Exception:
            logger.exception("handle message error")
        finally:
            end_time = time.time()
            await telemetry_service.log_event(
                user_id=self.user_id,
                event_type=BaseTelemetryTypeEnum.APPLICATION_PROCESS,
                trace_id=trace_id_var.get(),
                event_data=ApplicationProcessEventData(
                    app_id=self.client_id,
                    app_name=self.db_assistant.name if self.db_assistant else "",
                    app_type=ApplicationTypeEnum.ASSISTANT,
                    chat_id=self.chat_id,
                    start_time=int(start_time),
                    end_time=int(end_time),
                    process_time=int((end_time - start_time) * 1000),
                ),
            )

    def _conversation_scope(self):
        from contextlib import nullcontext

        port = getattr(self, "kwargs", {}).get("conversation_persistence")
        return port.scope(self.chat_id, self.client_id, self.user_id) if port and self.chat_id else nullcontext()

    async def add_message(self, msg_type: str, message: str, category: str, remark: str = "", files=None):
        with self._conversation_scope():
            return await self._add_message_in_scope(msg_type, message, category, remark, files)

    async def _add_message_in_scope(self, msg_type, message, category, remark, files=None):
        if not self.chat_id:
            self.chat_history.append({"category": category, "message": message, "remark": remark, "files": files or []})
            return None
        row = ChatMessageModel(
            is_bot=0 if msg_type == "human" else 1,
            source=0,
            message=message,
            category=category,
            type=msg_type,
            extra=json.dumps({"client_key": self.client_key, **self._runtime_notices(category)}, ensure_ascii=False),
            flow_id=self.client_id,
            chat_id=self.chat_id,
            user_id=self.user_id,
            remark=remark,
            files=json.dumps(files or [], ensure_ascii=False),
        )
        template = None
        if not self.chat_history:
            template = MessageSession(
                chat_id=self.chat_id,
                flow_id=self.client_id,
                flow_name=self.db_assistant.name,
                flow_type=FlowType.ASSISTANT.value,
                user_id=self.user_id,
            )
            if self.session_subject is not None:
                template = self.session_subject.stamp(template)
        port = getattr(self, "kwargs", {}).get("conversation_persistence")
        if port is not None:
            msg, created = port.save(row, template)
        else:
            # Independent credential channels retain their existing subject handling.
            msg = ChatMessageDao.insert_one(row)
            created = MessageSessionDao.insert_one(template) if template is not None else None
        self.chat_history.append({"category": category, "message": message, "remark": remark})
        if created is not None:
            self.new_session = created
            await telemetry_service.log_event(
                user_id=self.user_id,
                event_type=BaseTelemetryTypeEnum.NEW_MESSAGE_SESSION,
                trace_id=trace_id_var.get(),
                event_data=NewMessageSessionEventData(
                    session_id=self.chat_id,
                    app_id=self.client_id,
                    source="platform",
                    app_name=self.db_assistant.name,
                    app_type=ApplicationTypeEnum.ASSISTANT,
                ),
            )
            AuditLogService.create_chat_assistant(
                self.login_user, get_request_ip(self.request), self.client_id, self.db_assistant
            )
        return msg

    async def send_response(
        self,
        category: str,
        msg_type: str,
        message: str,
        intermediate_steps: str = "",
        message_id: int | None = None,
        citation_registry_items: list[CitationRegistryItemSchema] | None = None,
        citations: list[CitationRegistryItemSchema] | None = None,
        files: list[dict] | None = None,
    ):
        is_bot = 0 if msg_type == "human" else 1
        if citations is None:
            citations = citation_registry_items
        await self.send_json(
            ChatResponse(
                message_id=message_id,
                category=category,
                type=msg_type,
                is_bot=is_bot,
                message=message,
                user_id=self.user_id,
                flow_id=self.client_id,
                chat_id=self.chat_id,
                extra=json.dumps(
                    {"client_key": self.client_key, **self._runtime_notices(category)}, ensure_ascii=False
                ),
                intermediate_steps=intermediate_steps,
                citations=citations,
                citation_registry_items=citation_registry_items,
                files=files or [],
            )
        )

    def _runtime_notices(self, category):
        if category != "answer":
            return {}
        warnings = getattr(getattr(self, "gpts_agent", None), "runtime_warnings", [])
        return {"answer_format": "text", **({"runtime_warnings": warnings} if warnings else {})}

    async def init_gpts_agent(self):
        await AssistantAgent.authorize_chat_target(
            self.login_user,
            self.client_id,
            self.chat_id,
            self.session_subject,
            original_assistant_id=self.client_id,
        )
        if self.chat_id and self.memory_register is not None:
            # F132: logged-in connections register the session whenever the chat id is
            # set or switched; the callable comes from the endpoint, never from here.
            try:
                await self.memory_register(self.chat_id)
            except Exception:
                logger.exception("memory session registration failed")
        if self.gpts_agent is not None:
            await self.gpts_agent.refresh_knowledge_authorization(self.gpts_async_callback)
            return
        await self.init_chat_history()
        await self.init_gpts_callback()
        try:
            # Processing Intelligent Assistant Business
            if self.chat_id and self.gpts_agent is None:
                # Conversation businessagentFixed generation from database data,Don't change every time
                assistant = AssistantDao.get_one_assistant(self.client_id)
                if not assistant:
                    raise AssistantDeletedError()
                    # Under JudgmentagentOnline or not
                if assistant.status != AssistantStatus.ONLINE.value:
                    raise AssistantNotOnlineError()
            elif not self.chat_id:
                # The debug interface is regenerated without testing
                assistant = AssistantDao.get_one_assistant(self.client_id)
                if not assistant:
                    raise AssistantDeletedError()

            # await self.websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason=str(e))
            # raise IgnoreException(f'get assistant info error: {str(e)}')

            if self.chat_id and self.gpts_agent is None:
                # Conversation businessagentFixed generation from database data,Don't change every time
                candidate_agent = AssistantAgent(
                    assistant, self.chat_id, invoke_user_id=self.user_id, login_user=self.login_user
                )
                # F132: only connections whose endpoint injected memory_register are logged in.
                candidate_agent.memory_allowed = self.memory_register is not None
                await candidate_agent.init_assistant(self.gpts_async_callback)
                self.gpts_agent = candidate_agent
                self.db_assistant = assistant
            elif not self.chat_id:
                # The debugging interface is regenerated every time
                candidate_agent = AssistantAgent(
                    assistant, self.chat_id, invoke_user_id=self.user_id, login_user=self.login_user
                )
                # F132 AC-109: a logged-in debug run reads the debugger's own memory
                candidate_agent.memory_debug = self.memory_register is not None
                await candidate_agent.init_assistant(self.gpts_async_callback)
                self.gpts_agent = candidate_agent
                self.db_assistant = assistant

        except BaseErrorCode as e:
            logger.exception("get assistant info error")
            raise e
        except Exception as e:
            logger.exception("get assistant info error")
            raise AssistantOtherError(exception=e)

    async def init_chat_history(self):
        with self._conversation_scope():
            await self._init_chat_history_in_scope()

    async def _init_chat_history_in_scope(self):
        # Initialization history, not empty or no reinitialization
        if len(self.chat_history) > 0:
            return
        # Load Historical Sessions from Database
        if self.chat_id:
            res = []
            before = None
            complete_rounds, awaiting_question = 0, False
            # Tool-rich rounds may occupy more than an entire page of rows.
            while complete_rounds < self.latest_history_num:
                page = ChatMessageDao.get_messages_by_chat_id(
                    self.chat_id,
                    ["question", "answer", "tool_call", "tool_result"],
                    max(40, self.latest_history_num * 4),
                    **({"before": before} if before is not None else {}),
                )
                if not page:
                    break
                for row in page:
                    res.append(row)
                    if row.category == "answer" and row.remark != "break_answer":
                        awaiting_question = True
                    elif row.category == "question" and awaiting_question:
                        complete_rounds += 1
                        awaiting_question = False
                        if complete_rounds >= self.latest_history_num:
                            break
                before = page[-1]
                if len(page) < max(40, self.latest_history_num * 4):
                    break
            res.reverse()
            for one in res:
                self.chat_history.append({"message": one.message, "category": one.category, "remark": one.remark})

    @staticmethod
    def turn_messages(result: list) -> list:
        """The messages the agent added this turn, without the final answer: everything after the question.

        Slicing by the history length is wrong once run() trims the inputs.
        """
        start = max((i for i, one in enumerate(result) if isinstance(one, HumanMessage)), default=-1) + 1
        return result[start:-1]

    @staticmethod
    def drop_unpaired_tool_messages(messages: list[BaseMessage]) -> list[BaseMessage]:
        """Keep tool calls and tool results only where they pair up by tool_call_id.

        Model APIs (e.g. DeepSeek) reject a tool result without its tool_calls message, and tool_calls without results.
        """
        from bisheng.llm.domain.message_history import paired_tool_messages

        return paired_tool_messages(messages)

    async def get_latest_history(self) -> list[BaseMessage]:
        # Invalid historical messages need to be culled and only complete Q&A sessions are included
        tmp = []
        find_i = 0
        is_answer = True
        # Get from Chat History
        for i in range(len(self.chat_history) - 1, -1, -1):
            one_item = self.chat_history[i]
            if find_i >= self.latest_history_num:
                break
            # Answers without interruptions
            if one_item["category"] == "answer" and one_item.get("remark") != "break_answer" and is_answer:
                tmp.insert(0, AIMessage(content=one_item["message"]))
                is_answer = False
            elif one_item["category"] == "question" and not is_answer:
                tmp.insert(0, HumanMessage(content=json.loads(one_item["message"])["input"]))
                is_answer = True
                find_i += 1
            elif one_item["category"] == "tool_call":
                tmp.insert(0, AIMessage(**json.loads(one_item["message"])))
            elif one_item["category"] == "tool_result":
                tmp.insert(0, LiberalToolMessage(**json.loads(one_item["message"])))

        return self.drop_unpaired_tool_messages(tmp)

    async def init_gpts_callback(self):
        if self.gpts_async_callback is not None:
            return
        async_callbacks = [
            AsyncGptsDebugCallbackHandler(
                **{
                    "websocket": self.websocket,
                    "flow_id": self.client_id,
                    "chat_id": self.chat_id,
                    "user_id": self.user_id,
                    "stream_queue": self.stream_queue,
                }
            )
        ]
        self.gpts_async_callback = async_callbacks

    async def stop_handle_message(self, message: dict[any, any]):
        tasks = tuple(task for task in self.message_tasks if not task.done())
        for task in tasks:
            if task not in self.finalizing_tasks:
                task.cancel()
        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    logger.opt(exception=result).error("Assistant stop finalization failed for {}", self.client_key)

    async def save_stopped_response(self):
        # Write streaming output to database
        answer = ""
        reasoning_answer = ""
        while not self.stream_queue.empty():
            msg = self.stream_queue.get()
            if msg.get("type") == "answer":
                answer += msg.get("content", "")
            elif msg.get("type") == "reasoning":
                reasoning_answer += msg.get("content", "")

        # If there is streaming output, record the streaming output to the database
        if reasoning_answer:
            res = await self.add_message("bot", reasoning_answer, "reasoning_answer", "break_answer")
            await self.send_response("reasoning_answer", "end", "", message_id=res.id if res else None)
        # An empty answer carries the terminal marker when stopped before the first token.
        res = await self.add_message("bot", answer, "answer", "break_answer")
        await self.notify_answer_persisted(res.id if res else None, interrupted=True)
        await self.send_response("answer", "end", "", message_id=res.id if res else None)

    async def notify_answer_persisted(self, message_id, interrupted: bool) -> None:
        """Tell the agent the turn's answer row exists (or that the turn ended without one)."""
        hook = getattr(self.gpts_agent, "after_answer_persisted", None) if self.gpts_agent else None
        if hook is None:
            return
        try:
            await hook(message_id, interrupted)
        except Exception:
            logger.exception("after_answer_persisted failed")

    async def clear_stream_queue(self):
        while not self.stream_queue.empty():
            self.stream_queue.get()

    async def handle_gpts_message(self, message: dict[any, any]):
        if not message:
            return
        logger.debug(f"receive client message, client_key: {self.client_key} message: {message}")
        question_saved = False
        try:
            # Start each round with its own stream buffer, including immediate stops.
            await self.clear_stream_queue()
            inputs = message.get("inputs", {})
            input_msg = inputs.get("input")
            if not input_msg:
                # Session needs to be switched
                logger.debug(f"need switch agent, client_key: {self.client_key} inputs: {inputs}")
                target = inputs.get("data") or {}
                target_id, target_chat_id = target.get("id"), target.get("chatId")
                await AssistantAgent.authorize_chat_target(
                    self.login_user,
                    target_id,
                    target_chat_id,
                    self.session_subject,
                    original_assistant_id=self.client_id,
                )
                self.client_id = target_id
                self.chat_id = target_chat_id
                self.gpts_agent = None
                self.gpts_async_callback = None
                self.chat_history = []
                await self.init_gpts_agent()
                return

            # Local import: ``clients/__init__`` pulls in WorkflowClient, which
            # imports this package's siblings — a module-level import here makes
            # ``chat_session.application.chat`` circular.
            from bisheng.chat_session.application.chat.clients.base import ensure_client_execution_lease

            # Department concurrency: a page lease is only re-asserted; without
            # one this connection takes its own execution lease on first
            # execution and keeps it until the socket closes.
            flow_outcome = await ensure_client_execution_lease(self)
            if flow_outcome == "rejected":
                # The existing ``except BaseErrorCode`` below turns this into the
                # standard error frame with status_code 12045.
                raise DepartmentDailyChatConcurrentLimitError()

            # Inisialisasiagent
            await self.init_gpts_agent()
            self.gpts_agent.configure_runtime(
                subject=self.session_subject,
                source_channel=getattr(getattr(self.websocket, "state", None), "assistant_source_channel", None),
                external_subject_key=getattr(
                    getattr(self.websocket, "state", None), "assistant_external_subject_key", ""
                ),
                context_id=inputs.get("context_id"),
                input_files=inputs.get("files") or [],
            )

            # Write user issue to database
            if inputs.get("files"):
                inputs["files"] = await self.gpts_agent.validate_input_files()
            question_saved = True
            await self.add_message(
                "human", json.dumps(inputs, ensure_ascii=False), "question", files=inputs.get("files") or []
            )
            await self.send_response("processing", "begin", "")

            # Get callback history
            chat_history = await self.get_latest_history()
            self.gpts_agent.reset_citation_registry_items()
            # RecallagentGet Results
            result = await self.gpts_agent.run(input_msg, chat_history, self.gpts_async_callback)
            # Providers may catch cancellation while completing their own cleanup.
            if asyncio.current_task().cancelling():
                raise asyncio.CancelledError
            self.finalizing_tasks.add(asyncio.current_task())
            logger.debug(f"gpts agent {self.client_key} result: {result}")
            answer = result[-1].content

            # Record contains
            new_history = self.turn_messages(result)
            for one in new_history:
                if isinstance(one, AIMessage):
                    _ = await self.add_message("bot", one.model_dump_json(), "tool_call")
                elif isinstance(one, LiberalToolMessage) or isinstance(one, ToolMessage):
                    _ = await self.add_message("bot", one.model_dump_json(), "tool_result")
                else:
                    logger.warning("unexpected message type")

            answer_end_type = "end"
            # If it's streaming,llmthen useend_coverEnd, Overwrite previous streamed output
            if getattr(self.gpts_agent.llm, "streaming", False):
                answer_end_type = "end_cover"

            # Get from Queuereasoning content
            reasoning_content = ""
            while not self.stream_queue.empty():
                msg = self.stream_queue.get()
                if msg.get("type") == "reasoning":
                    reasoning_content += msg.get("content")

            citation_items = select_registry_items_for_persistence(
                self.gpts_agent.collect_citation_registry_items(),
                answer,
            )
            # A marker the registry cannot back must not reach storage: it would
            # render as a footnote whose detail lookup 404s, reading as a system
            # failure rather than the model having invented the id.
            answer = strip_unregistered_citation_markers(answer, citation_items)

            res = await self.add_message("bot", reasoning_content, "reasoning_answer")
            res = await self.add_message("bot", answer, "answer", files=self.gpts_agent.runtime_files)
            with self._conversation_scope():
                if res:
                    await save_message_citations(
                        message_id=res.id,
                        items=citation_items,
                        chat_id=self.chat_id,
                        flow_id=self.client_id,
                    )
                else:
                    await save_message_citations(
                        message_id=None,
                        items=citation_items,
                        chat_id=self.chat_id,
                        flow_id=self.client_id,
                    )
            await self.notify_answer_persisted(res.id if res else None, interrupted=False)
            await self.send_response("answer", "start", "")
            await self.send_response(
                "answer",
                answer_end_type,
                answer,
                message_id=res.id if res else None,
                citation_registry_items=citation_items,
                citations=citation_items,
                files=self.gpts_agent.runtime_files,
            )
            logger.info(f"gptsAgentOver assistant_id:{self.client_id} chat_id:{self.chat_id} question:{input_msg}")
            logger.info(f"gptsAgentOver assistant_id:{self.client_id} chat_id:{self.chat_id} answer:{answer}")

            title_task = asyncio.create_task(self.generate_session_title(input_msg))
            self.background_tasks.add(title_task)
            title_task.add_done_callback(self.background_tasks.discard)

        except asyncio.CancelledError:
            self.finalizing_tasks.add(asyncio.current_task())
            if question_saved:
                try:
                    await self.save_stopped_response()
                except Exception as exc:
                    logger.exception("Failed to save stopped assistant response")
                    await AssistantOtherError(exception=exc).websocket_close_message(
                        websocket=self.websocket, close_ws=False
                    )
            raise
        except BaseErrorCode as e:
            logger.exception("handle gpts message error: ")
            if isinstance(e, KnowledgeOperationPlanConflictError):
                self.gpts_agent = None
                self.db_assistant = None
                self.gpts_async_callback = None
            if question_saved:
                await self.notify_answer_persisted(None, interrupted=False)
            await self.send_response("system", "start", "")
            await e.websocket_close_message(websocket=self.websocket, close_ws=False)
        except Exception as e:
            e = AssistantOtherError(exception=e)
            logger.exception("handle gpts message error: ")
            if question_saved:
                await self.notify_answer_persisted(None, interrupted=False)
            await self.send_response("system", "start", "")
            await e.websocket_close_message(websocket=self.websocket, close_ws=False)
        finally:
            self.finalizing_tasks.add(asyncio.current_task())
            await self.send_response("processing", "close", "")

    async def generate_session_title(self, question: str):
        if not self.new_session:
            return
        if self.new_session.name:
            return
        llm = await LLMService.get_optional_chat_title_llm(user_id=self.user_id, app_name="assistant_chat_title")
        if llm is None:
            return
        title = await generate_conversation_title_async(question=question, llm=llm)
        updated = await MessageSessionDao.update_session_name(
            self.new_session.chat_id, title, only_if_default=True, tenant_id=self.new_session.tenant_id
        )
        if updated:
            self.new_session.name = title
