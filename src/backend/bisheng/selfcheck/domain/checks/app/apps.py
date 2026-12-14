# ruff: noqa: RUF001
"""APP smokes: build, publish and run an assistant and a workflow as selfcheck_bot, through the service layer.

APP-013 creates the run's assistant and APP-015 its workflow; the later items reuse them (``run_state``).
Every object is named ``selfcheck_<run_no>_...`` and gets a cleanup; the sweeper removes what a dead run left.
"""

import asyncio
import uuid
from collections.abc import Callable
from functools import partial

from bisheng.selfcheck.domain.checks.app import graphs
from bisheng.selfcheck.domain.checks.app.common import (
    bot_payload,
    drop_state,
    fake_request,
    missing_bot,
    run_state,
    seed_json,
)
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, is_run_name

TEMP_VECTORS_RETAINED = "输入节点写入临时知识库的向量没有删除接口，保留在共享的临时集合里"


# ---- cleanup -------------------------------------------------------------


async def _delete_assistant(bot, assistant_id: str, run_id: int | None = None) -> None:
    from bisheng.api.services.assistant import AssistantService

    await AssistantService.delete_assistant(fake_request(), bot, assistant_id)
    if run_id is not None:
        drop_state(run_id, "assistant_id", "assistant_model")


async def _delete_workflow(bot, workflow_id: str, run_id: int | None = None) -> None:
    from bisheng.api.services.flow import FlowService

    await FlowService.delete_workflow(fake_request(), bot, workflow_id)
    if run_id is not None:
        drop_state(run_id, "workflow_id", "workflow_model")


async def _delete_share_link(link_id: str) -> None:
    from bisheng.core.database import get_async_db_session
    from bisheng.share_link.domain.repositories.implementations.share_link_repository_impl import (
        ShareLinkRepositoryImpl,
    )

    async with get_async_db_session() as session:
        await ShareLinkRepositoryImpl(session).delete(link_id)


async def _sweep_apps() -> list:
    """Delete `selfcheck_` assistants, workflows and share links an earlier run left behind."""
    from sqlmodel import col, select

    from bisheng.core.database import get_async_db_session
    from bisheng.database.models.assistant import Assistant
    from bisheng.database.models.flow import Flow, FlowType
    from bisheng.share_link.domain.models.share_link import ShareLink

    bot = await bot_payload()
    if bot is None:
        return []
    async with get_async_db_session() as session:
        assistants = (
            await session.exec(
                select(Assistant.id, Assistant.name).where(
                    Assistant.user_id == bot.user_id,
                    Assistant.is_delete == 0,
                    col(Assistant.name).startswith(PREFIX),
                )
            )
        ).all()
        flows = (
            await session.exec(
                select(Flow.id, Flow.name).where(
                    Flow.user_id == bot.user_id,
                    Flow.flow_type == FlowType.WORKFLOW.value,
                    Flow.is_delete == 0,
                    col(Flow.name).startswith(PREFIX),
                )
            )
        ).all()
        # The bot only ever acts for the self-check, so every link it created is self-check data.
        links = (await session.exec(select(ShareLink.id).where(ShareLink.create_user_id == str(bot.user_id)))).all()
    for link_id in links:
        await _delete_share_link(link_id)
    for assistant_id, name in assistants:
        if is_run_name(name):
            await _delete_assistant(bot, assistant_id)
    for flow_id, name in flows:
        if is_run_name(name):
            await _delete_workflow(bot, flow_id)
    return []


Cleanup.add_sweeper("app", _sweep_apps)


# ---- helpers -------------------------------------------------------------


async def _ask_assistant(assistant_id: str, model: str, question: str, operator) -> str:
    from bisheng.assistant.domain.services.published_assistant_service import PublishedAssistantService

    completion, _ = await PublishedAssistantService.complete(
        assistant_id=assistant_id,
        model=str(model),
        messages=[{"role": "user", "content": question}],
        stream=False,
        temperature=0,
        operator=operator,
    )
    return completion.payload["choices"][0]["message"]["content"] or ""


