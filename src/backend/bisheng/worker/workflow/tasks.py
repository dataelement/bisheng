import time
from uuid import uuid4

from loguru import logger

from bisheng.api.services.workflow import WorkFlowService
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.base import BaseErrorCode, encode_workflow_error
from bisheng.common.schemas.telemetry.event_data_schema import ApplicationProcessEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.logger import trace_id_var
from bisheng.database.models.flow import FlowDao
from bisheng.dsh.domain.services import chat_credits
from bisheng.memory.domain.ports import SCENE_WORKFLOW
from bisheng.memory.domain.services.activity import MemoryActivity
from bisheng.memory.domain.services.app_switch import start_node_memory_enabled, workflow_memory_enabled_sync
from bisheng.memory.domain.services.gate import MemoryGate
from bisheng.open_api.domain.context import OpenApiExecutionSnapshot
from bisheng.open_api.domain.services.execution_context import restore_execution_context
from bisheng.permission.application.business_authorization import require_business_action
from bisheng.permission.application.identity import get_current_permission_actor
from bisheng.public_endpoints.domain.services.guest_policy import should_skip_public_workflow_use
from bisheng.tool.domain.services.mcp_turn import McpTurn, turn_scope
from bisheng.utils.exceptions import IgnoreException
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.main import bisheng_celery
from bisheng.worker.tenant_context import PermissionTaskTenantContextError, durable_workload_scope
from bisheng.worker.utils.stateful_worker import StatefulWorker
from bisheng.worker.workflow.redis_callback import RedisCallback
from bisheng.workflow.common.workflow import WorkflowStatus
from bisheng.workflow.graph.workflow import Workflow

# workflow execute stateful worker for assigning tasks to bound workers
workflow_stateful_worker = StatefulWorker(queue_prefix="workflow_celery", bound_nodes_prefix="workflow_bound_nodes:")
# Stores global workflow objects
_global_workflow: dict[str, Workflow] = {}


def _clear_workflow_obj(unique_id: str):
    """Clear Global Workflow Objects"""
    if unique_id in _global_workflow:
        del _global_workflow[unique_id]
        logger.debug(f"clear workflow object for unique_id: {unique_id}")
    else:
        logger.warning(f"workflow object not found for unique_id: {unique_id}")


def _judge_workflow_status(redis_callback: RedisCallback, workflow: Workflow):
    status = workflow.status()
    reason = workflow.reason()
    if workflow.status() in [WorkflowStatus.SUCCESS.value, WorkflowStatus.FAILED.value]:
        redis_callback.set_workflow_status(status, reason)
        _clear_workflow_obj(redis_callback.unique_id)
        return
    if workflow.status() == WorkflowStatus.INPUT.value:
        if getattr(workflow.graph_engine, "mcp_waits", None):
            from bisheng.workflow.graph.mcp_resume import save_checkpoint

            save_checkpoint(redis_callback, workflow)
            _global_workflow.pop(redis_callback.unique_id, None)
            return
        # If it is an input state, place the object in memory
        _global_workflow[redis_callback.unique_id] = workflow
        # redis_callback.save_workflow_object(workflow)
        redis_callback.set_workflow_status(status, reason)
        return
    logger.error(f"unexpected workflow status error: {status}")
    redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, f"workflow run failed, unexpected status: {status}")
    _clear_workflow_obj(redis_callback.unique_id)


def _memory_chat_id(chat_id: str, source: str, snapshot: OpenApiExecutionSnapshot | None = None) -> str:
    """The chat_id a run may use for memory, or "" when it may not use memory.

    Platform (logged-in) runs may. Open-API runs may only when they act as a platform
    user; other open-API and guest-link runs never do, even when they reuse a chat_id
    that a logged-in connection registered.
    """
    if source == "platform" or (snapshot is not None and snapshot.acts_as_platform_user):
        return chat_id
    return ""


def _online_memory_switch(workflow_id: str, chat_id: str) -> bool:
    """F132 R5: the workflow memory switch of the ONLINE version in the database.

    Read once per run at execution start, never from the graph the client sent.
    Runs without a session (evaluation, canvas debug, open API without a platform user) skip the lookup.
    A lookup failure counts as off and never fails the run.
    """
    if not chat_id:
        return False
    try:
        return workflow_memory_enabled_sync(workflow_id)
    except Exception:
        logger.exception("memory switch lookup failed workflow_id={}", workflow_id)
        return False


