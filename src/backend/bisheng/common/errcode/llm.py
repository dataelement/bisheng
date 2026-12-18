from .base import BaseErrorCode


#  Model management module related return error code, function module code:108
class ServerExistError(BaseErrorCode):
    Code: int = 10800
    Msg: str = "Service provider name is duplicated, please modify"


class ModelNameRepeatError(BaseErrorCode):
    Code: int = 10801
    Msg: str = "Model is not repeatable"


class ServerAddAllError(BaseErrorCode):
    Code: int = 10802
    Msg: str = "Failed to add service provider, failed to initialize all models"


class ServerAddError(BaseErrorCode):
    Code: int = 10803
    Msg: str = "Failed to add service provider, some models failed to initialize"


class SpeechCredentialError(BaseErrorCode):
    Code: int = 10804
    Msg: str = "Volcengine rejected this Resource ID. Check the speech resource granted to these credentials."


class WorkbenchEmbeddingError(BaseErrorCode):
    Code: int = 10810
    Msg: str = "Please configure the workbench embedding model."


class WorkbenchChatDefaultModelError(BaseErrorCode):
    Code: int = 10811
    Msg: str = "The daily-chat default model must be one of the configured workbench chat models."


class ModelDiscoveryError(BaseErrorCode):
    Code = 10812
    Msg = "Model discovery failed. Check the connection settings and retry."

    def __init__(self, *, msg: str | None = None, reason: str = "failure"):
        super().__init__(msg=msg or self.Msg, reason=reason)


class ModelPricingConflictError(BaseErrorCode):
    """F016: the price was changed by someone else since this editor loaded it."""

    Code: int = 10813
    Msg: str = "The model price was changed by someone else. Refresh and try again."


class ModelPricingInvalidError(BaseErrorCode):
    """F016: a submitted model price is malformed."""

    Code: int = 10814
    Msg: str = "Invalid model price."


class PrivacyRedactionUnavailableError(BaseErrorCode):
    Code: int = 10815
    Msg: str = "脱敏服务暂时不可用，这条消息没有发出。请稍后重试；如果持续出现，请联系管理员。"


class PrivacyRedactionBlockedError(BaseErrorCode):
    Code: int = 10816
    Msg: str = "消息命中隐私拦截规则（{kinds}）。请修改后重试。"


class PrivacyToolArgumentsError(BaseErrorCode):
    Code: int = 10817
    Msg: str = "工具参数无法安全还原。工具调用已停止。"