async def _time_tool():
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao

    return await GptsToolsDao.aget_tool_by_tool_key("get_current_time")


async def _selfcheck_knowledge(ctx):
    """A knowledge base or space the knowledge checks of this run built and parsed, or None."""
    from sqlmodel import col, select

    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile, KnowledgeFileStatus

    kinds = [KnowledgeTypeEnum.NORMAL.value, KnowledgeTypeEnum.SPACE.value]
    async with get_async_db_session() as session:
        return (
            await session.exec(
                select(Knowledge)
                .join(KnowledgeFile, KnowledgeFile.knowledge_id == Knowledge.id)
                .where(
                    Knowledge.user_id == ctx.bot.user_id,
                    col(Knowledge.name).startswith(ctx.prefix),
                    col(Knowledge.type).in_(kinds),
                    KnowledgeFile.status == KnowledgeFileStatus.SUCCESS.value,
                )
                .limit(1)
            )
        ).first()


async def _upload_txt(ctx, text: str) -> str:
    """Put a small txt in the tmp bucket (it expires objects on its own) and return its signed URL."""
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    storage = await get_minio_storage()
    name = f"{ctx.prefix}_{uuid.uuid4().hex[:8]}.txt"
    await storage.put_object_tmp(object_name=name, file=text.encode("utf-8"), content_type="text/plain")
    ctx.register_cleanup("minio_object", name, partial(storage.remove_object, storage.tmp_bucket, name))
    return await storage.get_share_link(name, storage.tmp_bucket, clear_host=False)


class WorkflowRunError(RuntimeError):
    pass


def _answer(events) -> str:
    from bisheng.api.v1.schema.workflow import WorkflowEventType

    output = (
        WorkflowEventType.OutputMsg.value,
        WorkflowEventType.OutputWithInput.value,
        WorkflowEventType.OutputWithChoose.value,
    )
    parts = []
    for event in events:
        if event.category == WorkflowEventType.Error.value:
            raise WorkflowRunError(f"工作流运行出错：{event.message}"[:300])
        if event.category in output or (event.category == WorkflowEventType.StreamMsg.value and event.type != "stream"):
            parts.append(str((event.message or {}).get("msg", "")))
    return "\n".join(parts)


async def run_workflow(graph: dict, workflow_id: str, user_id: int, user_input: dict | Callable[[dict], dict]) -> str:
    """Run a graph on the workflow worker like the evaluation module does (no chat session), answer the first
    input node with ``user_input`` and return the text the workflow showed the user.

    ``user_input`` may be a function of the node's input schema: a form renames its file fields at run time."""
    from bisheng.worker.workflow.redis_callback import RedisCallback
    from bisheng.worker.workflow.tasks import continue_workflow, execute_workflow, workflow_stateful_worker
    from bisheng.workflow.common.workflow import WorkflowStatus

    unique_id, hash_key = uuid.uuid4().hex, uuid.uuid4().hex
    args = [unique_id, workflow_id, "", user_id]
    callback = RedisCallback(unique_id, workflow_id, "", user_id)
    await callback.async_set_workflow_data(graph)
    await callback.async_set_workflow_status(WorkflowStatus.WAITING.value)
    execute_workflow.apply_async(args, queue=await workflow_stateful_worker.find_task_node(hash_key))
    try:
        events = [event async for event in callback.get_response_until_break()]
        status = await callback.async_get_workflow_status() or {}
        if status.get("status") == WorkflowStatus.INPUT.value:
            message = next(e.message for e in reversed(events) if (e.message or {}).get("node_id"))
            answer = user_input(message.get("input_schema") or {}) if callable(user_input) else user_input
            await callback.async_set_user_input({message["node_id"]: answer})
            await callback.async_set_workflow_status(WorkflowStatus.INPUT_OVER.value)
            continue_workflow.apply_async(args, queue=await workflow_stateful_worker.find_task_node(hash_key))
            events = [event async for event in callback.get_response_until_break()]
            status = await callback.async_get_workflow_status() or {}
        if status.get("status") == WorkflowStatus.FAILED.value:
            raise WorkflowRunError(f"工作流运行失败：{status.get('reason')}")
        return _answer(events)
    finally:
        await callback.async_set_workflow_stop()


