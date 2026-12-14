# ruff: noqa: RUF001 - admin-facing Chinese text uses full-width punctuation
"""Model and system configuration checks (F001 T016, checklist domain MDL).

Read-only by design (F001 design §5): models are probed with ``LLMService._invoke_model_probe``,
never ``verify_model_status`` (pitfall 1, it rewrites ``llm_model.status``); no provider is
added (pitfall 2) and no system or workbench config is written (pitfall 3). Each distinct
model gets one short call per run, shared by every check that names it.

All checks run in the root tenant; only MDL-005 also reads each active child tenant.
"""

import asyncio
import base64
import io
import json
import os
import tempfile

from fastapi import HTTPException
from sqlmodel import select
from starlette.requests import Request

from bisheng.api.services.flow import FlowService
from bisheng.api.v1.endpoints import get_env
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.models.config import ConfigDao, ConfigKeyEnum
from bisheng.common.services.config_service import settings as bisheng_settings
from bisheng.core.context.tenant import bypass_tenant_filter, get_current_tenant_id, tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.database.models.flow import Flow, FlowCreate
from bisheng.database.models.tenant import ROOT_TENANT_ID, TenantDao
from bisheng.llm.application.model_default import ModelDefaultApplication
from bisheng.llm.application.model_default_read import get_model_default_read_runtime
from bisheng.llm.application.model_default_validation import require_callable_default_models
from bisheng.llm.application.system_model_settings import diagnose_system_model_settings
from bisheng.llm.domain.const import LLMModelType
from bisheng.llm.domain.models import LLMDao
from bisheng.llm.domain.repositories.model_default_repository import ModelDefaultRepository
from bisheng.llm.domain.services.default_reference_extractor import (
    MODEL_DEFAULT_SCHEMAS,
    extract_model_default_references,
)
from bisheng.llm.domain.services.llm import MODEL_TEST_TIMEOUT, LLMService
from bisheng.memory.domain.config import aget_memory_config
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.selfcheck.domain.services.cleanup import PREFIX, is_run_name
from bisheng.sensitive_word.domain.models.sensitive_word_policy import SensitiveWordPolicyDao
from bisheng.sensitive_word.domain.schemas import SensitiveWordBusinessType
from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService
from bisheng.variable.domain.schemas import VariableInput
from bisheng.variable.domain.services.variable_service import VariableService
from bisheng.workstation.domain.services.workstation_service import WorkStationService

PROBE_CONCURRENCY = 8
# Slots every deployment needs (system_model_autofill.SLOTS, the ones checks.json marks required).
REQUIRED_SLOTS = {
    "knowledge_llm": ("embedding_model_id",),
    "linsight_llm": ("models", "chat_default_model_id"),
    "assistant_llm": ("llm_list",),
}
STATUS_TEXT = {
    "missing": "已被删除",
    "outside_tenant": "属于其他租户",
    "not_shared": "所在的模型服务没有共享给本租户",
    "offline": "已下线",
    "wrong_type": "类型不符合这一项的要求",
}
SECTION_TEXT = {
    "knowledge_llm": "知识库模型",
    "assistant_llm": "助手模型",
    "evaluation_llm": "评测模型",
    "workflow_llm": "工作流模型",
    "linsight_llm": "工作台模型",
}
# Field names as the 「系统模型设置」 page shows them; list members (models.<id>.id) are matched by prefix.
SLOT_TEXT = {
    "embedding_model_id": "默认 embedding 模型",
    "extract_title_model_id": "文件摘要/标签生成模型",
    "qa_similar_model_id": "QA知识库相似问模型",
    "asr_model_id": "语音转文字（ASR）模型",
    "rerank_model_id": "Rerank 模型",
    "llm_list": "助手推理模型",
    "auto_llm": "助手画像自动优化模型",
    "model_id": "默认模型",
    "models": "可选模型",
    "linsight_default_model_id": "深度研究默认模型",
    "chat_default_model_id": "日常模式默认模型",
    "asr_model": "语音转文字（ASR）模型",
    "tts_model": "文字转语音（TTS）模型",
    "chat_title_llm": "会话标题生成模型",
    "memory_llm": "记忆整理模型",
    "image_read_model": "图片读取模型",
}
BUSINESS_TEXT = {
    "knowledge_space_file_parse": "知识空间文件解析",
    "channel_article": "频道文章",
    "workbench_chat": "工作台对话",
}
FORM_VAR_SUFFIX = "_formvar"