def _end_memory_turn(chat_id: str, memory_enabled: bool | None, user_id: int | None = None) -> None:
    """F132: the task yields (waiting for input, success, failure, error) -> one turn ends.

    Enabled turns mark the session for consolidation; turns with memory off move
    the watermark past them. Unregistered sessions are a no-op. Best effort.
    """
    if not chat_id or memory_enabled is None:
        # memory_enabled None: the run object was lost, the switch is unknown; leave
        # the session as it is so earlier enabled turns are still consolidated.
        return
    try:
        ctx = MemoryGate.resolve_sync(chat_id, SCENE_WORKFLOW, app_enabled=memory_enabled, actor_user_id=user_id)
        MemoryActivity.end_turn_sync(chat_id, None, ctx is not None)
    except Exception:
        logger.exception("memory end_turn failed chat_id={}", chat_id)


def _execute_workflow(
    unique_id: str,
    workflow_id: str,
    chat_id: str,
    user_id: int,
    source: str = "platform",
    memory_debug: bool = False,
    assistant_allow_public: bool = False,
    assistant_context_ids: dict[str, str] | None = None,
    snapshot: OpenApiExecutionSnapshot | None = None,
    mcp_turn: dict | None = None,
):
    # F022 INV-T18: resolve Flow.tenant_id once; reuse for both Workflow
    # node tenant threading and RedisCallback's sync workbench reads.
    workflow_info = FlowDao.get_flow_by_id(workflow_id)
    flow_tenant_id = getattr(workflow_info, "tenant_id", None)
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.worker.tenant_context import PermissionTaskTenantContextError

    if flow_tenant_id is None or flow_tenant_id != get_current_tenant_id():
        raise PermissionTaskTenantContextError("workflow tenant disagrees with persistent target")
    # F041: Flow creator (config author) — nodes filter knowledge-space retrieval
    # by this identity when the permission toggle is OFF (distinct from `user_id`,
    # the runtime user who triggered the run).
    flow_user_id = getattr(workflow_info, "user_id", None)
    redis_callback = RedisCallback(unique_id, workflow_id, chat_id, user_id, source=source, tenant_id=flow_tenant_id)
    memory_chat_id = _memory_chat_id(chat_id, source, snapshot)
    memory_enabled = _online_memory_switch(workflow_id, memory_chat_id)
    try:
        # update workflow status
        redis_callback.set_workflow_status(WorkflowStatus.RUNNING.value)
        # get workflow data
        workflow_data = redis_callback.get_workflow_data()
        if not workflow_data:
            raise Exception("workflow data not found maybe data is expired")
        if memory_debug and not chat_id and source == "platform":
            # canvas debug (R12, AC-109): the draft's own switch; read-only, no turn is ended
            memory_enabled = start_node_memory_enabled(workflow_data)

        # init workflow
        workflow_conf = settings.get_workflow_conf()
        workflow_name = workflow_info.name if workflow_info else workflow_id
        with chat_credits.billing_context(source_type="workflow", source_id=str(workflow_id)):
            workflow = Workflow(
                workflow_id,
                workflow_name,
                user_id,
                workflow_data,
                False,
                workflow_conf.max_steps,
                workflow_conf.timeout,
                redis_callback,
                tenant_id=flow_tenant_id,
                flow_user_id=flow_user_id,
                chat_id=chat_id or "",
                memory_enabled=memory_enabled,
                assistant_source_channel=("workflow_chat" if source == "platform" else "workflow_openapi")
                if chat_id
                else "workflow_debug"
                if memory_debug
                else "workflow_evaluation",
                assistant_context_id=unique_id if not chat_id else "",
                assistant_context_ids=assistant_context_ids if memory_debug and not chat_id else None,
                assistant_allow_public=assistant_allow_public,
            )
            redis_callback.workflow = workflow
            # A chat's callback key survives new runs. A Celery request id is
            # stable on redelivery but fresh on an independent invocation.
            delivery_id = getattr(getattr(execute_workflow, "request", None), "id", None)
            run_id = delivery_id if isinstance(delivery_id, str) and delivery_id else uuid4().hex
            workflow.graph_engine.graph_state._image_run_id = run_id
            if mcp_turn and source == "platform" and snapshot is None and (chat_id or memory_debug):
                workflow.mcp_version = str(workflow_info.update_time)
                workflow.mcp_turn = McpTurn(
                    mcp_turn["reference"],
                    chat_id or mcp_turn["chat_id"],
                    run_id,
                    not chat_id,
                    unique_id,
                    worker_key=mcp_turn.get("worker_key", ""),
                )
            with turn_scope(getattr(workflow, "mcp_turn", None)):
                _status, _reason = workflow.run()
        _judge_workflow_status(redis_callback, workflow)
    except IgnoreException as e:
        logger.warning(f"execute_workflow ignore error: {e}")
        redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, str(e))
        _clear_workflow_obj(redis_callback.unique_id)
    except BaseErrorCode as e:
        logger.warning(f"execute_workflow error code {e.code}: {e.message}")
        redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, encode_workflow_error(e))
        _clear_workflow_obj(redis_callback.unique_id)
    except Exception as e:
        logger.exception("execute_workflow error")
        redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, str(e)[:100])
        _clear_workflow_obj(redis_callback.unique_id)
    finally:
        _end_memory_turn(memory_chat_id, memory_enabled, user_id)


