"""Durable, short-lived personal MCP interrupts for interactive workflows only."""

import asyncio
import json
from collections import defaultdict
from dataclasses import asdict
from uuid import uuid4

from langchain_core.messages import messages_from_dict, messages_to_dict
from langgraph.types import Command, Interrupt

from bisheng.common.errcode.tool import McpOAuthError
from bisheng.core.config.secret_crypto import decrypt_token, encrypt_token
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.llm.domain.services.privacy_settings import pin_workflow, privacy_turn
from bisheng.tool.domain.services.mcp_turn import McpTurn
from bisheng.workflow.common.workflow import WorkflowStatus

TTL = 900


def dump_graph(engine):
    """TempState is a boolean. The actual outputs reside in the variable pool."""
    saved = engine.graph.checkpointer.get_tuple(engine.graph_config)
    writes = defaultdict(list)
    for task, channel, value in saved.pending_writes:
        if channel == "__interrupt__":
            value = [{"id": item.id, "value": item.value} for item in value]
        writes[task].append([channel, value])
    state = engine.graph_state
    history = state.history_memory
    chat_histories = {
        name: {
            "messages": messages_to_dict(node._chat_history_messages),
            "batches": {key: messages_to_dict(items) for key, items in node._batch_chat_histories.items()},
        }
        for name, node in engine.nodes_map.items()
        if hasattr(node, "_batch_chat_histories")
    }
    return {
        "checkpoint": saved.checkpoint,
        "metadata": saved.metadata,
        "writes": writes,
        "files": state._file_outputs,
        "image_run_id": state._image_run_id,
        "agents": chat_histories,
        "pool": state.variables_pool,
        "steps": {name: node.current_step for name, node in engine.nodes_map.items()},
        "messages": messages_to_dict(history.chat_memory.messages) if history else [],
        "interrupts": {key: item.id for key, item in engine.mcp_waits.items()},
    }


def restore_graph(engine, saved, answers):
    """Rebuild the last superstep, including writes of already completed siblings."""
    if set(engine.nodes_map) != set(saved["steps"]) or set(answers) != set(saved["interrupts"]):
        raise ValueError("Invalid workflow checkpoint")
    saver = engine.graph.checkpointer
    cp = saved["checkpoint"]
    responses = {}
    config = saver.put(
        {"configurable": {"thread_id": "1", "checkpoint_ns": ""}}, cp, saved["metadata"], cp["channel_versions"]
    )
    for task, writes in saved["writes"].items():
        restored = []
        for channel, value in writes:
            if channel == "__interrupt__":
                value = [Interrupt(**item) for item in value]
                for item in value:
                    marker = item.value
                    operations = marker.get("mcp_operations", [marker["mcp_operation"]])
                    if any(saved["interrupts"].get(op) != item.id for op in operations):
                        raise ValueError("Invalid pending task")
                    responses[item.id] = (
                        {op: answers[op] for op in operations} if marker.get("assistant") else answers[operations[0]]
                    )
                    engine.nodes_map[marker["node"]]._mcp_resume = marker
            restored.append((channel, value))
        saver.put_writes(config, restored, task)
    for name, step in saved["steps"].items():
        engine.nodes_map[name].current_step = step
    state = engine.graph_state
    state.variables_pool = saved["pool"]
    state._file_outputs = {name: tuple(data) for name, data in saved["files"].items()}
    state._image_run_id = saved["image_run_id"]
    for name, previous in saved["agents"].items():
        node = engine.nodes_map[name]
        node._chat_history_messages = messages_from_dict(previous["messages"])
        node._batch_chat_histories = {key: messages_from_dict(items) for key, items in previous["batches"].items()}
    if saved["messages"]:
        state.history_memory.chat_memory.messages = messages_from_dict(saved["messages"])
    engine._run(Command(resume=responses))


def _key(batch):
    return f"mcp:checkpoint:{get_current_tenant_id()}:{batch}"