# run_id -> {"sem": Semaphore, model_id: Task}; only the current run is kept.
_runs: dict[int, dict] = {}


# ---- shared helpers ---------------------------------------------------------


def _run_state(ctx) -> dict:
    if ctx.run_id not in _runs:
        _runs.clear()
        _runs[ctx.run_id] = {"sem": asyncio.Semaphore(PROBE_CONCURRENCY)}
    return _runs[ctx.run_id]


def _short(e: Exception) -> str:
    """The error message itself; the class name only when the message is empty."""
    text = str(e).strip()[:200]
    if text:
        return text
    name = type(e).__name__
    if "Timeout" in name:
        return "请求超时"
    if "Connect" in name:
        return "连接失败"
    return f"没有错误说明（{name}）"


def _slot_text(section: str, slot: str) -> str:
    """「知识库模型 → 默认 embedding 模型」 for a slot key such as ``embedding_model_id`` or ``models.12.id``."""
    name = SLOT_TEXT.get(slot.split(".", 1)[0], slot)
    return f"「{SECTION_TEXT.get(section, section)} → {name}」"


def _model_text(ref: dict) -> str:
    return f"「{ref['model_name']}」" if ref.get("model_name") else f"（ID {ref['model_id']}）"


async def _call_model(ctx, model_id: int, sem: asyncio.Semaphore) -> str | None:
    with bypass_tenant_filter():
        model = await LLMDao.aget_model_by_id(model_id)
    if model is None:
        return "模型已被删除"
    params = {
        "app_id": ApplicationTypeEnum.MODEL_TEST.value,
        "app_name": ApplicationTypeEnum.MODEL_TEST.value,
        "app_type": ApplicationTypeEnum.MODEL_TEST,
        "user_id": ctx.bot.user_id if ctx.bot else 1,
    }
    async with sem:
        try:
            async with asyncio.timeout(MODEL_TEST_TIMEOUT):
                await LLMService._invoke_model_probe(model, params)
        except TimeoutError:
            return f"{MODEL_TEST_TIMEOUT} 秒内没有响应"
        except Exception as e:
            return f"模型服务返回错误（{_short(e)}）"
    return None


async def _probe(ctx, model_id) -> str | None:
    """Call the model once per run; None when it answered, else why not."""
    state = _run_state(ctx)
    model_id = int(model_id)
    task = state.get(model_id)
    if task is None:
        task = state[model_id] = asyncio.ensure_future(_call_model(ctx, model_id, state["sem"]))
    # shield: a check that times out must not cancel the call other checks wait for.
    return await asyncio.shield(task)


async def _config(key: str):
    raw = await get_model_default_read_runtime().aget_default(key)
    return MODEL_DEFAULT_SCHEMAS[key].model_validate_json(raw.payload_json)


async def _references(key: str) -> dict[str, dict]:
    """slot_key -> {model_id, model_name, status} for one system model setting."""
    result = await diagnose_system_model_settings()
    section = next(s for s in result["sections"] if s["key"] == key)
    return {ref["slot_key"]: ref for ref in section["references"]}


async def _check_models(ctx, key: str, slot_keys, label: str, *, call: bool = True) -> list[str]:
    """Problems of the models in ``slot_keys``: invalid reference first, else a failed call."""
    refs = await _references(key)
    problems, to_call = [], []
    for slot in slot_keys:
        ref = refs.get(slot)
        if ref is None:
            problems.append(f"{label}在系统模型设置里查不到所选模型的记录")
        elif ref["status"] != "available":
            problems.append(f"{label}选的模型{_model_text(ref)}{STATUS_TEXT[ref['status']]}")
        else:
            to_call.append(ref)
    if not call:
        return problems
    errors = await asyncio.gather(*(_probe(ctx, ref["model_id"]) for ref in to_call))
    problems += [
        f"{label}选的模型{_model_text(ref)}调用失败：{err}" for ref, err in zip(to_call, errors, strict=True) if err
    ]
    return problems


