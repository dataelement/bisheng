import json
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Any, Self, Union

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LangSmithParams, LanguageModelInput
from langchain_core.language_models.chat_models import agenerate_from_stream, generate_from_stream
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from loguru import logger
from pydantic import Field

from bisheng.common.errcode.server import (
    InitLlmError,
    LlmModelConfigDeletedError,
    LlmModelOfflineError,
    LlmModelTypeError,
    LlmProviderDeletedError,
    NoLlmModelConfigError,
)
from bisheng.common.services.failure_context import failure_boundary
from bisheng.core.ai import (
    AzureChatOpenAI,
    ChatAnthropic,
    ChatMinimax,
    ChatMoonshot,
    ChatOllama,
    ChatOpenAICompatible,
    ChatOpenAIReasoning,
    ChatQwen,
    ChatVoiceEngine,
    ChatZhipuAI,
)
from bisheng.core.ai.llm.custom_chat_deepseek import CustomChatDeepSeek
from bisheng.dsh.domain.services.chat_credits import (
    account_async,
    account_async_stream,
    account_sync,
    account_sync_stream,
)
from bisheng.llm.domain.const import LLMModelType, LLMServerType
from bisheng.llm.domain.models import LLMModel, LLMServer
from bisheng.llm.domain.services.privacy_model_call import PrivacyChatStream, PrivacyModelCall
from bisheng.llm.domain.services.privacy_settings import SKIP_SETTING, amodel_privacy, model_privacy

from ..utils import (
    normalize_reasoning_content,
    usable_proxy_url,
    wrapper_bisheng_model_generator,
    wrapper_bisheng_model_generator_async,
    wrapper_bisheng_model_limit_check,
    wrapper_bisheng_model_limit_check_async,
)
from .base import BishengBase
from .context_overflow import as_context_overflow
from .response_validation import validate_astream, validate_result, validate_stream


def _get_user_kwargs(model_config: dict) -> dict:
    user_kwargs = model_config.get("user_kwargs", {})
    if isinstance(user_kwargs, str) and user_kwargs:
        user_kwargs = json.loads(user_kwargs)
    result = dict(user_kwargs) if user_kwargs else {}
    # A capability declaration is not an SDK constructor parameter.
    result.pop("reasoning_efforts", None)
    return result


def _assert_ascii_http_header_values(params: dict) -> None:
    """httpx encodes request headers as ASCII. A non-ASCII api_key becomes
    ``Authorization: Bearer <key>`` and crashes at request time with
    UnicodeEncodeError at position 7-N (``Bearer `` is 7 characters).
    Fail at client init so the agent does not surface a raw codec error.
    """
    suspects: list[tuple[str, Any]] = [
        ("api_key", params.get("api_key") or params.get("openai_api_key")),
        ("organization", params.get("organization") or params.get("openai_organization")),
    ]
    for header_key in ("default_headers", "extra_headers"):
        headers = params.get(header_key)
        if isinstance(headers, dict):
            for name, value in headers.items():
                suspects.append((f"{header_key}.{name}", value))

    for field, value in suspects:
        if value is None:
            continue
        text = value if isinstance(value, str) else str(value)
        if not text:
            continue
        try:
            text.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValueError(
                f"LLM HTTP header field {field} contains non-ASCII characters "
                "(httpx requires ASCII; Authorization is 'Bearer ' + api_key). "
                "Fix the model provider API key or default_headers in model management."
            ) from exc


# Attention needs to be paid to the priority of the initialization parameters. Instantiation Incoming Highest -> The following configurations of the front-end interface -> Advanced parameters of the front-end interface have the lowest priority
def _get_ollama_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params["base_url"] = server_config.get("base_url", "").rstrip("/")
    # some bugs
    params["stream"] = params.pop("streaming", True)
    if params.get("max_tokens"):
        params["num_ctx"] = params.pop("max_tokens", None)

    # User advanced custom configuration
    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


def _get_xinference_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params = _get_openai_params(params, server_config, model_config)
    if not params.get("api_key", None):
        params["api_key"] = "Empty"

    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


