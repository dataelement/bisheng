"""Configuration of workbench features: information service, image model, IM forwarding, credits."""

import asyncio
import base64
import contextvars
import io
from urllib.parse import urlparse

from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.registry import Outcome, check

SUBSCRIPTION_MENU = "subscription"
IMAGE_TEXT = "SELFCHECK"
CONNECT_TIMEOUT = 5


# ---- adapters (tests replace these) -------------------------------------------


def information_conf():
    from bisheng.common.services.config_service import settings

    return settings.get_intelligence_center_conf()


async def list_one_information_source() -> None:
    from bisheng.core.external.bisheng_information_client.bisheng_information_manager import (
        get_bisheng_information_client,
    )
    from bisheng.core.external.bisheng_information_client.client import BusinessType

    client = await get_bisheng_information_client()
    await client.list_information_sources(BusinessType.WEBSITE, page=1, page_size=1)


async def channel_open(bot) -> bool:
    """Ordinary users see the channel feature when the default role has the subscription menu."""
    return bot is None or await c.has_menu(bot, SUBSCRIPTION_MENU)


async def image_model(user_id: int):
    """The image reading model, or None when it is not configured."""
    from bisheng.common.image_view.loop import image_view_configured, resolve_image_view_llm

    if not await image_view_configured():
        return None
    return await resolve_image_view_llm(user_id=user_id)


def cofco_conf():
    from bisheng.common.services.config_service import settings

    return settings.get_cofco_forwarding_conf()


async def can_connect(host: str, port: int) -> str | None:
    """None when a TCP connection opens, else the error text."""
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), CONNECT_TIMEOUT)
    except (OSError, TimeoutError) as e:
        return f"{type(e).__name__}: {e}"
    writer.close()
    return None


def credit_billing_enabled() -> bool:
    from bisheng.common.services.config_service import settings

    return bool(settings.credit_billing.enabled)


async def admit_daily_chat(bot, model_id: str) -> None:
    """The admission a workbench daily-chat round passes, as the bot; writes no ledger entry."""
    from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
    from bisheng.dsh.domain.services.chat_credits import admit_round
    from bisheng.llm.domain import LLMService

    model = await LLMService.get_bisheng_llm(
        model_id=int(model_id),
        app_id=ApplicationTypeEnum.DAILY_CHAT.value,
        app_name=ApplicationTypeEnum.DAILY_CHAT.value,
        app_type=ApplicationTypeEnum.DAILY_CHAT,
        user_id=bot.user_id,
    )
    # admit_round marks its context as admitted; a copied context keeps that mark out of this run.
    await asyncio.create_task(admit_round(model), context=contextvars.copy_context())


# ---- checks -----------------------------------------------------------------------


@check("WS-006", tier="probe")
async def ws_006_information_service(ctx):
    from bisheng.common.errcode.channel import BishengInformationUnAuthorizedError

    if not await channel_open(ctx.bot):
        return Outcome("disabled", "默认角色没有「订阅」菜单, 普通用户不使用频道功能, 本项没有检查。")
    conf = information_conf()
    if not conf.is_configured():
        return Outcome("fail", "频道订阅服务没有配置: 系统配置 information_conf 里缺少服务地址或 API key。", "配置")
    try:
        await list_one_information_source()
    except BishengInformationUnAuthorizedError:
        return Outcome("fail", f"频道订阅服务 {conf.base_url} 拒绝了系统配置里的 API key。", "API key")
    except Exception as e:
        return Outcome(
            "fail",
            f"后端服务连不上频道订阅服务 {conf.base_url}: {c.first_line(str(e))}",
            "连通",
        )
    return None


def _png_with(text: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (480, 120), "white")
    ImageDraw.Draw(image).text((20, 30), text, fill="black", font=ImageFont.load_default(size=56))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@check("WS-007", tier="probe", level="可选", group="optional_models", timeout=60)
async def ws_007_image_model(ctx):
    from langchain_core.messages import HumanMessage

    llm = await image_model(ctx.bot.user_id if ctx.bot else 1)
    if llm is None:
        return Outcome(
            "disabled", "没有设置「图像读取模型」。需要时到「模型 → 系统模型设置 → 用户可选模型」选一个支持看图的模型。"
        )
    data_url = "data:image/png;base64," + base64.b64encode(_png_with(IMAGE_TEXT)).decode()
    message = HumanMessage(
        content=[
            {"type": "text", "text": "图片里写的英文单词是什么? 只回答这个单词。"},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]
    )
    answer = await llm.ainvoke([message])
    if IMAGE_TEXT not in str(getattr(answer, "content", answer)).upper():
        return Outcome(
            "fail",
            f"「图像读取模型」没有认出测试图片里的文字 {IMAGE_TEXT}，这个模型可能不支持看图。",  # noqa: RUF001
            "看图",
        )
    return None


@check("WS-009", tier="probe", level="可选", group="external_services")
async def ws_009_im_forwarding(ctx):
    conf = cofco_conf()
    if not conf.enabled:
        return Outcome("disabled", "没有开启站内信转发到客户 IM(in_app_message_forwarding.cofco.enabled)。")
    missing = [key for key in ("api_base", "app_id", "secret", "bisheng_inbox_url") if not getattr(conf, key, None)]
    if missing:
        return Outcome(
            "fail",
            f"站内信转发已开启，但系统配置 in_app_message_forwarding.cofco 里没有填写 {'、'.join(missing)}。",  # noqa: RUF001
            "配置",
        )
    url = urlparse(conf.api_base)
    if not url.hostname:
        return Outcome(
            "fail",
            f"系统配置 in_app_message_forwarding.cofco.api_base 里的企业 IM 网关地址无效: {conf.api_base}",
            "配置",
        )
    error = await can_connect(url.hostname, url.port or (443 if url.scheme == "https" else 80))
    if error:
        return Outcome(
            "fail",
            f"后端服务连不上企业 IM 网关 {conf.api_base}: {error}",
            "连通",
        )
    return None


@check("WS-010", tier="probe", level="可选", group="credits_quota")
async def ws_010_credit_admission(ctx):
    from bisheng.common.errcode.base import BaseErrorCode

    if not credit_billing_enabled():
        return Outcome("pass", "积分计费未开启(credit_billing.enabled=false), 对话不受积分限制")
    if ctx.bot is None:
        return Outcome("fail", "自检账号不可用, 无法以普通用户身份检查积分额度。", "准备")
    model, _ = await c.default_models()
    if not model:
        return Outcome(
            "fail", "没有设置默认模型。请到「模型 → 系统模型设置 → 用户可选模型」的「默认模型」中选择。", "准备"
        )
    try:
        await admit_daily_chat(ctx.bot, model)
    except BaseErrorCode as e:
        return Outcome(
            "fail",
            f"普通用户用默认模型对话时被积分拦下: {e.message}",
            "积分准入",
        )
    return None