def _outcome(problems: list[str], ok: str | None = None) -> Outcome:
    return Outcome("fail", "；".join(problems)) if problems else Outcome("pass", ok)


async def _slot_check(ctx, key: str, slot: str, label: str, value, *, required: bool) -> Outcome:
    if value in (None, ""):
        if required:
            return Outcome("fail", f"没有选择{label}")
        return Outcome("disabled", f"没有选择{label}，此功能未启用")
    return _outcome(await _check_models(ctx, key, [slot], label))


async def _online_models(types: set[str]) -> list:
    servers = await LLMService.acollect_visible_servers(get_current_tenant_id() or ROOT_TENANT_ID)
    if not servers:
        return []
    with bypass_tenant_filter():
        models = await LLMDao.aget_model_by_server_ids([s.id for s in servers])
    return [m for m in models if m.online and (m.model_type or "").strip() in types]


async def _probe_online(ctx, types: set[str], label: str, *, missing_status: str) -> Outcome:
    models = await _online_models(types)
    if not models:
        status = "fail" if missing_status == "fail" else "disabled"
        return Outcome(status, f"没有已上线的{label}")
    errors = await asyncio.gather(*(_probe(ctx, m.id) for m in models))
    ok = [m.model_name for m, err in zip(models, errors, strict=True) if not err]
    failed = [f"{m.model_name}：{err}" for m, err in zip(models, errors, strict=True) if err]
    if not ok:
        return Outcome("fail", f"{len(models)} 个已上线的{label}都调用失败：" + "；".join(failed))
    reason = f"{len(ok)}/{len(models)} 个{label}可用"
    return Outcome("pass", reason + ("，调用失败的有：" + "；".join(failed) if failed else ""))


# ---- deployment and system config ---------------------------------------------


@check("MDL-001", "probe")
async def env_endpoint(ctx):
    env = (await asyncio.to_thread(get_env)).data
    missing = [k for k in ("uns_support", "enable_etl4lm", "pro", "version") if k not in env]
    if "code_node_enabled" not in (env.get("workflow") or {}):
        missing.append("workflow.code_node_enabled")
    if missing:
        return Outcome("fail", f"后端返回给前端的平台基础配置缺少这些项：{', '.join(missing)}")
    return Outcome("pass", f"版本 {env['version']}，当前是{'商业版' if env['pro'] else '开源版'}")


@check("MDL-002", "probe", level="可选", group="deployment", needs=("MDL-007",), timeout=90)
async def etl4lm_parse(ctx):
    conf = await bisheng_settings.async_get_knowledge()
    if conf.loader_provider != "etl4lm" or not conf.etl4lm.url:
        return Outcome("disabled", f"没有使用 ETL4LM 文档解析服务（当前解析方式：{conf.loader_provider or '未设置'}）")
    from bisheng.knowledge.rag.pipeline.loader.etl4lm import Etl4lmLoader

    def parse() -> str:
        import fitz

        with tempfile.TemporaryDirectory(prefix=PREFIX) as tmp:
            path = os.path.join(tmp, f"{PREFIX}etl4lm.pdf")
            doc = fitz.open()
            doc.new_page().insert_text((72, 72), "BiSheng selfcheck 2026")
            doc.save(path)
            doc.close()
            options = {**conf.etl4lm.model_dump(), "timeout": 60}
            loader = Etl4lmLoader(file_path=path, file_metadata={}, file_extension="pdf", tmp_dir=tmp, **options)
            return "".join(d.page_content for d in loader.load())

    try:
        text = await asyncio.to_thread(parse)
    except Exception as e:
        return Outcome("fail", f"ETL4LM 文档解析服务（{conf.etl4lm.url}）解析测试文件失败：{_short(e)}")
    if not text.strip():
        return Outcome("fail", f"ETL4LM 文档解析服务（{conf.etl4lm.url}）解析测试文件后返回了空内容")
    return None


