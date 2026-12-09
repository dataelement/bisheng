"""Read-only KB checks: image tools on worker nodes, knowledge model slots, scheduler, web fetch."""

import asyncio

from bisheng.selfcheck.domain.registry import Outcome, check

KNOWLEDGE_MODELS = "「模型-系统模型设置-知识库」"
WEB_FETCH_URL = "https://www.baidu.com/"


async def broadcast(item_id: str, timeout: float = 40.0) -> dict:
    from bisheng.worker.selfcheck import broadcast_probe

    return await asyncio.to_thread(broadcast_probe, item_id, timeout)


async def inspect_workers(timeout: float = 5.0) -> tuple[dict, dict]:
    """(active_queues, stats) of every Celery worker node."""
    from bisheng.worker.main import bisheng_celery

    def run():
        inspector = bisheng_celery.control.inspect(timeout=timeout)
        return inspector.active_queues() or {}, inspector.stats() or {}

    return await asyncio.to_thread(run)


async def probe_model(model_id: int, user_id: int) -> None:
    """One real call to the model; raises on failure. Never writes llm_model.status (design §5 pitfall 1)."""
    from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
    from bisheng.llm.domain.services.llm import LLMService
    from bisheng.llm.domain.share_fallback import aget_model_by_id_with_share_fallback

    model = await aget_model_by_id_with_share_fallback(model_id)
    if model is None:
        raise LookupError(f"模型 {model_id} 已被删除")
    params = {
        "app_id": ApplicationTypeEnum.MODEL_TEST.value,
        "app_name": ApplicationTypeEnum.MODEL_TEST.value,
        "app_type": ApplicationTypeEnum.MODEL_TEST,
        "user_id": user_id,
    }
    await LLMService._invoke_model_probe(model, params)


async def knowledge_llm(slots: tuple[str, ...]):
    from bisheng.llm.domain.services.llm import LLMService

    return await LLMService.aget_knowledge_llm(slots=slots)


def knowledge_conf():
    from bisheng.common.services.config_service import settings

    return settings.get_knowledge()


def file_worker_conf():
    from bisheng.common.services.config_service import settings

    return settings.knowledge_file_worker


def _user_id(ctx) -> int:
    return ctx.bot.user_id if ctx.bot else 0


def _node_fail(result: dict, what: str) -> Outcome | None:
    if result["ok"]:
        return None
    nodes = ", ".join(result["failed_nodes"]) or None
    return Outcome("fail", f"{what}: {result['detail']}", node=nodes)


@check("KB-001", "probe", timeout=60)
async def libreoffice_on_workers(ctx):
    # The run itself is a worker task, so broadcasting covers this node and every other worker node.
    return _node_fail(await broadcast("libreoffice"), "解析节点缺少 LibreOffice, .doc/.ppt/.wps/.et/.dps 无法解析")


@check("KB-002", "probe", level="可选", group="desktop", timeout=15)
async def desktop_knowledge_search_tool(ctx):
    from fastapi import HTTPException

    from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService

    if ctx.bot is None:
        return Outcome("fail", "自检账号不可用, 无法判断「知识库检索」工具对普通用户是否可见")
    try:
        await WorkCapabilitiesService(ctx.bot).ensure_tool_key_enabled("bisheng_knowledge_search")
    except HTTPException:
        return Outcome("fail", "「工具与技能」里的「知识库检索」工具没有启用或对普通用户不可见, 桌面端无法检索知识库")
    return None


@check("KB-003", "probe", level="可选", group="optional_models", timeout=60)
async def media_transcription(ctx):
    cfg = await knowledge_llm(("asr_model_id",))
    if not cfg.asr_model_id:
        return Outcome("disabled", f"{KNOWLEDGE_MODELS}没有选择语音转写模型, 音视频文件不能入库")
    try:
        await probe_model(cfg.asr_model_id, _user_id(ctx))
    except Exception as e:
        return Outcome("fail", f"语音转写模型调用失败: {type(e).__name__}: {e}")
    return _node_fail(await broadcast("ffmpeg"), "解析节点缺少 ffmpeg, 音视频文件无法转写")


