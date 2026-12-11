"""Read-only KB checks: image tools on worker nodes, knowledge model slots, scheduler, web fetch."""

import asyncio

from bisheng.selfcheck.domain.checks.inf.runtime import _worker_label
from bisheng.selfcheck.domain.registry import Outcome, check

KNOWLEDGE_MODELS = "「模型 → 系统模型设置 → 知识模型」"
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


def _error_text(e: Exception) -> str:
    return str(e).strip()[:300] or type(e).__name__


def _node_problem(detail, tool: str) -> str:
    text = str(detail or "")
    if "not installed" in text:
        return f"没有安装 {tool}"
    if text.startswith("no reply"):
        return "没有应答"
    return f"检查 {tool} 时出错（{text[:200]}）"  # noqa: RUF001


def _node_fail(result: dict, tool: str, effect: str) -> Outcome | None:
    """One line per problem: which background processes lack ``tool``, then what that breaks."""
    if result["ok"]:
        return None
    failed = result["failed_nodes"]
    if not failed:
        return Outcome("fail", f"没有后台进程应答，无法检查后台进程上有没有 {tool}。")  # noqa: RUF001
    nodes = result.get("nodes") or {}
    hosts = {node.partition("@")[2] for node in nodes}
    by_problem: dict[str, list[str]] = {}
    for node in failed:
        problem = _node_problem(nodes.get(node, {}).get("detail"), tool)
        by_problem.setdefault(problem, []).append(_worker_label(node, hosts))
    parts = [f"后台进程「{'、'.join(labels)}」{problem}" for problem, labels in by_problem.items()]
    return Outcome("fail", "；".join(parts) + f"。{effect}", node=", ".join(failed))  # noqa: RUF001


@check("KB-001", "probe", timeout=60)
async def libreoffice_on_workers(ctx):
    # The run itself is a worker task, so broadcasting covers this node and every other worker node.
    return _node_fail(
        await broadcast("libreoffice"), "LibreOffice", "这些进程解析不了 .doc、.ppt、.wps、.et、.dps 文件。"
    )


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
        return Outcome("disabled", f"{KNOWLEDGE_MODELS}里没有选择语音转文字（ASR）模型，音视频文件不能入库。")  # noqa: RUF001
    try:
        await probe_model(cfg.asr_model_id, _user_id(ctx))
    except Exception as e:
        return Outcome("fail", f"知识模型里的语音转文字（ASR）模型调用失败: {_error_text(e)}")  # noqa: RUF001
    return _node_fail(await broadcast("ffmpeg"), "ffmpeg", "这些进程转写不了音视频文件。")


@check("KB-004", "probe", level="可选", group="default_off", timeout=60)
async def abstract_and_auto_tag(ctx):
    cfg = await knowledge_llm(("extract_title_model_id",))
    if not (cfg.abstract_enabled or cfg.auto_tag_enabled):
        return Outcome("disabled", "摘要生成和自动标签生成都没有开启。")
    if not cfg.extract_title_model_id:
        return Outcome(
            "fail",
            f"已开启摘要生成或自动标签生成，但{KNOWLEDGE_MODELS}里没有选择「文件摘要/标签生成模型」。",  # noqa: RUF001
        )
    try:
        await probe_model(cfg.extract_title_model_id, _user_id(ctx))
    except Exception as e:
        return Outcome("fail", f"「文件摘要/标签生成模型」调用失败: {_error_text(e)}")
    return None


@check("KB-005", "probe", level="可选", group="default_off", timeout=10)
async def version_management(ctx):
    vm = knowledge_conf().version_management
    # Nothing in the product says what was promised, so show the values instead of judging them.
    state = "已打开" if vm.enabled else "没有打开"
    return Outcome(
        "pass",
        f"文件版本管理开关 knowledges.version_management.enabled {state}。"
        f"相似度阈值 simhash_similarity_threshold 是 {vm.simhash_similarity_threshold}。"
        "本项只列出当前值，是否符合交付约定需要你判断。",  # noqa: RUF001
    )


@check("KB-006", "probe", timeout=60)
async def similar_questions(ctx):
    from bisheng.api.services.knowledge_imp import recommend_question

    cfg = await knowledge_llm(("qa_similar_model_id",))
    if not cfg.qa_similar_model_id:
        return Outcome("fail", f"{KNOWLEDGE_MODELS}里没有选择「QA知识库相似问模型」，AI 生成相似问用不了。")  # noqa: RUF001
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
        return Outcome("fail", "「模型 → 系统模型设置 → 评测模型」里没有选择模型，应用评测无法打分。")  # noqa: RUF001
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
        return Outcome("disabled", "知识库文件公平调度没有开启（knowledge_file_worker.fair_scheduler_enabled）。")  # noqa: RUF001
    queues, stats = await inspect_workers()
    problems = []
    for queue, expected in conf.fair_scheduler.queue_concurrency.items():
        if queue == conf.ocr_queue and not conf.ocr_queue_enabled:
            continue
        nodes = [node for node, rows in queues.items() if any(q.get("name") == queue for q in rows)]
        actual = sum(int(stats.get(node, {}).get("pool", {}).get("max-concurrency") or 0) for node in nodes)
        if actual != expected:
            problems.append(f"队列 {queue} 配置的并发数是 {expected}，处理它的后台进程实际并发合计 {actual}")  # noqa: RUF001
    beat = await asyncio.to_thread(read_beat_heartbeat)
    if not beat["alive"]:
        problems.append("定时任务服务没有在运行，排队的文件不会被派发")  # noqa: RUF001
    if problems:
        return Outcome("fail", "知识库文件公平调度配置有问题: " + "；".join(problems))  # noqa: RUF001
    return None


@check("KB-023", "probe", level="可选", group="external_services", timeout=30)
async def web_link_fetch(ctx):
    from bisheng.knowledge.domain.services.web_link_import_service import KnowledgeWebLinkImportService

    try:
        result = await KnowledgeWebLinkImportService.fetch(WEB_FETCH_URL)
    except Exception as e:
        return Outcome("fail", f"服务器抓取公网网页 {WEB_FETCH_URL} 失败: {getattr(e, 'message', None) or e}")
    if not (result.markdown or "").strip():
        return Outcome("fail", f"抓取 {WEB_FETCH_URL} 成功，但没有读出正文。")  # noqa: RUF001
    return None