@check("MDL-007", "probe")
async def document_parser(ctx):
    conf = await bisheng_settings.async_get_knowledge()
    env = (await asyncio.to_thread(get_env)).data
    images = {"png", "jpg", "jpeg", "bmp"}
    provider = (conf.loader_provider or "").strip()
    if provider == "mineru_v4":
        if not conf.mineru_v4.api_url:
            return Outcome(
                "fail", "文档解析方式选了 MinerU v4，但「系统配置」里没有填它的服务地址 knowledges.mineru_v4.api_url"
            )
        key_env = conf.mineru_v4.api_key_env
        if not key_env:
            return Outcome(
                "fail",
                "文档解析方式选了 MinerU v4，但「系统配置」里没有填 knowledges.mineru_v4.api_key_env"
                "（存放 MinerU v4 API Key 的环境变量名）",
            )
        if not os.environ.get(key_env):
            return Outcome("fail", f"后台进程里的环境变量 {key_env}（MinerU v4 的 API Key）没有值")
    if not conf.image_parser_enabled:
        # Design §5 pitfall 8: an empty url means the built-in parser, a valid choice without OCR.
        if env.get("enable_etl4lm"):
            return Outcome("fail", "没有配置能识别图片的文档解析服务，但前端仍允许上传图片做解析")
        return Outcome(
            "pass",
            f"使用平台内置的文档解析（解析方式 {provider or '未设置'} 没有填写服务地址），不能识别图片和扫描件里的文字",
        )
    if not env.get("enable_etl4lm") or not images <= set(env.get("uns_support") or ()):
        return Outcome("fail", "已配置文档解析服务，但前端没有开放图片格式（png、jpg、jpeg、bmp）的上传")
    return Outcome("pass", f"文档解析服务：{provider}")


@check("MDL-012", "probe")
async def system_settings_yaml(ctx):
    import yaml

    row = await ConfigDao.aget_config(ConfigKeyEnum.INIT_DB)
    if row is None or not (row.value or "").strip():
        return Outcome("fail", "数据库里没有系统配置")
    try:
        conf = yaml.safe_load(row.value)
    except yaml.YAMLError as e:
        return Outcome("fail", f"系统配置的 YAML 格式有错：{str(e)[:200]}")
    if not isinstance(conf, dict):
        return Outcome("fail", "系统配置的最外层不是「名称: 值」的格式")
    problems = [f"系统配置缺少 {k} 段" for k in ("knowledges", "env", "workflow", "linsight") if k not in conf]
    if not problems and await bisheng_settings.aget_all_config() != conf:
        problems.append("缓存（Redis）里的系统配置和数据库里的不一致（缓存 100 秒后自动过期）")
    return _outcome(problems)


@check("MDL-029", "probe")
async def web_config(ctx):
    await ConfigDao.aget_config(ConfigKeyEnum.WEB_CONFIG)


@check("MDL-030", "probe", level="可选", group="pro")
async def sensitive_words(ctx):
    if not SensitiveWordPolicyService._is_bisheng_pro():
        return Outcome("disabled", "当前不是商业版，没有敏感词功能")
    if not SensitiveWordPolicyService.load_builtin_words():
        return Outcome("fail", "内置敏感词库是空的（镜像里缺少文件 sensitive_word/data/words.txt）")
    tenant_id = get_current_tenant_id() or ROOT_TENANT_ID
    problems, enabled = [], []
    for business in SensitiveWordBusinessType:
        policy = await SensitiveWordPolicyDao.aget_policy(tenant_id, business.value, "tenant", str(tenant_id))
        words = SensitiveWordPolicyService._resolve_words(policy)
        if not words:
            continue
        enabled.append(BUSINESS_TEXT.get(business.value, business.value))
        result = await asyncio.to_thread(SensitiveWordPolicyService.check_text, tenant_id, business, words[0])
        if not (result.enabled and result.hits):
            problems.append(f"「{enabled[-1]}」场景已开启，但词库里的词没有被识别出来")
    return _outcome(problems, f"已开启的场景：{'、'.join(enabled)}" if enabled else "没有开启任何场景")


# ---- system model settings ----------------------------------------------------


