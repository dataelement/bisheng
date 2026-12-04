"""Turn a stored abnormal-file remark into the audit-list display fields.

New failures record the business sentence in the existing remark JSON.
Old rows that only have the program text are classified here when the list opens.
The original program text stays in the error message. The frontend does not map it.
"""
# User-facing Chinese copy keeps fullwidth punctuation.
# ruff: noqa: RUF001

from __future__ import annotations

import json
import re
from dataclasses import dataclass

_FAILED = "解析失败。"
_UNCLASSIFIED = "解析过程出现了还没归类的程序错误。"
_PARSER_ERROR = "解析服务报错。"
_TIMEOUT = "解析超时。"
_CONNECTION = "解析服务连不上。"
_VECTOR_DOWN = "向量库连不上。"
_VECTOR_TIMEOUT = "向量库超时。"
_VECTOR_SCHEMA = "向量库字段和当前版本不一致。"
_VECTOR_ERROR = "向量库报错。"
_MODEL_ARREARS = "模型服务账号欠费，结清后可以重新解析。"
_MODEL_DOWN = "模型服务连不上。"
_MODEL_TIMEOUT = "模型服务超时。"
_MODEL_ERROR = "模型服务报错。"
_CONFIG_UNUSABLE = "模型配置不可用，请重新配置后再解析。"
_MODEL_MISSING = "模型服务里没有这个模型，请更换后再解析。"
_INDEX_DISK_FULL = "检索库磁盘满了，暂时不能写入。"
_INDEX_WRITE_FAILED = "检索库写入失败。"
_CONVERT_FAILED = "文档转换成可解析格式失败。"
_NOT_READY_FOR_MANAGER = "文件还没解析完，不能转成正式文件。"
_DB_LOCKED = "数据库暂时锁住了，可以重新解析。"
_NO_TEXT = "文件里没有识别到可用文字。"
_CHUNK_TOO_LONG = "文档有一段超过长度上限，需调整切分后再解析。"
_FAILED_TEMPLATE = "File parsing failed: {exception}"
_UNREADABLE_STOCK = "原始文件已加密或结构损坏。无法读取。请检查后重新上传"
_UNSUPPORTED_STOCK = "Parsing of this type of file is not supported, please check and upload again"
_DAMAGED_STOCK = "The file may be corrupted and cannot be parsed, please check and upload again"
_STOCK_DETAIL = {_FAILED_TEMPLATE, _UNREADABLE_STOCK, _UNSUPPORTED_STOCK, _DAMAGED_STOCK}

_TERMINAL = {
    "encrypted": "此文件因加密，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
    "damaged": "此文件因文件结构损坏，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
    "unsupported": "此文件因当前格式不支持，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
}
_TERMINAL_EXEMPT = {
    "encrypted": "此文件因加密，无法解析，请上传合规文档。",
    "damaged": "此文件因文件结构损坏，无法解析，请上传合规文档。",
    "unsupported": "此文件因当前格式不支持，无法解析，请上传合规文档。",
}
_STALE = "此文件因归属已更新，无法重新解析。平台将于1个工作日后自动删除文件，请上传合规文档。"
_STALE_EXEMPT = "此文件因归属已更新，无法重新解析，请上传合规文档。"
_STALE_MARKER = "stale membership generation"

_ASR_REASONS = {
    10014: "未配置语音识别模型，音视频无法转写。",
    10015: "语音识别模型配置已删除，请重新配置后再解析。",
    10016: "语音识别服务商配置已删除，请重新配置后再解析。",
    10017: "当前模型不是语音识别模型，请更换后再解析。",
    10018: "语音识别模型已下线，请上线后再解析。",
}

_TIMEOUT_RE = re.compile(r"timeout|timed out|time-out", re.IGNORECASE)
_CONNECTION_RE = re.compile(
    r"connection error|connectionerror|connecterror|connection refused|connection reset|"
    r"failed to establish a new connection|name or service not known|"
    r"temporary failure in name resolution|network is unreachable|max retries exceeded|"
    r"fail connecting|server unavailable|illegal connection|all connection attempts failed",
    re.IGNORECASE,
)
_PARSER_RE = re.compile(r"etl4lm|paddleocr|mineru|file partition", re.IGNORECASE)
_VECTOR_RE = re.compile(r"milvusexception|\bmilvus\b", re.IGNORECASE)
_FIELD_RE = re.compile(r"datanotmatchexception|missed an field|missed a field", re.IGNORECASE)
_ARREARS_RE = re.compile(r"arrearage|overdue-payment", re.IGNORECASE)
_CONFIG_RE = re.compile(
    r"embeddingmodel|llmmodel|asrmodel|ttsmodel|reconfigure the model|not configured",
    re.IGNORECASE,
)
_MODEL_MISSING_RE = re.compile(r"model not exist|model_not_found", re.IGNORECASE)
_INDEX_DISK_RE = re.compile(r"cluster_block_exception|flood-stage watermark", re.IGNORECASE)
_INDEX_WRITE_RE = re.compile(r"document(?:\(s\))? failed to index", re.IGNORECASE)
_SEGMENT_RE = re.compile(r"segmentation results are too long", re.IGNORECASE)
_CONVERT_RE = re.compile(r"failed to convert .+ to docx", re.IGNORECASE)
_MANAGER_RE = re.compile(r"only a parsed file can become manager", re.IGNORECASE)
_DEADLOCK_RE = re.compile(r"deadlock", re.IGNORECASE)
_REJECTED_NAME_PREFIX = "拒绝新文件名"
_COMPONENT_KIND_REASON = {
    ("vector", "connect"): _VECTOR_DOWN,
    ("vector", "timeout"): _VECTOR_TIMEOUT,
    ("vector", "field"): _VECTOR_SCHEMA,
    ("vector", "other"): _VECTOR_ERROR,
    ("parser", "connect"): _CONNECTION,
    ("parser", "timeout"): _TIMEOUT,
    ("parser", "other"): _PARSER_ERROR,
    ("model", "arrears"): _MODEL_ARREARS,
    ("model", "connect"): _MODEL_DOWN,
    ("model", "timeout"): _MODEL_TIMEOUT,
    ("model", "other"): _MODEL_ERROR,
    ("config", "missing"): _CONFIG_UNUSABLE,
    ("config", "other"): _CONFIG_UNUSABLE,
}