def _get_openai_params(params: dict, server_config: dict, model_config: dict) -> dict:
    if server_config:
        params.update(
            {
                "api_key": server_config.get("openai_api_key") or server_config.get("api_key") or "empty",
                "base_url": server_config.get("openai_api_base") or server_config.get("base_url"),
            }
        )
        params["base_url"] = params["base_url"].rstrip("/") if params["base_url"] else ""
    proxy = usable_proxy_url(server_config.get("openai_proxy") if server_config else None)
    if proxy:
        params["openai_proxy"] = proxy
    params["stream_usage"] = True

    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


def _get_deepseek_params(params: dict, server_config: dict, model_config: dict) -> dict:
    if server_config:
        params.update(
            {
                "api_key": server_config.get("openai_api_key") or server_config.get("api_key") or "empty",
                "api_base": server_config.get("openai_api_base") or server_config.get("base_url"),
            }
        )
        params["api_base"] = params["api_base"].rstrip("/")
    proxy = usable_proxy_url(server_config.get("openai_proxy") if server_config else None)
    if proxy:
        params["openai_proxy"] = proxy
    params["stream_usage"] = True

    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


def _get_azure_openai_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params.update(
        {
            "azure_endpoint": server_config.get("azure_endpoint").rstrip("/"),
            "openai_api_key": server_config.get("openai_api_key"),
            "openai_api_version": server_config.get("openai_api_version"),
            "azure_deployment": params.pop("model"),
            "stream_usage": True,
        }
    )

    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


def _get_qwen_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params = _get_openai_params(params, server_config, model_config)
    params["base_url"] = params.get("base_url") or "https://dashscope.aliyuncs.com/compatible-mode/v1"
    # Copy: the popped dict can be the stored model config itself, and writing
    # the derived flags into it would mutate the ORM row (DSH fix).
    extra_body = dict(params.pop("extra_body", {}) or params.pop("model_kwargs", {}))

    extra_body["enable_search"] = model_config.get("enable_web_search", False)

    if params.get("streaming"):
        extra_body["incremental_output"] = True

    params["extra_body"] = extra_body

    return params


def _get_tencent_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params = _get_openai_params(params, server_config, model_config)
    extra_body = dict(params.pop("extra_body", {}) or {})
    # Hunyuan's OpenAI-compatible endpoint names its search switch
    # `enable_enhancement`; the model-level web search toggle drives it.
    extra_body["enable_enhancement"] = model_config.get("enable_web_search", False)
    params["extra_body"] = extra_body
    return params


def _get_minimax_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params = _get_openai_params(params, server_config, model_config)
    # Built-in web search toggle is consumed by ChatMinimax to inject the tool.
    params["enable_web_search"] = model_config.get("enable_web_search", False)
    return params


def _get_moonshot_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params = _get_openai_params(params, server_config, model_config)
    # ChatMoonshot consumes this to advertise the $web_search builtin tool.
    params["enable_web_search"] = model_config.get("enable_web_search", False)
    # The web-search tool-call feedback loop requires non-streaming inner calls.
    params["streaming"] = False
    return params


def _get_anthropic_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params.update(server_config)

    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


def _get_zhipu_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params["zhipuai_api_key"] = server_config.get("openai_api_key")
    params["zhipuai_api_base"] = server_config.get("openai_api_base").rstrip("/")
    if "chat/completions" not in params["zhipuai_api_base"]:
        params["zhipuai_api_base"] = f"{params['zhipuai_api_base'].rstrip('/')}/chat/completions"

    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


def _get_spark_params(params: dict, server_config: dict, model_config: dict) -> dict:
    params.update(
        {
            "api_key": f"{server_config.get('api_key')}:{server_config.get('api_secret')}",
            "base_url": server_config.get("openai_api_base").rstrip("/"),
        }
    )

    user_kwargs = _get_user_kwargs(model_config)
    user_kwargs.update(params)
    return user_kwargs