@check("MDL-003", "probe", timeout=150)
async def online_llm(ctx):
    return await _probe_online(ctx, {LLMModelType.LLM.value}, "对话模型", missing_status="fail")


@check("MDL-004", "probe", timeout=150)
async def online_embedding(ctx):
    return await _probe_online(ctx, {LLMModelType.EMBEDDING.value}, "Embedding 模型", missing_status="fail")


@check("MDL-022", "probe", level="可选", group="optional_models", timeout=150)
async def online_rerank(ctx):
    return await _probe_online(ctx, {LLMModelType.RERANK.value}, "Rerank 模型", missing_status="disabled")


async def _diagnose_tenant() -> list[str]:
    result = await diagnose_system_model_settings()
    problems = []
    for section in result["sections"]:
        label = SECTION_TEXT[section["key"]]
        if section["fallback_blocked"]:
            problems.append(f"「{label}」的设置读取失败")
        for ref in section["references"]:
            if ref["status"] != "available":
                slot = _slot_text(section["key"], ref["slot_key"])
                problems.append(f"{slot}选的模型{_model_text(ref)}{STATUS_TEXT[ref['status']]}")
    for key, fields in REQUIRED_SLOTS.items():
        config = await _config(key)
        problems += [f"{_slot_text(key, name)}没有选择模型" for name in fields if not getattr(config, name)]
    return problems


@check("MDL-005", "probe", needs=("MDL-003", "MDL-004"))
async def system_model_settings(ctx):
    problems = await _diagnose_tenant()
    if bisheng_settings.multi_tenant.enabled:
        from bisheng.selfcheck.domain.checks.app.common import tenant_names

        children = await TenantDao.aget_children_ids_active()
        names = await tenant_names(children)
        for tenant_id in children:
            with tenant_execution_scope(tenant_id):
                problems += [f"租户「{names[tenant_id]}」：{p}" for p in await _diagnose_tenant()]
    return _outcome(problems)


@check("MDL-006", "probe", needs=("MDL-004",))
async def knowledge_embedding(ctx):
    raw = await get_model_default_read_runtime().aget_default("knowledge_llm")
    if raw.fallback_blocked:
        return Outcome("fail", "「知识库模型」的设置读取失败")
    config = MODEL_DEFAULT_SCHEMAS["knowledge_llm"].model_validate_json(raw.payload_json)
    return await _slot_check(
        ctx,
        "knowledge_llm",
        "embedding_model_id",
        "知识库默认 embedding 模型",
        config.embedding_model_id,
        required=True,
    )


@check("MDL-008", "probe", needs=("MDL-003",), timeout=90)
async def workbench_models(ctx):
    config = await _config("linsight_llm")
    if not config.models:
        return Outcome("fail", "工作台没有可选的对话模型")
    ids = [str(m.id) for m in config.models]
    if not config.chat_default_model_id:
        return Outcome("fail", "工作台没有选择日常模式默认模型")
    if str(config.chat_default_model_id) not in ids:
        return Outcome("fail", "日常模式默认模型不在工作台的可选模型列表里")
    problems = await _check_models(ctx, "linsight_llm", [f"models.{i}.id" for i in ids], "工作台可选模型")
    if not problems and ctx.bot is not None:
        from bisheng.dsh.domain.services.model_catalog import user_workbench_models

        if not await user_workbench_models(ctx.bot.user_id):
            problems.append("自检账号（普通用户）在工作台看不到任何模型")
    return _outcome(problems)


@check("MDL-009", "probe", needs=("MDL-008",))
async def linsight_model(ctx):
    linsight, *_ = await WorkStationService.get_linsight_config_with_meta()
    if linsight is not None and not linsight.linsight_entry:
        return Outcome("pass", "深度研究入口已关闭，没有检查深度研究默认模型")
    config = await _config("linsight_llm")
    model_id = config.linsight_default_model_id
    if not model_id:
        return Outcome("fail", "工作台没有选择深度研究默认模型")
    if str(model_id) not in {str(m.id) for m in config.models or ()}:
        return Outcome("fail", "深度研究默认模型不在工作台的可选模型列表里")
    return _outcome(await _check_models(ctx, "linsight_llm", ["linsight_default_model_id"], "深度研究默认模型"))