def save_checkpoint(callback, workflow):
    engine = workflow.graph_engine
    state = engine.graph_state
    batch = uuid4().hex
    snapshot = {
        "batch": batch,
        "turn": asdict(workflow.mcp_turn),
        "graph": dump_graph(engine),
        "version": workflow.mcp_version,
        "current_time": workflow.current_time,
        "params": {
            "workflow_id": workflow.workflow_id,
            "workflow_name": engine.workflow_name,
            "user_id": workflow.user_id,
            "tenant_id": workflow.tenant_id,
            "flow_user_id": workflow.flow_user_id,
            "workflow_data": engine.workflow_data,
            "max_steps": engine.max_steps,
            "timeout": workflow.timeout,
            "chat_id": state.chat_id,
            "memory_enabled": state.memory_enabled,
            "assistant_source_channel": state.assistant_source_channel,
            "assistant_context_id": state.assistant_context_id,
            "assistant_context_ids": state.assistant_context_ids,
        },
    }
    # JSON data only. Never pickle tools, callbacks, connections or the Python graph.
    raw = encrypt_token(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
    callback.redis_client.connection.set(_key(batch), raw, ex=TTL)
    callback.set_workflow_status(WorkflowStatus.RUNNING.value, "mcp:" + batch)


def _batch_id(status):
    if status and status["status"] == WorkflowStatus.RUNNING.value:
        reason = status.get("reason") or ""
        if reason.startswith("mcp:"):
            return reason[4:]
    return None


def _unpack(raw, batch, workflow_id, unique_id):
    saved = json.loads(decrypt_token(raw)) if raw else None
    if (
        not saved
        or saved["batch"] != batch
        or saved["params"]["workflow_id"] != workflow_id
        or saved["params"]["tenant_id"] != get_current_tenant_id()
        or saved["turn"]["workflow"] != unique_id
    ):
        raise McpOAuthError("stale")
    return saved


async def validate_checkpoint(op):
    from bisheng.database.models.flow import FlowDao
    from bisheng.worker.workflow.redis_callback import RedisCallback

    cb = await asyncio.to_thread(
        RedisCallback,
        op["workflow"],
        op["app_id"],
        "" if op["debug"] else op["chat_id"],
        op["user"],
        tenant_id=op["tenant"],
    )
    batch = _batch_id(await cb.async_get_workflow_status())
    if not batch or await cb.async_get_workflow_stop():
        raise McpOAuthError("stale")
    raw = await cb.redis_client.async_connection.get(_key(batch))
    saved = _unpack(raw, batch, op["app_id"], op["workflow"])
    turn = saved["turn"]
    if (
        op["id"] not in saved["graph"]["interrupts"]
        or saved["params"]["user_id"] != op["user"]
        or turn["chat_id"] != op["chat_id"]
        or turn["debug"] != op["debug"]
    ):
        raise McpOAuthError("stale")
    flow = await FlowDao.aget_flow_by_id(op["app_id"])
    if not flow or str(flow.update_time) != saved["version"]:
        raise McpOAuthError("stale")
    return batch


async def continue_checkpoint(op):
    from bisheng.worker.workflow.tasks import resume_mcp_workflow, workflow_stateful_worker

    batch = await validate_checkpoint(op)
    # Debug workflows use a server-generated routing key, independent of the UI card.
    queue = await workflow_stateful_worker.find_task_node(op.get("worker_key") or op["chat_id"])
    # The worker loads the frozen answers. The queue carries only opaque identifiers.
    resume_mcp_workflow.apply_async([op["workflow"], op["app_id"], batch], queue=queue)


async def collect_answers(saved):
    from bisheng.tool.domain.services.mcp_pending import PendingService, _check_access, _display
    from bisheng.user.application.runtime_identity import resolve_web_runtime_identity

    actor = await resolve_web_runtime_identity(saved["turn"]["reference"])
    service = PendingService(actor)
    answers = {}
    pending = False
    for ident in saved["graph"]["interrupts"]:
        op, _ = await service._load(ident)
        if op["workflow"] != saved["turn"]["workflow"] or op["app_id"] != saved["params"]["workflow_id"]:
            raise McpOAuthError("stale")
        if op["status"] in {"cancelled", "failed", "unknown", "expired"}:
            raise McpOAuthError("stale")
        if op["status"] != "completed":
            pending = True
            continue
        await _check_access(actor, op)
        state = await service.oauth.status(op["group"], op["version"])
        if state["generation"] != op["generation"] or not state["connected"]:
            raise McpOAuthError("stale")
        answers[ident] = _display(op["result"])
    return None if pending else answers


@privacy_turn("workflow")
def recover(callback, batch):
    from bisheng.database.models.flow import FlowDao
    from bisheng.tool.domain.services.mcp_turn import turn_scope
    from bisheng.worker._asyncio_utils import run_async_task
    from bisheng.workflow.graph.workflow import Workflow

    db = callback.redis_client.connection
    key = _key(batch)
    saved = _unpack(db.get(key), batch, callback.workflow_id, callback.unique_id)
    params = saved["params"]
    callback.user_id = params["user_id"]
    callback.chat_id = params["chat_id"]
    flow = FlowDao.get_flow_by_id(callback.workflow_id)
    if not flow or str(flow.update_time) != saved["version"] or callback.get_workflow_stop():
        raise McpOAuthError("stale")
    answers = run_async_task(lambda: collect_answers(saved))
    if answers is None or not db.set(key + ":claimed", 1, nx=True, ex=TTL):
        return None
    if _batch_id(callback.get_workflow_status()) != batch or callback.get_workflow_stop():
        return None
    workflow = Workflow(callback=callback, **params)
    if _batch_id(callback.get_workflow_status()) != batch or callback.get_workflow_stop():
        return None
    callback.workflow = workflow
    callback.set_workflow_status(WorkflowStatus.RUNNING.value)
    workflow.mcp_version = saved["version"]
    workflow.mcp_turn = McpTurn(**saved["turn"])
    workflow.current_time = saved["current_time"]
    engine = workflow.graph_engine
    with turn_scope(workflow.mcp_turn):
        pin_workflow(engine, True)
        restore_graph(engine, saved["graph"], answers)
        while engine.status == WorkflowStatus.RUNNING.value:
            engine.continue_run()
    return workflow
