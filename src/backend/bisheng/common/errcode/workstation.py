from .base import BaseErrorCode


# WorkstationModule-related return error code, function module code:120
# No web_search tool found in database
class WebSearchToolNotFoundError(BaseErrorCode):
    Code: int = 12040
    Msg: str = "not foundweb_searchTools"


# Session does not exist
class ConversationNotFoundError(BaseErrorCode):
    Code: int = 12041
    Msg: str = "Session does not exist"


# This agent has been added
class AgentAlreadyExistsError(BaseErrorCode):
    Code: int = 12042
    Msg: str = "This agent has been added"


class UsedAppNotFoundError(BaseErrorCode):
    Code: int = 12043
    Msg: str = "Used app not found"


class UsedAppNotOnlineError(BaseErrorCode):
    Code: int = 12044
    Msg: str = "Used app not online"


class DepartmentDailyChatConcurrentLimitError(BaseErrorCode):
    """Department traffic control: too many users in daily-mode chat at once."""

    Code: int = 12045
    Msg: str = "部门同时在线会话数已达上限，请稍后再试"


class LLMRateLimitError(BaseErrorCode):
    """Upstream LLM throttling (RPM / TPM / burst-rate) surfaced in daily-mode chat.

    Replaces the raw provider 500 so the frontend renders the friendly
    ``api_errors.12046`` copy instead of an English vendor message.
    """

    Code: int = 12046
    Msg: str = "LLM service is busy, please try again later"


class ChatFileParseError(BaseErrorCode):
    """An attachment on the outgoing message could not be parsed (OCR / ETL).

    Umbrella code — the frontend picks its copy from the ``error_type`` carried
    in ``data`` (``file_parse_busy`` vs ``file_parse_failed``), the same way the
    task-mode failure card does, so a throttled OCR service reads as "busy, try
    again" rather than a hard failure. Replaces the bare ``ServerError`` (500)
    that used to swallow the parser's own message.
    """

    Code: int = 12047
    Msg: str = "File parsing failed, please try again later"


class ConversationBusyError(BaseErrorCode):
    """Open API: the conversation is still answering an earlier message and did not become free in time."""

    Code: int = 12048
    Msg: str = "The conversation is still answering an earlier message, please try again later"


# --- F028: Conversation export / import to knowledge space (12060-12079) ---


class ConversationMessageNotFoundError(BaseErrorCode):
    Code: int = 12060
    Msg: str = "消息不存在或已删除，请刷新会话"


class ConversationMessageBatchTooLargeError(BaseErrorCode):
    Code: int = 12061
    Msg: str = "单次最多选中 200 条消息"


class ConversationMessageNotOwnedError(BaseErrorCode):
    Code: int = 12062
    Msg: str = "消息不存在或无访问权"


class ConversationExportFormatUnsupportedError(BaseErrorCode):
    Code: int = 12063
    Msg: str = "不支持的导出格式"


class ConversationExportRenderFailedError(BaseErrorCode):
    Code: int = 12064
    Msg: str = "文件生成失败，请稍后重试"


class ConversationImportSpaceNotFoundError(BaseErrorCode):
    Code: int = 12065
    Msg: str = "知识空间不存在或已删除"


class ConversationImportFolderNotFoundError(BaseErrorCode):
    Code: int = 12066
    Msg: str = "文件夹不存在或已删除"


class ConversationImportPermissionDeniedError(BaseErrorCode):
    Code: int = 12067
    Msg: str = "暂无权限导入到该知识空间"


class ConversationImportQuotaExceededError(BaseErrorCode):
    Code: int = 12068
    Msg: str = "知识空间配额已满"


class ConversationImportFailedError(BaseErrorCode):
    Code: int = 12069
    Msg: str = "导入失败，请稍后重试"


class ConversationImportFileTooLargeError(BaseErrorCode):
    # Per-file size limit (env.uploaded_files_maximum_size). Distinct from the
    # quota error (12068) so the frontend shows the size reason, not "空间已满".
    Code: int = 12070
    Msg: str = "文件大小超过上传限制"


class NavigationConflictError(BaseErrorCode):
    Code: int = 12080
    Msg: str = "Navigation changed. Refresh and try again."


class NavigationInvalidError(BaseErrorCode):
    Code: int = 12081
    Msg: str = "Invalid navigation layout or operation."


class NavigationAppUnavailableError(BaseErrorCode):
    Code: int = 12082
    Msg: str = "An application is unavailable. Select an online application in this tenant."