@check("MDL-010", "probe", needs=("MDL-003",), timeout=90)
async def assistant_models(ctx):
    config = await _config("assistant_llm")
    items = [item for item in config.llm_list or () if item.model_id]
    if not items:
        return Outcome("fail", "「助手模型」里没有添加助手推理模型")
    if not any(item.default for item in items):
        return Outcome("fail", "助手推理模型里没有设为默认的模型")
    slots = [f"llm_list.{item.model_id}.model_id" for item in items]
    return _outcome(await _check_models(ctx, "assistant_llm", slots, "助手推理模型"))


@check("MDL-011", "probe", needs=("MDL-003",))
async def workflow_model(ctx):
    config = await _config("workflow_llm")
    return await _slot_check(ctx, "workflow_llm", "model_id", "工作流默认模型", config.model_id, required=True)


@check("MDL-013", "probe", needs=("MDL-008",))
async def workbench_pages(ctx):
    _, _, _, _, is_fallback = await WorkStationService.get_daily_chat_config_with_meta()
    await WorkStationService.get_linsight_config_with_meta()
    await WorkStationService.get_subscription_config_with_meta()
    await WorkStationService.get_knowledge_space_config_with_meta()
    if is_fallback:
        return Outcome("fail", "工作台的日常对话配置从未保存过，现在用的是内置默认配置")
    return None


@check("MDL-014", "probe", level="可选", group="default_off", needs=("MDL-003",))
async def knowledge_abstract_model(ctx):
    config = await _config("knowledge_llm")
    if not (config.abstract_enabled or config.auto_tag_enabled):
        return Outcome("disabled", "文件摘要和自动标签都已关闭")
    return await _slot_check(
        ctx,
        "knowledge_llm",
        "extract_title_model_id",
        "文件摘要/标签生成模型",
        config.extract_title_model_id,
        required=True,
    )


@check("MDL-015", "probe", level="可选", group="optional_models")
async def knowledge_asr_model(ctx):
    env = (await asyncio.to_thread(get_env)).data
    if not env.get("enable_media_upload"):
        return Outcome("disabled", "「系统配置」里关闭了音视频上传（env.enable_media_upload），不需要转写模型")
    config = await _config("knowledge_llm")
    return await _slot_check(
        ctx, "knowledge_llm", "asr_model_id", "知识库的语音转文字（ASR）模型", config.asr_model_id, required=False
    )


def _red_png() -> str:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (255, 0, 0)).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


@check("MDL-016", "probe", level="可选", group="optional_models", needs=("MDL-003",), timeout=60)
async def image_read_model(ctx):
    from langchain_core.messages import HumanMessage

    config = await _config("linsight_llm")
    model_id = config.image_read_model.id if config.image_read_model else None
    if not model_id:
        return Outcome("disabled", "没有选择图片读取模型，此功能未启用")
    # A text probe cannot tell whether the model accepts images: the one call sends a small picture.
    problems = await _check_models(ctx, "linsight_llm", ["image_read_model.id"], "图片读取模型", call=False)
    if problems:
        return _outcome(problems)
    llm = await LLMService.get_bisheng_llm(
        model_id=int(model_id),
        streaming=False,
        app_id=ApplicationTypeEnum.MODEL_TEST.value,
        app_name=ApplicationTypeEnum.MODEL_TEST.value,
        app_type=ApplicationTypeEnum.MODEL_TEST,
        user_id=ctx.bot.user_id if ctx.bot else 1,
    )
    message = HumanMessage(
        content=[
            {"type": "text", "text": "这张图片是什么颜色？只回答颜色。"},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_red_png()}"}},
        ]
    )
    try:
        reply = await llm.ainvoke([message])
    except Exception as e:
        return Outcome("fail", f"图片读取模型不接受图片：{_short(e)}")
    if not str(reply.content).strip():
        return Outcome("fail", "图片读取模型对测试图片返回了空内容")
    return None