def _workflow_ids(ctx) -> tuple[str, int]:
    state = run_state(ctx)
    return state["workflow_id"], state["workflow_model"]


# ---- assistant -----------------------------------------------------------


@check("APP-013", "smoke", timeout=180)
async def assistant_chat(ctx):
    from bisheng.api.services.assistant import AssistantService
    from bisheng.database.models.assistant import Assistant, AssistantDao, AssistantStatus

    if outcome := missing_bot(ctx):
        return outcome
    bot = ctx.bot
    info = await AssistantService.create_assistant(
        fake_request(),
        bot,
        Assistant(name=f"{ctx.prefix}_assistant", prompt="你是系统自检助手，回答要简短。", user_id=bot.user_id),
    )
    ctx.register_cleanup("assistant", info.id, partial(_delete_assistant, bot, info.id, ctx.run_id))
    run_state(ctx).update(assistant_id=info.id, assistant_model=info.model_name)
    if not info.model_name:
        return Outcome("fail", "没有设置助手的默认推理模型", failed_step="创建助手")
    tool = await _time_tool()
    if tool is None:
        return Outcome("fail", "找不到预置的「时间」工具", failed_step="挂载工具")
    await AssistantService.update_tool_list(info.id, [tool.id], bot)
    await AssistantService.update_status(fake_request(), bot, info.id, AssistantStatus.ONLINE.value)
    row = await AssistantDao.aget_one_assistant(info.id)
    if row is None or row.status != AssistantStatus.ONLINE.value:
        return Outcome("fail", "助手没有上线成功", failed_step="上线")
    if not await _ask_assistant(info.id, info.model_name, "现在几点？请先调用时间工具再回答。", bot):
        return Outcome("fail", "助手没有返回回复", failed_step="对话")
    return None


@check("APP-014", "smoke", needs=["APP-013", "KB-010"], timeout=180)
async def assistant_knowledge(ctx):
    from bisheng.api.services.assistant import AssistantService
    from bisheng.api.v1.schemas import AssistantUpdateReq
    from bisheng.database.models.assistant import AssistantStatus
    from bisheng.llm.domain.services import LLMService

    bot = ctx.bot
    embedding = await asyncio.to_thread(LLMService.get_knowledge_default_embedding, bot.user_id)
    if embedding is None:
        return Outcome("fail", "没有设置知识库默认 embedding 模型", failed_step="embedding 模型")
    if not await asyncio.to_thread(embedding.embed_query, "系统自检"):
        return Outcome("fail", "知识库默认 embedding 模型没有返回向量", failed_step="embedding 模型")
    knowledge = await _selfcheck_knowledge(ctx)
    if knowledge is None:
        return Outcome("pass", "embedding 模型可用；本次自检没有解析完成的知识库，所以没有验证助手检索知识库")
    state = run_state(ctx)
    # The product refuses to edit an online assistant; the UI takes it offline first, then republishes.
    await AssistantService.update_status(fake_request(), bot, state["assistant_id"], AssistantStatus.OFFLINE.value)
    await AssistantService.update_assistant(
        fake_request(),
        bot,
        AssistantUpdateReq(
            id=state["assistant_id"],
            prompt="你是系统自检助手，根据知识库回答，回答要简短。",
            model_name=state["assistant_model"],
            temperature=0.1,
            knowledge_list=[knowledge.id],
        ),
    )
    await AssistantService.update_status(fake_request(), bot, state["assistant_id"], AssistantStatus.ONLINE.value)
    answer = await _ask_assistant(
        state["assistant_id"], state["assistant_model"], "请根据知识库简要说明文档讲了什么。", bot
    )
    if not answer:
        return Outcome("fail", "挂载知识库后助手没有返回回复", failed_step="知识库问答")
    return None