_llm_node_type: dict = {
    # Open source inference framework
    LLMServerType.OLLAMA.value: {"client": ChatOllama, "params_handler": _get_ollama_params},
    LLMServerType.XINFERENCE.value: {"client": ChatOpenAIReasoning, "params_handler": _get_xinference_params},
    LLMServerType.LLAMACPP.value: {"client": ChatOpenAIReasoning, "params_handler": _get_openai_params},
    LLMServerType.VLLM.value: {"client": ChatOpenAIReasoning, "params_handler": _get_openai_params},
    # OfficalapiSERVICES
    LLMServerType.OPENAI.value: {"client": ChatOpenAIReasoning, "params_handler": _get_openai_params},
    LLMServerType.AZURE_OPENAI.value: {"client": AzureChatOpenAI, "params_handler": _get_azure_openai_params},
    LLMServerType.QWEN.value: {"client": ChatQwen, "params_handler": _get_qwen_params},
    LLMServerType.QIAN_FAN.value: {"client": ChatOpenAICompatible, "params_handler": _get_openai_params},
    LLMServerType.ZHIPU.value: {"client": ChatZhipuAI, "params_handler": _get_zhipu_params},
    LLMServerType.MINIMAX.value: {"client": ChatMinimax, "params_handler": _get_minimax_params},
    LLMServerType.ANTHROPIC.value: {"client": ChatAnthropic, "params_handler": _get_anthropic_params},
    LLMServerType.DEEPSEEK.value: {"client": CustomChatDeepSeek, "params_handler": _get_deepseek_params},
    LLMServerType.SPARK.value: {"client": ChatOpenAICompatible, "params_handler": _get_spark_params},
    LLMServerType.TENCENT.value: {"client": ChatOpenAICompatible, "params_handler": _get_tencent_params},
    LLMServerType.MOONSHOT.value: {"client": ChatMoonshot, "params_handler": _get_moonshot_params},
    LLMServerType.VOLCENGINE.value: {"client": ChatVoiceEngine, "params_handler": _get_openai_params},
    LLMServerType.SILICON.value: {"client": ChatOpenAICompatible, "params_handler": _get_openai_params},
    LLMServerType.MIND_IE.value: {"client": ChatOpenAICompatible, "params_handler": _get_openai_params},
    # Generic OpenAI-protocol servers: send max_tokens, which older third-party servers still require
    LLMServerType.OPENAI_COMPATIBLE.value: {"client": ChatOpenAICompatible, "params_handler": _get_openai_params},
}


# Request-body fragments that switch a model's thinking off, keyed by provider.
# Only switches the provider is known to read are listed; every other provider
# gets nothing (an unknown field can make a strict API reject the request).
# Inference servers render the model's own chat template, so the switch is a
# template variable; the two names cover the DeepSeek (`thinking`) and Qwen3 /
# GLM (`enable_thinking`) templates — a template ignores variables it never reads.
_CHAT_TEMPLATE_THINKING_OFF: dict = {"chat_template_kwargs": {"thinking": False, "enable_thinking": False}}
_THINKING_OFF_EXTRA_BODY: dict = {
    LLMServerType.VLLM.value: _CHAT_TEMPLATE_THINKING_OFF,
    LLMServerType.LLAMACPP.value: _CHAT_TEMPLATE_THINKING_OFF,
    LLMServerType.XINFERENCE.value: _CHAT_TEMPLATE_THINKING_OFF,
    LLMServerType.MIND_IE.value: _CHAT_TEMPLATE_THINKING_OFF,
    LLMServerType.OPENAI_COMPATIBLE.value: _CHAT_TEMPLATE_THINKING_OFF,
    LLMServerType.QWEN.value: {"enable_thinking": False},
    LLMServerType.SILICON.value: {"enable_thinking": False},
    LLMServerType.VOLCENGINE.value: {"thinking": {"type": "disabled"}},
}


def thinking_off_extra_body(server_type: str, current: dict | None) -> dict | None:
    """Return ``current`` merged with the provider's thinking-off switch, or None.

    ``extra_body`` passed at call time REPLACES the client's own (langchain-openai
    builds the payload as ``{**defaults, **kwargs}``), so the client's existing
    body — e.g. Qwen's ``enable_search`` — is carried over rather than dropped.
    """
    fragment = _THINKING_OFF_EXTRA_BODY.get(server_type)
    if not fragment:
        return None
    merged = dict(current or {})
    for key, value in fragment.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = dict(value) if isinstance(value, dict) else value
    return merged