@check("MDL-017", "probe", level="可选", group="optional_models", needs=("MDL-008",))
async def memory_model(ctx):
    if not (await aget_memory_config()).auto_consolidation_enabled:
        return Outcome("disabled", "「系统配置」里关闭了记忆自动整理（memory.auto_consolidation_enabled）")
    config = await _config("linsight_llm")
    if config.memory_llm and config.memory_llm.id:
        return _outcome(await _check_models(ctx, "linsight_llm", ["memory_llm.id"], "记忆整理模型"))
    if not config.models:
        return Outcome("fail", "没有选择记忆整理模型，工作台也没有可选对话模型可以代替")
    # Same fallback as consolidation_model.resolve_memory_model_id: the first daily-chat model.
    first = str(config.models[0].id)
    problems = await _check_models(ctx, "linsight_llm", [f"models.{first}.id"], "记忆整理模型（第一个可选对话模型）")
    return _outcome(problems, "没有单独选择记忆整理模型，使用工作台第一个对话模型")


@check("MDL-018", "probe", level="可选", group="optional_models", needs=("MDL-003",))
async def assistant_auto_model(ctx):
    config = await _config("assistant_llm")
    model_id = config.auto_llm.model_id if config.auto_llm else None
    return await _slot_check(
        ctx, "assistant_llm", "auto_llm.model_id", "助手画像自动优化模型", model_id, required=False
    )


@check("MDL-019", "probe", needs=("MDL-003",))
async def evaluation_model(ctx):
    config = await _config("evaluation_llm")
    return await _slot_check(ctx, "evaluation_llm", "model_id", "评测功能默认模型", config.model_id, required=True)


@check("MDL-024", "probe", needs=("MDL-003",))
async def qa_similar_model(ctx):
    config = await _config("knowledge_llm")
    return await _slot_check(
        ctx, "knowledge_llm", "qa_similar_model_id", "QA知识库相似问模型", config.qa_similar_model_id, required=True
    )


@check("MDL-025", "probe", level="可选", group="optional_models", needs=("MDL-008",))
async def chat_title_model(ctx):
    config = await _config("linsight_llm")
    if not (config.chat_title_llm and config.chat_title_llm.id):
        return Outcome("pass", "没有单独选择会话标题生成模型，工作台用日常模式默认对话模型生成标题")
    return _outcome(await _check_models(ctx, "linsight_llm", ["chat_title_llm.id"], "会话标题生成模型"))


@check("MDL-026", "probe", level="可选", group="optional_models")
async def workbench_asr_model(ctx):
    config = await _config("linsight_llm")
    model_id = config.asr_model.id if config.asr_model else None
    return await _slot_check(
        ctx, "linsight_llm", "asr_model.id", "工作台的语音转文字（ASR）模型", model_id, required=False
    )


@check("MDL-027", "probe", level="可选", group="optional_models", needs=("MDL-026",))
async def workbench_realtime_asr(ctx):
    config = await _config("linsight_llm")
    model_id = config.asr_model.id if config.asr_model else None
    if not model_id:
        return Outcome("disabled", "没有选择工作台的语音转文字（ASR）模型")
    with bypass_tenant_filter():
        model = await LLMDao.aget_model_by_id(int(model_id))
    if model is None or model.model_type != LLMModelType.ASR_RT.value:
        return Outcome("disabled", "工作台的语音转文字模型不是实时语音识别模型，不检查实时语音")
    # _invoke_model_probe drives an asr_rt model through its streaming connection.
    problems = await _check_models(ctx, "linsight_llm", ["asr_model.id"], "实时语音识别模型")
    note = (
        "实时语音识别模型能调通。浏览器到平台的实时连接（WebSocket）自检看不到，"
        "请在工作台试一次语音输入；连不上时检查「系统配置」里的 env.websocket_url"
    )
    return _outcome(problems, note)


@check("MDL-028", "probe", level="可选", group="optional_models")
async def workbench_tts_model(ctx):
    config = await _config("linsight_llm")
    model_id = config.tts_model.id if config.tts_model else None
    return await _slot_check(
        ctx, "linsight_llm", "tts_model.id", "工作台的文字转语音（TTS）模型", model_id, required=False
    )


