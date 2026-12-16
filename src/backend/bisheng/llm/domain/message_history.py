"""Provider-safe history windows shared by assistant applications and nodes."""

from langchain_core.messages import AIMessage, ToolMessage


def paired_tool_messages(messages):
    result = []
    index = 0
    while index < len(messages):
        message = messages[index]
        if isinstance(message, AIMessage) and message.tool_calls:
            end = index + 1
            while end < len(messages) and isinstance(messages[end], ToolMessage):
                end += 1
            replies = messages[index + 1 : end]
            expected = {call["id"] for call in message.tool_calls}
            if (
                len(replies) == len(expected) == len(message.tool_calls)
                and {item.tool_call_id for item in replies} == expected
            ):
                result.extend(messages[index:end])
            index = end
        else:
            if not isinstance(message, ToolMessage):
                result.append(message)
            index += 1
    return result