def _authorize_workflow_use(snapshot, user_id: int, workflow_id: str, chat_id: str) -> None:
    if snapshot is None:
        return
    if should_skip_public_workflow_use(
        channel=getattr(snapshot, "channel", None),
        chat_id=chat_id,
        workflow_id=workflow_id,
    ):
        return
    run_async_task(
        lambda: require_business_action(
            UserPayload(user_id=user_id, user_role=[], tenant_id=snapshot.tenant_id),
            resource_type="workflow",
            resource_id=workflow_id,
            action="visible",
            actor=get_current_permission_actor(),
        )
    )


def _log_workflow_telemetry(workflow_id: str, chat_id: str, user_id: int, start_time: float):
    """Record best-effort workflow telemetry without changing task outcome."""
    try:
        end_time = time.time()
        workflow_info = WorkFlowService.get_one_workflow_simple_info_sync(workflow_id)
        telemetry_service.log_event_sync(
            user_id=user_id,
            event_type=BaseTelemetryTypeEnum.APPLICATION_PROCESS,
            trace_id=trace_id_var.get(),
            event_data=ApplicationProcessEventData(
                app_id=workflow_id,
                app_name=workflow_info.name if workflow_info else workflow_id,
                app_type=ApplicationTypeEnum.WORKFLOW,
                chat_id=chat_id,
                start_time=int(start_time),
                end_time=int(end_time),
                process_time=int((end_time - start_time) * 1000),
            ),
        )
    except Exception:
        # Telemetry is opportunistic and must not reverse the workflow task outcome.
        logger.exception("failed to record workflow telemetry for workflow_id={}", workflow_id)


@bisheng_celery.task
def execute_workflow(
    unique_id: str,
    workflow_id: str,
    chat_id: str,
    user_id: int,
    source: str = "platform",
    execution_snapshot: dict | None = None,
    memory_debug: bool = False,
    assistant_context_ids: dict[str, str] | None = None,
    mcp_turn: dict | None = None,
):
    """Implementationworkflow"""
    trace_id_var.set(unique_id)
    start_time = time.time()
    try:
        with durable_workload_scope("workflow", workflow_id) as expected_tenant:
            with restore_execution_context(execution_snapshot) as snapshot:
                if get_current_tenant_id() != expected_tenant:
                    raise PermissionTaskTenantContextError("execution snapshot disagrees with workflow target")
                # Guest runs skip `use` only when session.flow_id matches this workflow.
                _authorize_workflow_use(snapshot, user_id, workflow_id, chat_id)
                _execute_workflow(
                    unique_id,
                    workflow_id,
                    chat_id,
                    user_id,
                    source,
                    memory_debug,
                    assistant_allow_public=getattr(snapshot, "channel", None) == "public_v3",
                    assistant_context_ids=assistant_context_ids,
                    snapshot=snapshot,
                    **({"mcp_turn": mcp_turn} if mcp_turn else {}),
                )
    finally:
        _log_workflow_telemetry(workflow_id, chat_id, user_id, start_time)