@dataclass(frozen=True)
class AbnormalFailureDisplay:
    failure_reason: str
    error_message: str
    retryable: bool

    def as_dict(self) -> dict[str, str | bool]:
        return {
            "failure_reason": self.failure_reason,
            "error_message": self.error_message,
            "retryable": self.retryable,
        }


def describe_abnormal_failure(
    status: int | None,
    remark: str | None,
    *,
    auto_delete_exempt: bool = False,
) -> AbnormalFailureDisplay:
    """返回失败原因、错误信息和能否重新解析."""
    payload, raw_text = _load_remark(remark)
    diagnostic = _diagnostic_text(payload, raw_text)
    classified = _classify(
        status,
        remark,
        payload,
        diagnostic,
        auto_delete_exempt=auto_delete_exempt,
    )
    # Exempt organizations recompute so the auto-delete clause is omitted.
    stored = "" if auto_delete_exempt else _stored_reason(payload)
    if not stored:
        return classified
    return AbnormalFailureDisplay(stored, classified.error_message, classified.retryable)


def record_failure_reason(remark: str, *, status: int) -> str:
    """Store the business sentence in the existing remark. Leave the program text."""
    display = describe_abnormal_failure(status, remark)
    payload, _raw_text = _load_remark(remark)
    if not payload:
        return remark
    data = payload.get("data")
    if isinstance(data, dict):
        data["failure_reason"] = display.failure_reason
    else:
        payload["failure_reason"] = display.failure_reason
    return json.dumps(payload, ensure_ascii=False)


def _classify(
    status: int | None,
    remark: str | None,
    payload: dict,
    diagnostic: str,
    *,
    auto_delete_exempt: bool,
) -> AbnormalFailureDisplay:
    numeric_status = int(status or -1)
    if numeric_status == 7:
        return _result(_violation_reason(payload), "", retryable=False)
    if _STALE_MARKER in f"{remark or ''} {diagnostic}".lower():
        reason = _STALE_EXEMPT if auto_delete_exempt else _STALE
        return _result(reason, diagnostic, retryable=False)

    coded = _from_status_code(payload, diagnostic, auto_delete_exempt=auto_delete_exempt)
    if coded is not None:
        return coded
    if numeric_status == 6:
        return _result(_TIMEOUT, diagnostic, retryable=True)

    component_reason = _component_reason(diagnostic)
    if component_reason is not None:
        return _result(component_reason, diagnostic, retryable=True)
    if _TIMEOUT_RE.search(diagnostic):
        return _result(_TIMEOUT, diagnostic, retryable=True)
    if _CONNECTION_RE.search(diagnostic):
        return _result(_CONNECTION, diagnostic, retryable=True)
    known_program = _known_program_reason(diagnostic)
    if known_program is not None:
        return _result(known_program, diagnostic, retryable=True)
    if diagnostic.strip():
        return _result(_UNCLASSIFIED, diagnostic, retryable=True)
    return _result(_FAILED, diagnostic, retryable=True)


def _stored_reason(payload: dict) -> str:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    for value in (data.get("failure_reason"), payload.get("failure_reason")):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _known_program_reason(diagnostic: str) -> str | None:
    """Sentences for program text that names the failure but not a component."""
    text = diagnostic.strip()
    if text.startswith(_REJECTED_NAME_PREFIX):
        return text
    if _MODEL_MISSING_RE.search(text):
        return _MODEL_MISSING
    if _INDEX_DISK_RE.search(text):
        return _INDEX_DISK_FULL
    if _INDEX_WRITE_RE.search(text):
        return _INDEX_WRITE_FAILED
    if _SEGMENT_RE.search(text):
        return _CHUNK_TOO_LONG
    if _CONVERT_RE.search(text):
        return _CONVERT_FAILED
    if _MANAGER_RE.search(text):
        return _NOT_READY_FOR_MANAGER
    if _DEADLOCK_RE.search(text):
        return _DB_LOCKED
    return None