def _raise_as_context_overflow(exc: Exception) -> None:
    """Re-raise a provider's context-window rejection as ``ContextOverflowError``.

    Runs inside the decorated call so the status wrapper sees the converted type
    and leaves the model's health alone (design.md decisions 5 and 6). Returns
    normally for any other error; the caller then re-raises it unchanged.
    """
    overflow = as_context_overflow(exc)
    if overflow is None:
        return
    if overflow is exc:
        raise exc
    raise overflow from exc


class BishengLLM(BishengBase, BaseChatModel):
    """
    Use the llm model that has been launched in model management
    """

    streaming: bool | None = Field(default=None, description="Whether to use streaming output", alias="stream")
    temperature: float | None = Field(default=None, description="Model Generated Temperature")
    prefer_model_temperature: bool = Field(
        default=False,
        exclude=True,
        description="Let a temperature in the model's advanced parameters win over the one passed in",
    )
    # DSH: overrides retries for this client only, never the stored provider config.
    max_retries: int | None = Field(default=None, ge=0, description="Per-instance client retry override")

    llm: BaseChatModel | None = Field(default=None)
    workbench_selection: bool = Field(default=False, exclude=True)

    @classmethod
    async def get_bisheng_llm(cls, **kwargs) -> Self:
        return await cls.get_class_instance(**kwargs)

    def thinking_off_kwargs(self) -> dict:
        """Call-time kwargs that ask this model to answer without thinking.

        For short utility calls (conversation titles) where reasoning only adds
        latency. Empty when the provider has no known switch.
        """
        server_info = getattr(self, "server_info", None)
        if not server_info or not self.llm:
            return {}
        extra_body = thinking_off_extra_body(server_info.type, getattr(self.llm, "extra_body", None))
        return {"extra_body": extra_body} if extra_body is not None else {}

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.model_id = kwargs.get("model_id")
        if not self.model_id:
            raise NoLlmModelConfigError()

        if "model_info" in kwargs and "server_info" in kwargs:
            # Description is fromclass methodInitialized No need to query the database again
            self._init_client(model_info=kwargs.pop("model_info"), server_info=kwargs.pop("server_info"), **kwargs)
        else:
            model_info, server_info = self.get_model_server_info_sync(self.model_id)
            self._init_client(model_info, server_info, **kwargs)

    def _init_client(self, model_info: LLMModel, server_info: LLMServer, **kwargs):
        ignore_online = kwargs.get("ignore_online", False)
        self.temperature = kwargs.get("temperature", 1)
        self.streaming = kwargs.get("streaming", None)

        if not model_info:
            raise LlmModelConfigDeletedError()
        if not server_info:
            raise LlmProviderDeletedError()
        if model_info.model_type != LLMModelType.LLM.value:
            raise LlmModelTypeError(model_type=model_info.model_type)
        if not ignore_online and not model_info.online:
            raise LlmModelOfflineError(server_name=server_info.name, model_name=model_info.model_name)

        logger.debug(f"init_bisheng_llm: server_id: {server_info.id}, model_id: {model_info.id}")
        self.model_info = model_info
        self.model_name = model_info.model_name
        self.server_info = server_info

        class_object = self._get_llm_class(server_info.type)
        params = self._get_llm_params(server_info, model_info)
        if server_info.type in {LLMServerType.OPENAI.value, LLMServerType.AZURE_OPENAI.value}:
            # BishengLLM exposes chat calls; native Responses uses its own request path.
            params["use_responses_api"] = False
        if self.max_retries is not None:
            # Override only this client's parameters; never update the ORM config.
            params["max_retries"] = self.max_retries
        try:
            self.llm = class_object(**params)
        except Exception as e:
            logger.exception("init bisheng llm error")
            raise InitLlmError(exception=e)

    @staticmethod
    def _get_llm_class(server_type: str) -> type[BaseChatModel]:
        if server_type not in _llm_node_type:
            raise Exception(f"not support llm type: {server_type}")
        class_type = _llm_node_type[server_type]["client"]
        return class_type

    def _get_llm_params(self, server_info: LLMServer, model_info: LLMModel) -> dict:
        server_config = {key: value for key, value in self.get_server_info_config().items() if key != SKIP_SETTING}
        model_config = self.get_model_info_config()
        default_params = self._get_default_params(server_config, model_config)

        params_handler = _llm_node_type[server_info.type]["params_handler"]
        params = params_handler(default_params, server_config, model_config)
        try:
            _assert_ascii_http_header_values(params)
        except ValueError as exc:
            raise ValueError(
                f"{exc} provider={server_info.name!r} type={server_info.type} "
                f"model_id={model_info.id} model={model_info.model_name}"
            ) from exc
        # F087: task mode reads ``context_window`` from the advanced config; the
        # handlers merge the advanced config into the client kwargs, so drop it
        # here or it would be sent to the provider as an unknown parameter.
        params.pop("context_window", None)
        return params

    def _get_default_params(self, server_config: dict, model_config: dict) -> dict:
        # Highest priority parameters because they are passed in when the object is instantiated
        default_params: dict[str, Any] = {
            "model": self.model_info.model_name,
        }

        # The highest priority is passed in the instantiation, followed by the advanced configuration. Otherwise defaults totrue
        if self.streaming is not None:
            default_params["streaming"] = self.streaming
        else:
            user_kwargs = _get_user_kwargs(model_config)
            if user_kwargs.get("streaming", None) is None:
                default_params["streaming"] = self.server_info.type != LLMServerType.ZHIPU.value
            else:
                default_params["streaming"] = user_kwargs.get("streaming", None)

        if self.prefer_model_temperature:
            model_temperature = _get_user_kwargs(model_config).get("temperature")
            if model_temperature is not None:
                self.temperature = model_temperature
        if self.temperature is not None:
            default_params["temperature"] = self.temperature
        if model_config.get("max_tokens"):
            default_params["max_tokens"] = model_config.get("max_tokens")
        return default_params

    @property
    def _llm_type(self):
        return self.llm._llm_type

    def _privacy_stream(self, call, messages, stop, kwargs):
        restorer = PrivacyChatStream(call)
        messages, kwargs = call.prepare(messages, kwargs)
        call.row.sent = True
        for chunk in self.llm._stream(messages, stop=stop, **kwargs):
            yield from restorer.consume(chunk)
        yield from restorer.finish()

    async def _aprivacy_stream(self, call, messages, stop, kwargs):
        restorer = PrivacyChatStream(call)
        messages, kwargs = call.prepare(messages, kwargs)
        call.row.sent = True
        async for chunk in self.llm._astream(messages, stop=stop, **kwargs):
            for restored in restorer.consume(chunk):
                yield restored
        for chunk in restorer.finish():
            yield chunk

    @wrapper_bisheng_model_limit_check
    @account_sync
    @failure_boundary("model_service", "llm", "invoke_model")
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        stream: bool | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        privacy = model_privacy(self.server_info)
        call = (
            PrivacyModelCall(privacy, self.model_id, run_manager, user_id=self.user_id, app_id=self.app_id)
            if privacy
            else None
        )
        try:
            if call is None:
                if getattr(self.llm, "streaming", False):
                    # langchain-openai 1.x no longer aggregates a streaming response inside
                    # `_generate` (it returns a raw `Stream` and relies on `_generate_with_cache`
                    # to dispatch streaming models to `_stream`). Because we delegate to the inner
                    # model directly, aggregate the stream here — this also keeps `on_llm_new_token`
                    # callbacks firing so workflow / chat UI streaming keeps working.
                    ret = generate_from_stream(
                        validate_stream(self.llm._stream(messages, stop=stop, run_manager=run_manager, **kwargs))
                    )
                else:
                    ret = self.llm._generate(messages, stop, run_manager, **kwargs)
            elif getattr(self.llm, "streaming", False):

                def chunks():
                    for chunk in self._privacy_stream(call, messages, stop, kwargs):
                        if run_manager:
                            run_manager.on_llm_new_token(chunk.text, chunk=chunk)
                        yield chunk

                ret = generate_from_stream(validate_stream(chunks()))
            else:
                messages, kwargs = call.prepare(messages, kwargs)
                call.row.sent = True
                ret = call.restore_result(self.llm._generate(messages, stop, None, **kwargs))
            validate_result(ret)
        except Exception as exc:
            _raise_as_context_overflow(exc)
            raise
        finally:
            if call:
                call.record()
        return normalize_reasoning_content(ret)

    @wrapper_bisheng_model_limit_check_async
    @account_async
    @failure_boundary("model_service", "llm", "invoke_model")
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        stream: bool | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        privacy = await amodel_privacy(self.server_info)
        call = (
            PrivacyModelCall(privacy, self.model_id, run_manager, user_id=self.user_id, app_id=self.app_id)
            if privacy
            else None
        )
        try:
            if call is None:
                if getattr(self.llm, "streaming", False):
                    # See `_generate`: aggregate the inner stream so `on_llm_new_token` callbacks
                    # keep firing (workflow / chat UI streaming) instead of returning a raw Stream.
                    ret = await agenerate_from_stream(
                        validate_astream(self.llm._astream(messages, stop=stop, run_manager=run_manager, **kwargs))
                    )
                else:
                    ret = await self.llm._agenerate(messages, stop, run_manager, **kwargs)
            elif getattr(self.llm, "streaming", False):

                async def chunks():
                    async for chunk in self._aprivacy_stream(call, messages, stop, kwargs):
                        if run_manager:
                            await run_manager.on_llm_new_token(chunk.text, chunk=chunk)
                        yield chunk

                ret = await agenerate_from_stream(validate_astream(chunks()))
            else:
                messages, kwargs = call.prepare(messages, kwargs)
                call.row.sent = True
                ret = call.restore_result(await self.llm._agenerate(messages, stop, None, **kwargs))
            validate_result(ret)
        except Exception as exc:
            _raise_as_context_overflow(exc)
            raise
        finally:
            if call:
                await call.arecord()
        return normalize_reasoning_content(ret)

    def _get_ls_params(self, stop: list[str] | None = None, **kwargs: Any) -> LangSmithParams:
        # Report the wrapped client's provider. The default derives "bishengllm" from
        # the class name, which never equals the "model_provider" the client stamps on
        # its messages (e.g. "openai"), so langchain's summarization ignored the
        # provider-reported token usage and its trigger never fired on CJK content.
        if self.llm is None:
            return super()._get_ls_params(stop=stop, **kwargs)
        return self.llm._get_ls_params(stop=stop, **kwargs)

    def bind_tools(
        self,
        tools: Sequence[Union[dict[str, Any], type, Callable, BaseTool]],
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, BaseMessage]:
        formatted_tools = [convert_to_openai_tool(tool) for tool in tools]
        return super().bind(tools=formatted_tools, **kwargs)

    @wrapper_bisheng_model_generator
    @account_sync_stream
    @failure_boundary("model_service", "llm", "invoke_model")
    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        privacy = model_privacy(self.server_info)
        call = (
            PrivacyModelCall(privacy, self.model_id, run_manager, user_id=self.user_id, app_id=self.app_id)
            if privacy
            else None
        )
        try:
            source = (
                self._privacy_stream(call, messages, stop, kwargs)
                if call
                else self.llm._stream(messages, stop=stop, run_manager=run_manager, **kwargs)
            )
            for one in validate_stream(source):
                yield normalize_reasoning_content(one)
        except Exception as exc:
            _raise_as_context_overflow(exc)
            raise
        finally:
            if call:
                call.record()

    @wrapper_bisheng_model_generator_async
    @account_async_stream
    @failure_boundary("model_service", "llm", "invoke_model")
    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        privacy = await amodel_privacy(self.server_info)
        call = (
            PrivacyModelCall(privacy, self.model_id, run_manager, user_id=self.user_id, app_id=self.app_id)
            if privacy
            else None
        )
        try:
            source = (
                self._aprivacy_stream(call, messages, stop, kwargs)
                if call
                else self.llm._astream(messages, stop=stop, run_manager=run_manager, **kwargs)
            )
            async for one in validate_astream(source):
                yield normalize_reasoning_content(one)
        except Exception as exc:
            _raise_as_context_overflow(exc)
            raise
        finally:
            if call:
                await call.arecord()