def _continue_workflow(
    unique_id: str,
    workflow_id: str,
    chat_id: str,
    user_id: int,
    source: str = "platform",
    snapshot: OpenApiExecutionSnapshot | None = None,
):
    """Resumeworkflow"""
    redis_callback = RedisCallback(unique_id, workflow_id, chat_id, user_id, source=source)
    memory_chat_id = _memory_chat_id(chat_id, source, snapshot)
    memory_enabled = None
    try:
        workflow = _global_workflow.get(redis_callback.unique_id, None)
        if not workflow:
            raise Exception("workflow object not found maybe data is expired")
        if workflow.tenant_id != get_current_tenant_id() or workflow.workflow_id != workflow_id:
            raise PermissionTaskTenantContextError("cached workflow target mismatch")
        # a resumed run keeps the switch read at its start (R5)
        memory_enabled = bool(getattr(workflow.graph_engine.graph_state, "memory_enabled", False))
        if workflow.status() not in [WorkflowStatus.INPUT.value, WorkflowStatus.INPUT_OVER.value]:
            raise Exception(f"workflow status is {workflow.status()} not INPUT")
        user_input = redis_callback.get_user_input()
        if not user_input:
            raise IgnoreException("workflow continue not found user input")
        redis_callback.set_workflow_status(WorkflowStatus.RUNNING.value)
        with (
            chat_credits.billing_context(source_type="workflow", source_id=str(workflow_id)),
            turn_scope(getattr(workflow, "mcp_turn", None)),
        ):
            _status, _reason = workflow.run(user_input)
        _judge_workflow_status(redis_callback, workflow)
    except IgnoreException as e:
        logger.warning(f"continue_workflow ignore error: {e}")
        redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, str(e))
        _clear_workflow_obj(redis_callback.unique_id)
    except BaseErrorCode as e:
        logger.warning(f"continue_workflow error code {e.code}: {e.message}")
        redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, encode_workflow_error(e))
        _clear_workflow_obj(redis_callback.unique_id)
    except Exception as e:
        logger.exception("continue_workflow error")
        redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, str(e)[:100])
        _clear_workflow_obj(redis_callback.unique_id)
    finally:
        _end_memory_turn(memory_chat_id, memory_enabled, user_id)


@bisheng_celery.task
def continue_workflow(
    unique_id: str,
    workflow_id: str,
    chat_id: str,
    user_id: int,
    source: str = "platform",
    execution_snapshot: dict | None = None,
):
    """Resumeworkflow"""
    trace_id_var.set(unique_id)
    start_time = time.time()
    try:
        with durable_workload_scope("workflow", workflow_id) as expected_tenant:
            with restore_execution_context(execution_snapshot) as snapshot:
                if get_current_tenant_id() != expected_tenant:
                    raise PermissionTaskTenantContextError("execution snapshot disagrees with workflow target")
                _authorize_workflow_use(snapshot, user_id, workflow_id, chat_id)
                _continue_workflow(unique_id, workflow_id, chat_id, user_id, source, snapshot=snapshot)
    finally:
        _log_workflow_telemetry(workflow_id, chat_id, user_id, start_time)


@bisheng_celery.task
def resume_mcp_workflow(unique_id: str, workflow_id: str, batch: str):
    """Continue an internal interrupt, never an ordinary user input node."""
    from bisheng.common.errcode.tool import McpOAuthError
    from bisheng.workflow.graph.mcp_resume import _batch_id, recover

    with durable_workload_scope("workflow", workflow_id) as tenant:
        callback = RedisCallback(unique_id, workflow_id, "", None, tenant_id=tenant)
        if _batch_id(callback.get_workflow_status()) != batch:
            return
        try:
            with chat_credits.billing_context(source_type="workflow", source_id=str(workflow_id)):
                workflow = recover(callback, batch)
            if workflow is not None:
                _judge_workflow_status(callback, workflow)
                _end_memory_turn(callback.chat_id, workflow.graph_engine.graph_state.memory_enabled, callback.user_id)
        except Exception:
            logger.warning("MCP workflow resume rejected for {}", unique_id)
            status = callback.get_workflow_status()
            if _batch_id(status) == batch or (
                callback.workflow and status and status["status"] == WorkflowStatus.RUNNING.value
            ):
                callback.set_workflow_status(WorkflowStatus.FAILED.value, encode_workflow_error(McpOAuthError("stale")))


@bisheng_celery.task
def stop_workflow(unique_id: str, workflow_id: str, chat_id: str, user_id: int):
    """Stopworkflow"""
    trace_id_var.set(unique_id)

    with durable_workload_scope("workflow", workflow_id):
        redis_callback = RedisCallback(unique_id, workflow_id, chat_id, user_id)
        if unique_id not in _global_workflow:
            redis_callback.set_workflow_status(WorkflowStatus.FAILED.value, "workflow stop by user")
            logger.warning("stop_workflow called but workflow not found in global cache")
            return
        workflow = _global_workflow[unique_id]
        if workflow.tenant_id != get_current_tenant_id() or workflow.workflow_id != workflow_id:
            raise PermissionTaskTenantContextError("cached workflow target mismatch")
        workflow.stop()

        while workflow.status() == WorkflowStatus.RUNNING.value:
            time.sleep(0.3)
        status, reason = workflow.status(), workflow.reason()
        if status != WorkflowStatus.FAILED.value:
            status = WorkflowStatus.FAILED.value
            reason = "workflow stop by user"
            redis_callback.set_workflow_status(status, reason)
        _clear_workflow_obj(unique_id)
        logger.info(f"workflow stop by user {user_id}")