# ---- smoke --------------------------------------------------------------------


@check("MDL-020", "smoke", needs=("MDL-008", "WS-011"))
async def daily_chat(ctx):
    """WS-011 already sends a daily chat as the bot; a second send would only double the model calls.
    When WS-011 fails, the executor skips this item with that reason."""
    from bisheng.selfcheck.domain import checklist

    return Outcome("pass", f"日常对话已在「{checklist.items()['WS-011']['title']}」这一项里验证过")


@check("MDL-021", "smoke", needs=("MDL-013",))
async def config_save_validation(ctx):
    """Run the checks a save would run, without the save: writing back would turn inherited
    tenant config into owned config (design §5 pitfall 3) and lock the live row."""
    from bisheng.api.v1.schemas import WorkstationConfig

    problems = []
    repository = ModelDefaultRepository()
    async with get_async_db_session() as session:
        for key in MODEL_DEFAULT_SCHEMAS:
            own = await repository.aget_own(session, key)
            if own is None:
                continue
            try:
                config = ModelDefaultApplication._config(key, json.loads(own.payload_json), own)
                references = extract_model_default_references(key, config)
                ids = tuple(int(r.target.target_id) for r in references)
                states = await repository.aread_slot_models(session, ids)
                require_callable_default_models(
                    key, [r for r in references if int(r.target.target_id) in states], states
                )
            except Exception as e:
                problems.append(f"{SECTION_TEXT[key]}按当前内容保存会失败：{_short(e)}")
    daily, *_ = await WorkStationService.get_daily_chat_config_with_meta()
    try:
        WorkstationConfig.model_validate(daily.model_dump(by_alias=True))
    except Exception as e:
        problems.append(f"日常对话配置按当前内容保存会失败：{_short(e)}")
    return _outcome(problems)


async def _leftover_form_workflows(user_id: int) -> list[str]:
    async with get_async_db_session() as session:
        rows = await session.exec(
            select(Flow.id, Flow.name).where(
                Flow.user_id == user_id, Flow.is_delete == 0, Flow.name.like(f"{PREFIX}%{FORM_VAR_SUFFIX}")
            )
        )
        return [row.id for row in rows.all() if is_run_name(row.name) and row.name.endswith(FORM_VAR_SUFFIX)]


@check("MDL-031", "smoke")
async def form_variables(ctx):
    bot = ctx.bot
    request = Request(scope={"type": "http", "headers": []})
    # shortcut: leftovers of a crashed run are removed here, not by a sweeper: the sweep runs while
    # selfcheck_bot is disabled and cannot pass the workflow permission check; MDL-031 runs every time.
    for flow_id in await _leftover_form_workflows(bot.user_id):
        await FlowService.delete_workflow(request, bot, flow_id)

    name = f"{ctx.prefix}{FORM_VAR_SUFFIX}"
    flow = (
        await FlowService.create_workflow(request, bot, FlowCreate(name=name, data={"nodes": [], "edges": []}))
    ).data

    async def remove_workflow():
        await FlowService.delete_workflow(request, bot, flow.id)
        return "工作流只能软删除，已从列表中移除"

    ctx.register_cleanup("workflow", name, remove_workflow)
    node_id = f"{ctx.prefix}_node"
    saved = await VariableService.save(
        bot,
        VariableInput(
            flow_id=flow.id,
            version_id=flow.version_id,
            node_id=node_id,
            variable_name=ctx.prefix,
            value_type=1,
            value="x",
        ),
    )
    try:
        rows = await VariableService.list(bot, flow.id, flow.version_id, node_id)
        if not any(row["id"] == saved["id"] and row["value"] == "x" for row in rows):
            return Outcome("fail", "保存的表单变量查询不到", failed_step="查询变量")
    finally:
        await VariableService.delete(bot, saved["id"])
    try:
        remaining = await VariableService.list(bot, flow.id, flow.version_id, node_id)
    except HTTPException as e:
        return Outcome("fail", f"删除后查询变量失败：{e.detail}", failed_step="删除变量")
    if remaining:
        return Outcome("fail", "删除后表单变量仍然存在", failed_step="删除变量")
    return None
