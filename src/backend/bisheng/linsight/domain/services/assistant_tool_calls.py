"""Handle redundant function-call envelopes before LangGraph injects trusted state."""

from langchain.agents.middleware.types import AgentMiddleware
from langchain_core.messages import ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.prebuilt.tool_node import ToolCallRequest, ToolInvocationError
from loguru import logger
from pydantic import BaseModel, ValidationError

from bisheng.common.errcode.chat import LLMExecutionError


def _invalid_arguments(request: ToolCallRequest) -> ToolMessage:
    call = request.tool_call
    logger.warning("Assistant tool argument validation failed: tool={}", call["name"])
    # Only count the preceding batch, not other calls in this batch or an earlier user turn.
    for message in reversed(request.state["messages"][:-1]):
        if not isinstance(message, ToolMessage):
            break
        if message.name == call["name"] and message.additional_kwargs.get("invalid_arguments"):
            raise LLMExecutionError(error="模型连续两次生成了无效的工具参数。本轮已停止。请重新发起请求。")
    return ToolMessage(
        name=call["name"],
        tool_call_id=call["id"],
        status="error",
        additional_kwargs={"invalid_arguments": True},
        content="Invalid tool input. Use the declared fields and types directly at the top level. Do not repeat the failed call.",
    )


async def call_assistant_tool(request: ToolCallRequest, execute):
    from bisheng.llm.domain.services.privacy_model_call import privacy_tool_error

    if error := privacy_tool_error(request.tool_call):
        return error
    call = request.tool_call
    args = call["args"]
    if request.tool is not None and "arguments" in args:
        schema = convert_to_openai_tool(request.tool).get("function", {}).get("parameters", {})
        fields = schema.get("properties", {})
        required = schema.get("required", [])
        # LangChain's public schema can omit Pydantic's extra="allow" setting.
        extra = getattr(request.tool.args_schema, "model_config", {}).get("extra")
        if (
            fields
            and "arguments" not in fields
            and extra != "allow"
            and schema.get("additionalProperties", False) is False
        ):
            depth = 0
            while args.keys() == {"arguments"} and isinstance(args["arguments"], dict):
                args = args["arguments"]
                depth += 1
            if not depth or not set(required) <= args.keys() <= fields.keys():
                return _invalid_arguments(request)
            logger.warning("Assistant received redundant arguments: tool={} depth={}", call["name"], depth)
            request = request.override(tool_call={**call, "args": args})
    # create_agent handles argument errors before middleware can catch them and
    # echoes their values. Validate only the public schema, before trusted injection.
    public_schema = request.tool.tool_call_schema if request.tool is not None else None
    if isinstance(public_schema, type) and issubclass(public_schema, BaseModel):
        try:
            public_schema.model_validate(args)
        except ValidationError:
            return _invalid_arguments(request)
    try:
        return await execute(request)
    except ToolInvocationError:
        return _invalid_arguments(request)


class AssistantToolCallMiddleware(AgentMiddleware):
    async def awrap_tool_call(self, request, handler):
        return await call_assistant_tool(request, handler)