# ---- workflow ------------------------------------------------------------


@check("APP-015", "smoke", timeout=120)
async def workflow_publish(ctx):
    from bisheng.api.services.flow import FlowService
    from bisheng.api.services.workflow import WorkFlowService
    from bisheng.database.models.flow import FlowCreate, FlowDao, FlowStatus
    from bisheng.llm.domain.services import LLMService

    if outcome := missing_bot(ctx):
        return outcome
    bot = ctx.bot
    model_id = (await LLMService.get_workflow_llm()).model_id
    if not model_id:
        return Outcome("fail", "没有设置工作流默认模型", failed_step="创建工作流")
    flow = (
        await FlowService.create_workflow(
            fake_request(),
            bot,
            FlowCreate(
                name=f"{ctx.prefix}_workflow", description="系统自检临时工作流", data=graphs.chat_graph(model_id)
            ),
        )
    ).data
    ctx.register_cleanup("workflow", flow.id, partial(_delete_workflow, bot, flow.id, ctx.run_id))
    run_state(ctx).update(workflow_id=flow.id, workflow_model=model_id)
    await WorkFlowService.update_flow_status(bot, flow.id, flow.version_id, FlowStatus.ONLINE.value)
    row = await FlowDao.aget_flow_by_id(flow.id)
    if row is None or row.status != FlowStatus.ONLINE.value:
        return Outcome("fail", "工作流没有上线成功", failed_step="上线")
    return None


@check("APP-016", "smoke", needs=["APP-015"], timeout=120)
async def workflow_run(ctx):
    from bisheng.workflow.application.execution_admission import prepare_saved

    workflow_id, _ = _workflow_ids(ctx)
    prepared = await prepare_saved(ctx.bot, workflow_id)
    answer = await run_workflow(prepared.graph, workflow_id, ctx.bot.user_id, {"user_input": "请只回复：自检通过"})
    if not answer:
        return Outcome("fail", "工作流运行结束但没有输出", failed_step="运行工作流")
    return None


@check("APP-017", "smoke", needs=["APP-015"], timeout=90)
async def llm_node_debug(ctx):
    from bisheng.api.services.workflow import WorkFlowService

    workflow_id, model_id = _workflow_ids(ctx)
    node = graphs.llm_node(model_id, f"{{{{#{graphs.USER_INPUT}#}}}}")
    result = await WorkFlowService.run_once(ctx.bot, {graphs.USER_INPUT: "请只回复：自检通过"}, node, workflow_id)
    if not any(one.get("value") for batch in result for one in batch):
        return Outcome("fail", "大模型节点单独运行没有输出", failed_step="运行节点")
    return None


@check("APP-018", "smoke", needs=["APP-016"], timeout=180)
async def input_file_extract(ctx):
    from bisheng.workflow.application.execution_admission import prepare_saved

    workflow_id, _ = _workflow_ids(ctx)
    code = f"SC{uuid.uuid4().hex[:6].upper()}"
    url = await _upload_txt(ctx, f"本文件的自检口令是 {code}。")
    prepared = await prepare_saved(ctx.bot, workflow_id)
    answer = await run_workflow(
        prepared.graph,
        workflow_id,
        ctx.bot.user_id,
        {"user_input": "文件里的自检口令是什么？只回答口令。", "dialog_files_content": [url]},
    )
    if code not in answer:
        return Outcome(
            "fail",
            f"工作流没有读到上传文件的内容（回复里没有文件中的口令，回复是「{answer[:100]}」）",
            failed_step="读取文件",
        )
    return None


