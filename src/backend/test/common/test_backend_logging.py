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


async def test_cached_context_access_does_not_repeat_initialization_logs():
    from bisheng.core.context.base import FunctionContextManager
    from bisheng.core.context.manager import ApplicationContextManager

    app = ApplicationContextManager()
    app.register_context(FunctionContextManager("logging_probe", object))
    events = []
    sink = logger.add(lambda msg: events.append(msg.record["message"]), filter="bisheng.core.context")
    try:
        first = await app.async_get_instance("logging_probe")
        for _ in range(100):
            assert await app.async_get_instance("logging_probe") is first
    finally:
        logger.remove(sink)
    assert events == [
        "Initializing context 'logging_probe' (attempt 1/3)",
        "Context 'logging_probe' initialized successfully",
    ]


def test_model_sdks_never_dump_bodies_even_with_debug_enabled(tmp_path):
    """Exercise actual SDK request construction without using the network."""
    output = tmp_path / "debug.log"
    script = """
import logging
import sys
import anthropic
import httpx
import openai
from loguru import logger
from bisheng.core.logger import LoggerConf, set_logger_config

def mock(req):
    assert b'private-body' in req.content
    return httpx.Response(200, json={'id':'mock','model':'mock','type':'message','content':[],
        'role':'assistant','usage':{'input_tokens':1,'output_tokens':1},'choices':[]})

set_logger_config(LoggerConf(level="DEBUG",handlers=[
    {"sink":sys.argv[1],"level":"DEBUG","format":"{message}","enqueue":True}]))
messages=[{"role":"user","content":"private-body" + "X" * 2**20}]
for sdk in (openai.OpenAI, anthropic.Anthropic):
    with sdk(api_key="mock",base_url="https://example.invalid",
             http_client=httpx.Client(transport=httpx.MockTransport(mock))) as client:
        api=client.messages if sdk == anthropic.Anthropic else client.chat.completions
        api.create(model="mock",messages=messages,max_tokens=1)
for name in ("openai._base_client", "anthropic._base_client", "dashscope", "zhipuai"):
    log = logging.getLogger(name)
    assert not log.isEnabledFor(logging.DEBUG)
    log.setLevel(logging.DEBUG)
    log.debug("Request options: %s", messages)
    log.warning("retained-warning")
logger.debug("business-debug")
logger.info("HTTP_ACCESS_METRIC | probe")
logger.error("authorization: Bearer private-token")
try:
    raise ValueError("password=" + "private-error")
except ValueError:
    logger.exception("failed")
try:
    try:
        raise ValueError("token=private-source")
    except ValueError as cause:
        raise LookupError("lookup failed") from cause
except LookupError:
    logger.exception("nested failure")
logger.complete()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(output)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert not result.stderr
    for text in (result.stdout, output.read_text()):
        assert len(text.encode()) < 4096
        assert "Request options" not in text and "private-" not in text
        assert "business-debug" in text and "HTTP_ACCESS_METRIC" in text
        assert text.count("retained-warning") == 4
        assert "ValueError" in text and "Traceback" in text
        assert "LookupError caused by ValueError" in text


def test_sensitive_and_oversized_messages():
    from bisheng.core.log_safety import MAX_MESSAGE_BYTES, safe_message

    for message in (
        'request={"api_key": "private"}',
        "https://example.invalid/?X-Amz-Signature=private",
        "Cookie: private",
        "prompt='first line\\nprivate'",
        "Bearer private",
        "data={'messages': [{'role':'user','content':'private'}]}",
    ):
        assert "private" not in safe_message(message)
    for char in ("a", "测", "😊"):
        text = safe_message(char * 100_000)
        assert len(text.encode()) <= MAX_MESSAGE_BYTES
        assert text.endswith("[truncated]")
    metric = "BS_METRIC domain=model_invoke input_tokens=15 output_tokens=30"
    assert safe_message(metric) == metric
