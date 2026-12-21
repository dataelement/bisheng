import logging
import sys
import uuid
from contextvars import ContextVar
from pathlib import Path

from loguru import logger

from bisheng.core.config.settings import LoggerConf
from bisheng.core.log_files import LogFilePolicy
from bisheng.core.log_safety import sanitize_record

_MODEL_SDK_LOGGERS = ("openai", "anthropic", "dashscope", "zhipuai")

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
# Client address of the current HTTP/WebSocket request; audit rows fall back to it.
client_ip_var: ContextVar[str | None] = ContextVar("client_ip", default=None)


def trace_id_generator() -> str:
    return str(uuid.uuid4().hex)


class TraceIdFilter:
    def __init__(self, filter_func=None):
        self.filter_func = filter_func

    def __call__(self, record):
        if record["extra"].get("trace_id") is None:
            record["extra"]["trace_id"] = trace_id_var.get()
        if self.filter_func is not None:
            return self.filter_func(record)
        return True


class InterceptHandler(logging.Handler):
    """Forward stdlib records with their original caller and exception."""

    def emit(self, record):
        # SDKs can re-enable DEBUG after startup. Drop before getMessage()
        # expands model inputs, even when the caller set a child logger level.
        if record.levelno < logging.WARNING and record.name.partition(".")[0] in _MODEL_SDK_LOGGERS:
            return
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = logging.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def set_logger_config(logger_config: LoggerConf):
    """Configure the API and workers. The same settings may be applied more than once."""
    logger.remove()
    logger.configure(patcher=sanitize_record)
    logging.root.handlers = [InterceptHandler()]
    # Let each sink decide what to keep, including a DEBUG file with an INFO console.
    levels = [logger_config.level, *(h["level"] for h in logger_config.handlers if "level" in h)]
    minimum = min(logger.level(level).no if isinstance(level, str) else level for level in levels)
    logging.root.setLevel(minimum)

    # CustomMiddleware owns HTTP access metrics. Keep routine transport chatter
    # out of production logs without hiding retries reported at WARNING or above.
    for sdk in _MODEL_SDK_LOGGERS:
        logging.getLogger(sdk).setLevel(logging.WARNING)
        logging.getLogger(f"{sdk}._base_client").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # Requests can include signed query strings.
    for name in (
        "httpcore",
        "elastic_transport",
        "elasticsearch",
        "urllib3",
        "python_multipart",
        "aiohttp_retry",
    ):
        logging.getLogger(name).setLevel(logging.INFO if logger_config.level == "DEBUG" else logging.WARNING)

    # Avoid duplicate delivery through both the library and root handlers.
    for name in list(logging.root.manager.loggerDict):
        logging_logger = logging.getLogger(name)
        logging_logger.handlers = [InterceptHandler()]
        logging_logger.propagate = False

    # Add Default Console Log Processor
    logger.add(
        sys.stdout,
        format=logger_config.format,
        level=logger_config.level,
        filter=TraceIdFilter(),
        enqueue=True,
        backtrace=True,
        diagnose=False,
    )

    # Add additional log processors
    for configured in logger_config.handlers:
        handler = configured.copy()
        handler.setdefault("level", logger_config.level)
        handler["diagnose"] = False
        log_file = Path(handler["sink"])
        log_file.parent.mkdir(parents=True, exist_ok=True)
        if "max_total_mb" in handler:
            policy = LogFilePolicy(
                log_file,
                rotation_mb=handler.pop("rotation_mb", 100),
                retention_days=handler.pop("retention_days", 3),
                max_total_mb=handler.pop("max_total_mb"),
            )
            policy.configure(handler)
        filter_func = handler.pop("filter", None)
        logger.add(**handler, filter=TraceIdFilter(filter_func))

    logger.debug("Logger configured level={}", logger_config.level)