@check("APP-019", "smoke", needs=["APP-018"], timeout=240)
async def input_file_temp_knowledge(ctx):
    from bisheng.llm.domain.services import LLMService
    from bisheng.workflow.application.execution_admission import prepare_preview

    workflow_id, model_id = _workflow_ids(ctx)
    if await asyncio.to_thread(LLMService.get_knowledge_default_embedding, ctx.bot.user_id) is None:
        return Outcome("fail", "没有设置知识库默认 embedding 模型", failed_step="embedding 模型")
    code = f"SC{uuid.uuid4().hex[:6].upper()}"
    url = await _upload_txt(ctx, f"本文件的自检口令是 {code}。")

    async def retained() -> str:
        return TEMP_VECTORS_RETAINED

    def fill_form(schema: dict) -> dict:
        # The input node renames the file field (file_<random>) and lists the new key in its schema.
        file_key = next(item["key"] for item in schema.get("value") or [] if item.get("type") == "file")
        return {graphs.FORM_QUESTION: "自检口令是什么？只回答口令。", file_key: [url]}

    ctx.register_cleanup("temp_vectors", workflow_id, retained)
    prepared = await prepare_preview(ctx.bot, workflow_id, graphs.temp_kb_graph(model_id))
    answer = await run_workflow(prepared.graph, workflow_id, ctx.bot.user_id, fill_form)
    if code not in answer:
        return Outcome(
            "fail",
            f"临时知识库没有检索到上传文件的内容（回复里没有文件中的口令，回复是「{answer[:100]}」）",
            failed_step="检索",
        )
    return None


@check("APP-020", "smoke", needs=["APP-015", "KB-010"], timeout=120)
async def knowledge_retrieval_node(ctx):
    from bisheng.api.services.workflow import WorkFlowService
    from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum

    workflow_id, model_id = _workflow_ids(ctx)
    knowledge = await _selfcheck_knowledge(ctx)
    if knowledge is None:
        return Outcome(
            "fail",
            "没有找到本次自检解析好的知识库（知识库相关检查没有运行或失败），无法检查检索节点",
            failed_step="准备知识库",
        )
    kind = "space" if knowledge.type == KnowledgeTypeEnum.SPACE.value else "knowledge"
    node = graphs.rag_node(model_id, {"type": kind, "value": [{"key": knowledge.id, "label": knowledge.name}]})
    result = await WorkFlowService.run_once(ctx.bot, {graphs.USER_INPUT: "文档的主要内容"}, node, workflow_id)
    if not any(one["key"].endswith("retrieved_result") and one.get("value") for batch in result for one in batch):
        return Outcome("fail", f"检索节点在知识库「{knowledge.name}」里没有检索到内容", failed_step="检索")
    return None


@check("APP-021", "smoke", needs=["APP-015", "APP-002"], timeout=120)
async def agent_tool_call(ctx):
    from bisheng.api.services.workflow import WorkFlowService
    from bisheng.llm.domain.services import LLMService

    workflow_id, _ = _workflow_ids(ctx)
    models = (await LLMService.get_assistant_llm()).llm_list or []
    model = next((m for m in models if m.default), models[0] if models else None)
    if model is None:
        return Outcome("fail", "没有设置助手推理模型，Agent 节点没有可用的模型", failed_step="选择模型")
    tool = await _time_tool()
    if tool is None:
        return Outcome("fail", "找不到预置的「时间」工具", failed_step="挂载工具")
    node = graphs.agent_node(model.model_id, tool.id, "现在几点？")
    result = await WorkFlowService.run_once(ctx.bot, {}, node, workflow_id)
    if not any(one.get("type") == "tool" for batch in result for one in batch):
        return Outcome(
            "fail",
            "Agent 节点没有调用「时间」工具，所用的默认助手推理模型可能不支持工具调用（function call）",
            failed_step="调用工具",
        )
    return None