def _component_reason(diagnostic: str) -> str | None:
    component = _component(diagnostic)
    if component is None:
        return None
    return _COMPONENT_KIND_REASON.get((component, _failure_kind(diagnostic, component)))


def _component(diagnostic: str) -> str | None:
    if _FIELD_RE.search(diagnostic) or _VECTOR_RE.search(diagnostic):
        return "vector"
    if _PARSER_RE.search(diagnostic):
        return "parser"
    if _ARREARS_RE.search(diagnostic):
        return "model"
    if _CONFIG_RE.search(diagnostic):
        return "config"
    return None


def _failure_kind(diagnostic: str, component: str) -> str:
    if component == "vector" and _FIELD_RE.search(diagnostic):
        return "field"
    if component == "model" and _ARREARS_RE.search(diagnostic):
        return "arrears"
    if component == "config":
        return "missing"
    if _TIMEOUT_RE.search(diagnostic):
        return "timeout"
    if _CONNECTION_RE.search(diagnostic):
        return "connect"
    return "other"


def _result(reason: str, diagnostic: str, *, retryable: bool, hide_stock: bool = False) -> AbnormalFailureDisplay:
    text = diagnostic.strip()
    if not text or text == reason or (hide_stock and text in _STOCK_DETAIL):
        text = ""
    return AbnormalFailureDisplay(failure_reason=reason, error_message=text, retryable=retryable)


def _load_remark(remark: str | None) -> tuple[dict, str]:
    raw = (remark or "").strip()
    if not raw:
        return {}, ""
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}, raw
    if not isinstance(parsed, dict):
        return {}, raw
    return parsed, ""


def _diagnostic_text(payload: dict, raw_text: str) -> str:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    for value in (
        inner.get("exception"),
        data.get("exception"),
        payload.get("exception"),
        payload.get("message"),
        payload.get("status_message"),
    ):
        if isinstance(value, str) and value.strip() and value.strip() != _FAILED_TEMPLATE:
            return value.strip()
    return raw_text


def _status_code(payload: dict) -> int | None:
    try:
        return int(payload.get("status_code"))
    except (TypeError, ValueError):
        return None


def _from_status_code(
    payload: dict,
    diagnostic: str,
    *,
    auto_delete_exempt: bool,
) -> AbnormalFailureDisplay | None:
    code = _status_code(payload)
    if code == 10958:
        reason_key = (payload.get("data") or {}).get("reason") if isinstance(payload.get("data"), dict) else None
        if reason_key in {"encrypted", "damaged"}:
            table = _TERMINAL_EXEMPT if auto_delete_exempt else _TERMINAL
            return _result(table[reason_key], diagnostic, retryable=False, hide_stock=True)
        return None
    if code == 10913:
        table = _TERMINAL_EXEMPT if auto_delete_exempt else _TERMINAL
        return _result(table["damaged"], diagnostic, retryable=False, hide_stock=True)
    if code == 10914:
        table = _TERMINAL_EXEMPT if auto_delete_exempt else _TERMINAL
        return _result(table["unsupported"], diagnostic, retryable=False, hide_stock=True)
    if code == 10911:
        return _result(_NO_TEXT, diagnostic, retryable=False)
    if code == 10912:
        return _result(_CHUNK_TOO_LONG, diagnostic, retryable=True)
    if code == 10915:
        return _result(_TIMEOUT, diagnostic, retryable=True)
    if code in _ASR_REASONS:
        return _result(_ASR_REASONS[code], diagnostic, retryable=True)
    if code == 10954:
        reason, retryable = _media_reason(diagnostic)
        return _result(reason, diagnostic, retryable=retryable)
    return None


def _media_reason(diagnostic: str) -> tuple[str, bool]:
    text = diagnostic.lower()
    if "asr returned empty text" in text:
        return _NO_TEXT, False
    if "media file does not exist" in text:
        return "音视频原件不存在，无法转写。", True
    if "only supports aliyun" in text:
        return "当前只支持通义语音识别，现有模型不支持。", True
    if "api key is missing" in text:
        return "语音识别密钥未配置，配置后可以重新解析。", True
    if "ffmpeg is not installed" in text:
        return "服务器未安装音频转换组件，安装后可以重新解析。", True
    if "media audio extraction failed" in text:
        return "音频提取失败。", True
    if "asr request failed" in text:
        return "语音识别服务返回失败。", True
    return "语音转写失败。", True


def _violation_reason(payload: dict) -> str:
    hits = payload.get("hits") if isinstance(payload.get("hits"), list) else []
    words: list[str] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        word = str(hit.get("word") or "").strip()
        if word and word not in words:
            words.append(word)
    if not words:
        return "您上传的文件包含违规内容，请上传合规文档"
    return f"您上传的文件包含违规内容：{{{','.join(words)}}}，请上传合规文档"
