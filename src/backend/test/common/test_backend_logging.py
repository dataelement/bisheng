import subprocess
import sys
from pathlib import Path

from langchain_core.documents import Document
from loguru import logger

from bisheng.api.v1.callback import AsyncStreamingLLMCallbackHandler, StreamingLLMCallbackHandler


def test_reconfiguration_keeps_filtered_statistics_and_library_warnings(tmp_path):
    """AC-01, AC-05: isolate process-wide logging configuration from other tests."""
    stats = tmp_path / "statistic.log"
    diagnostic = tmp_path / "debug.log"
    script = """
import logging
import sys
from loguru import logger
from bisheng.core.logger import LoggerConf, set_logger_config, trace_id_var

config = LoggerConf(handlers=[{
    "sink": sys.argv[1], "format": "{extra[trace_id]} {message}",
    "filter": "lambda r: r['message'].startswith('k=s')",
}, {"sink": sys.argv[2], "level": "DEBUG", "format": "{name} {message}"}])
assert config.level == "INFO"
set_logger_config(config)
set_logger_config(config)
trace_id_var.set("test-trace")
logger.debug("hidden-debug")
logging.getLogger("bisheng.test").debug("hidden-stdlib-debug")
logger.info("ordinary")
logger.info("k=s act=probe")
for name in ("httpx", "elastic_transport", "uvicorn.access"):
    logging.getLogger(name).info("hidden-transport")
    logging.getLogger(name).warning("visible-warning")
set_logger_config(LoggerConf(level="DEBUG"))
logger.debug("enabled-debug")
logger.complete()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(stats), str(diagnostic)],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert "hidden-" not in result.stdout
    assert result.stdout.count("visible-warning") == 3
    assert "trace=test-trace ordinary" in result.stdout
    assert "enabled-debug" in result.stdout
    assert "__main__ hidden-stdlib-debug" in diagnostic.read_text()
    assert stats.read_text().splitlines() == ["test-trace k=s act=probe"]


async def test_callbacks_log_counts_without_copying_or_rendering_content():
    """AC-04: retain event markers without duplicating raw conversation data."""

    class Private:
        def __repr__(self):
            raise AssertionError("log tried to render a payload")

        def __deepcopy__(self, memo):
            raise AssertionError("log tried to copy a payload")

    records = []
    sink = logger.add(lambda m: records.append(m.record["message"]), level="DEBUG")
    try:
        sync = StreamingLLMCallbackHandler(None, "flow", "chat")
        async_handler = AsyncStreamingLLMCallbackHandler(None, "flow", "chat")
        documents = [Document(page_content="private-content", metadata={"bbox": Private()})]
        sync.on_chain_end({"output": Private()})
        await async_handler.on_chain_end({"output": Private()})
        sync.on_retriever_end(documents)
        await async_handler.on_retriever_end(documents)
        sync.on_text("Prompt after formatting: private-content")
        await async_handler.on_chat_model_start({}, [[Private()]])
        await async_handler.on_tool_error(ValueError("private-content"))
    finally:
        logger.remove(sink)
    assert all("private-content" not in line for line in records)
    assert records.count("k=s act=on_retriever_end flow_id=flow documents=1") == 2
    assert sum(line.startswith("k=s act=") for line in records) == 6
    assert "error_type=ValueError" in records[-1]


def test_stream_chunks_are_delivered_without_per_token_logs():
    """AC-04: a stream keeps its output, including when diagnostic logging is enabled."""
    from bisheng.worker.workflow.redis_callback import RedisCallback
    from bisheng.workflow.callback.event import StreamMsgData

    callback = RedisCallback.__new__(RedisCallback)
    callback.workflow_id, callback.chat_id = "flow", "chat"
    frames, records = [], []
    callback.send_chat_response = frames.append
    sink = logger.add(records.append, level="DEBUG", filter="bisheng.worker.workflow.redis_callback")
    try:
        for index in range(50):
            callback.on_stream_msg(
                StreamMsgData(unique_id="run", node_id="node", name="Model", msg=str(index), output_key="answer")
            )
    finally:
        logger.remove(sink)
    assert [frame.message["msg"] for frame in frames] == [str(i) for i in range(50)]
    assert not records