@check("APP-022", "probe")
async def templates_seeded(ctx):
    from bisheng.app_template.domain.services.template_service import TemplateService
    from bisheng.database.models.flow import FlowType

    workflow = FlowType.WORKFLOW.value
    expected = sum(1 for row in seed_json("template.json") if row.get("flow_type") == workflow)
    rows = await TemplateService.read(flow_type=workflow)
    if len(rows) < expected:
        return Outcome("fail", f"工作流模板只有 {len(rows)} 个，应有 {expected} 个预置模板")
    return None


# ---- distribution ----------------------------------------------------------


@check("APP-023", "smoke", needs=["APP-013", "APP-015"])
async def online_apps_listed(ctx):
    from bisheng.api.services.workflow import WorkFlowService
    from bisheng.core.context.tenant import strict_tenant_filter
    from bisheng.database.models.flow import FlowStatus

    state = run_state(ctx)
    with strict_tenant_filter():
        page = await WorkFlowService.get_online_flows_cursor(
            ctx.bot, ctx.prefix, FlowStatus.ONLINE.value, None, None, page_size=20
        )
    listed = {str(item.get("id")) for item in page.data}
    missing = [name for name, key in (("助手", "assistant_id"), ("工作流", "workflow_id")) if state[key] not in listed]
    if missing:
        return Outcome("fail", f"用户端应用列表里看不到已上线的自检{'和'.join(missing)}", failed_step="应用列表")
    return None


@check("APP-025", "smoke", needs=["APP-015"])
async def share_link(ctx):
    from bisheng.core.database import get_async_db_session
    from bisheng.share_link.api.schemas.share_link_schema import GenerateShareLinkRequest
    from bisheng.share_link.domain.models.share_link import ResourceTypeEnum
    from bisheng.share_link.domain.repositories.implementations.share_link_repository_impl import (
        ShareLinkRepositoryImpl,
    )
    from bisheng.share_link.domain.services.share_link_service import ShareLinkService

    workflow_id, _ = _workflow_ids(ctx)
    async with get_async_db_session() as session:
        service = ShareLinkService(share_link_repository=ShareLinkRepositoryImpl(session))
        link = await service.generate_share_link(
            GenerateShareLinkRequest(resource_type=ResourceTypeEnum.WORKFLOW, resource_id=workflow_id), ctx.bot
        )
        ctx.register_cleanup("share_link", link.share_token, partial(_delete_share_link, link.id))
        found = await service.get_share_link_by_token(link.share_token)
    if found.resource_id != workflow_id:
        return Outcome("fail", "分享链接读回的不是同一个工作流", failed_step="读取分享链接")
    return None


@check("APP-029", "smoke", needs=["APP-013"], timeout=180)
async def guest_link(ctx):
    from bisheng.common.services.config_service import settings
    from bisheng.public_endpoints.domain.services.guest_link import (
        GuestLinkPatchRequest,
        delete_app_guest_link,
        patch_guest_link_settings,
    )
    from bisheng.public_endpoints.domain.services.guest_policy import public_execution

    config = await settings.aget_from_db("default_operator") or {}
    if not config.get("enable_guest_access"):
        return Outcome("disabled", "「系统配置」里没有开启免登录访问（default_operator.enable_guest_access）")
    state = run_state(ctx)
    assistant_id = state["assistant_id"]
    await patch_guest_link_settings(
        ctx.bot, "assistant", assistant_id, GuestLinkPatchRequest(enabled=True, user_id=ctx.bot.user_id)
    )

    async def remove() -> None:
        await asyncio.to_thread(delete_app_guest_link, "assistant", assistant_id)

    ctx.register_cleanup("guest_link", assistant_id, remove)
    async with public_execution("assistant", assistant_id) as execution:
        answer = await _ask_assistant(assistant_id, state["assistant_model"], "你好", execution.operator)
    if not answer:
        return Outcome("fail", "免登录链接对话没有返回回复", failed_step="匿名对话")
    return None