@check("KB-004", "probe", level="可选", group="default_off", timeout=60)
async def abstract_and_auto_tag(ctx):
    cfg = await knowledge_llm(("extract_title_model_id",))
    if not (cfg.abstract_enabled or cfg.auto_tag_enabled):
        return Outcome("disabled", "文件摘要和自动标签都已关闭")
    if not cfg.extract_title_model_id:
        return Outcome("fail", f"已开启文件摘要或自动标签, 但{KNOWLEDGE_MODELS}没有选择「文件摘要与标签模型」")
    try:
        await probe_model(cfg.extract_title_model_id, _user_id(ctx))
    except Exception as e:
        return Outcome("fail", f"文件摘要与标签模型调用失败: {type(e).__name__}: {e}")
    return None


@check("KB-005", "probe", level="可选", group="default_off", timeout=10)
async def version_management(ctx):
    vm = knowledge_conf().version_management
    # Nothing in the product says what was promised, so show the values instead of judging them.
    return Outcome(
        "pass",
        f"knowledges.version_management.enabled={vm.enabled}, "
        f"simhash_similarity_threshold={vm.simhash_similarity_threshold}, 请对照交付约定",
    )


@check("KB-006", "probe", timeout=60)
async def similar_questions(ctx):
    from bisheng.api.services.knowledge_imp import recommend_question

    cfg = await knowledge_llm(("qa_similar_model_id",))
    if not cfg.qa_similar_model_id:
        return Outcome("fail", f"{KNOWLEDGE_MODELS}没有选择「QA 相似问模型」, AI 生成相似问不可用")
    questions = await asyncio.to_thread(recommend_question, _user_id(ctx), "如何报销", "在OA提交", 3)
    if not questions:
        return Outcome("fail", "相似问模型没有返回任何问题")
    return None


@check("KB-007", "probe", timeout=60)
async def evaluation_model(ctx):
    from bisheng.evaluation.domain.services.answer_correctness import compute_answer_correctness
    from bisheng.llm.domain.services.llm import LLMService

    cfg = await LLMService.get_evaluation_llm(slots=("model_id",))
    if not cfg.model_id:
        return Outcome("fail", "「模型-系统模型设置-评测」没有选择评测模型, 应用评测无法打分")
    llm = await LLMService.get_evaluation_llm_object(_user_id(ctx))
    result = await asyncio.to_thread(compute_answer_correctness, llm, ["1+1=?"], ["2"], [["2"]], "")
    if "answer_f1" not in result:
        return Outcome("fail", "评测模型没有返回打分结果")
    return None


@check("KB-008", "probe", level="可选", group="default_off", timeout=30)
async def fair_scheduler(ctx):
    from bisheng.worker.selfcheck import read_beat_heartbeat

    conf = file_worker_conf()
    if not conf.fair_scheduler_enabled:
        return Outcome("disabled", "knowledge_file_worker.fair_scheduler_enabled 未开启")
    queues, stats = await inspect_workers()
    problems = []
    for queue, expected in conf.fair_scheduler.queue_concurrency.items():
        if queue == conf.ocr_queue and not conf.ocr_queue_enabled:
            continue
        nodes = [node for node, rows in queues.items() if any(q.get("name") == queue for q in rows)]
        actual = sum(int(stats.get(node, {}).get("pool", {}).get("max-concurrency") or 0) for node in nodes)
        if actual != expected:
            problems.append(f"{queue} 配置 {expected}, 实际 worker 并发合计 {actual}")
    beat = await asyncio.to_thread(read_beat_heartbeat)
    if not beat["alive"]:
        problems.append("celery beat 没有在运行, 排队的文件不会被派发")
    if problems:
        return Outcome("fail", "知识库文件公平调度配置有问题: " + "; ".join(problems))
    return None


@check("KB-023", "probe", level="可选", group="external_services", timeout=30)
async def web_link_fetch(ctx):
    from bisheng.knowledge.domain.services.web_link_import_service import KnowledgeWebLinkImportService

    try:
        result = await KnowledgeWebLinkImportService.fetch(WEB_FETCH_URL)
    except Exception as e:
        return Outcome("fail", f"服务器无法抓取公网网页 {WEB_FETCH_URL}: {getattr(e, 'message', None) or e}")
    if not (result.markdown or "").strip():
        return Outcome("fail", f"抓取 {WEB_FETCH_URL} 成功但没有正文")
    return None
