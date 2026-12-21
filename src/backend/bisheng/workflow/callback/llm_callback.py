import threading
from typing import Any, Union

from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from loguru import logger

from bisheng.llm.domain.utils import extract_reasoning_content
from bisheng.workflow.callback.base_callback import BaseCallback
from bisheng.workflow.callback.event import OutputMsgData, StreamMsgData, StreamMsgOverData


class LLMNodeCallbackHandler(BaseCallbackHandler):
    """Callback handler for streaming LLM responses."""

    _thread_state = threading.local()

    def __init__(
        self,
        callback: BaseCallback,
        unique_id: str,
        node_id: str,
        node_name: str,
        output: bool,
        output_key: str,
        stream: bool = True,
        tool_list: list[Any] | None = None,
        cancel_llm_end: bool = False,
    ):
        self.callback_manager = callback
        self.unique_id = unique_id
        self.node_id = node_id
        self.node_name = node_name
        self.output = output
        self._configured_output = output
        self._sql_runs = set()
        self.output_len = 0
        self.output_key = output_key
        self.stream = stream
        self.tool_list = tool_list
        self.cancel_llm_end = cancel_llm_end
        self.reasoning_content = ""
        logger.debug("LLM callback initialized node_id={} stream={} output={}", self.node_id, self.stream, self.output)

    @classmethod
    def push_global_stream_suppression(cls) -> None:
        current = getattr(cls._thread_state, "suppression_count", 0)
        cls._thread_state.suppression_count = current + 1

    @classmethod
    def pop_global_stream_suppression(cls) -> None:
        current = getattr(cls._thread_state, "suppression_count", 0)
        cls._thread_state.suppression_count = max(current - 1, 0)

    @classmethod
    def is_global_stream_suppressed(cls) -> bool:
        return getattr(cls._thread_state, "suppression_count", 0) > 0

    def on_tool_start(self, serialized: dict[str, Any], input_str: str, **kwargs: Any) -> Any:
        """Run when tool starts running."""
        logger.debug("Workflow tool started node_id={}", self.node_id)
        if self.tool_list is not None:
            self.tool_list.append(
                {
                    "type": "start",
                    "run_id": kwargs.get("run_id").hex,
                    "name": serialized["name"],
                    "input": input_str,
                }
            )
        if serialized["name"] == "sql_agent":
            self._sql_runs.add(kwargs.get("run_id"))
            self.output = False

    def on_tool_end(self, output: str, **kwargs: Any) -> Any:
        """Run when tool ends running."""
        logger.debug("Workflow tool completed node_id={}", self.node_id)
        result = output if isinstance(output, str) else getattr(output, "content", output)
        if self.tool_list is not None:
            self.tool_list.append(
                {
                    "type": "end",
                    "run_id": kwargs.get("run_id").hex,
                    "name": kwargs["name"],
                    "output": result,
                }
            )
        if kwargs.get("name") == "sql_agent" or kwargs.get("run_id") in self._sql_runs:
            self._sql_runs.discard(kwargs.get("run_id"))
            self.output = self._configured_output and not self._sql_runs

    def on_tool_error(self, error: Union[Exception, KeyboardInterrupt], **kwargs: Any) -> Any:
        """Run when tool errors."""
        logger.warning("Workflow tool failed node_id={} error_type={}", self.node_id, type(error).__name__)
        if self.tool_list is not None:
            self.tool_list.append(
                {
                    "type": "error",
                    "run_id": kwargs.get("run_id").hex,
                    "error": str(error),
                }
            )
        if kwargs.get("name") == "sql_agent" or kwargs.get("run_id") in self._sql_runs:
            self._sql_runs.discard(kwargs.get("run_id"))
            self.output = self._configured_output and not self._sql_runs

    def on_llm_new_token(self, token: str, **kwargs: Any) -> None:
        chunk = kwargs.get("chunk", None)
        # azureOccasionally returns aNone
        if token is None and chunk is None:
            return
        if not self.output or not self.stream:
            return
        if self.is_global_stream_suppressed():
            return

        self.output_len += len(token)  # Determine if the streaming output has been completed
        self.callback_manager.on_stream_msg(
            StreamMsgData(
                node_id=self.node_id,
                name=self.node_name,
                msg=token,
                reasoning_content=extract_reasoning_content(chunk),
                unique_id=self.unique_id,
                output_key=self.output_key,
            )
        )

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        self.reasoning_content = extract_reasoning_content(response)
        if self.cancel_llm_end:
            return
        if not self.output:
            return
        msg = response.generations[0][0].message
        # ChatTongYi vl model special text
        if isinstance(msg.content, list):
            msg = "".join([one.get("text", "") for one in msg.content])
        else:
            msg = msg.content
        if not msg:
            logger.warning("LLM output is empty")
            return

        if self.stream and self.output_len > 0:
            # Streaming output end needs to return a streaming end event
            self.callback_manager.on_stream_over(
                StreamMsgOverData(
                    node_id=self.node_id,
                    name=self.node_name,
                    msg=msg,
                    reasoning_content=self.reasoning_content,
                    unique_id=self.unique_id,
                    output_key=self.output_key,
                )
            )
            return

        # If the output is required, but the stream output is not performed, a supplement is made. This happens when the cache is hit. This is also the case when output is required
        self.callback_manager.on_output_msg(
            OutputMsgData(
                node_id=self.node_id, name=self.node_name, msg=msg, unique_id=self.unique_id, output_key=self.output_key
            )
        )
