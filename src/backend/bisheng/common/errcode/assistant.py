from .base import BaseErrorCode


# Component Modules Return error code, business code104
class AssistantNotExistsError(BaseErrorCode):
    Code: int = 10400
    Msg: str = "Assistant does not exist"


class AssistantInitError(BaseErrorCode):
    Code: int = 10401
    Msg: str = "Assistant onboarding failed: {exception}"


class AssistantNameRepeatError(BaseErrorCode):
    Code: int = 10402
    Msg: str = "Duplicate assistant name"


class AssistantNotEditError(BaseErrorCode):
    Code: int = 10403
    Msg: str = "Assistant is live and not editable"


# The assistant has been deleted
class AssistantDeletedError(BaseErrorCode):
    Code: int = 10420
    Msg: str = "The assistant has been deleted"


# The assistant is currently not online and cannot talk directly
class AssistantNotOnlineError(BaseErrorCode):
    Code: int = 10421
    Msg: str = "The assistant is currently not online and cannot talk directly"


# Assistant reasoning model list is empty
class AssistantModelEmptyError(BaseErrorCode):
    Code: int = 10422
    Msg: str = "Assistant reasoning model list is empty"


# No assistant inference model configured
class AssistantModelNotConfigError(BaseErrorCode):
    Code: int = 10423
    Msg: str = "No assistant inference model configured"


class AssistantAutoLLMError(BaseErrorCode):
    Code: int = 10424
    Msg: str = "Assistant portrait auto-optimization model is not configured"


class AssistantKnowledgeEmbeddingUnavailableError(BaseErrorCode):
    Code: int = 10425
    Msg: str = 'Assistant onboarding failed: the embedding model for knowledge base "{knowledge_name}" is unavailable. Please check its configuration.'


class AssistantSkillUnavailableError(BaseErrorCode):
    Code: int = 10426
    Msg: str = 'Configured skill "{skill_name}" is unavailable'


class AssistantWorkspaceUnavailableError(BaseErrorCode):
    Code: int = 10427
    Msg: str = "Assistant workspace is closed or unavailable"


class AssistantWorkspaceBusyError(BaseErrorCode):
    Code: int = 10428
    Msg: str = "Assistant workspace is busy"


class AssistantAttachmentInvalidError(BaseErrorCode):
    Code: int = 10429
    Msg: str = "Assistant attachment is invalid or unauthorized"


class AssistantAttachmentTypeError(BaseErrorCode):
    Code: int = 10430
    Msg: str = "Assistant attachment type is not supported"


class AssistantConversationReadOnlyError(BaseErrorCode):
    Code: int = 10431
    Msg: str = (
        "This conversation belongs to another user and is read-only. Start a new conversation to use this assistant."
    )


class AssistantAttachmentTooLargeError(BaseErrorCode):
    Code: int = 10432
    Msg: str = "The attachment exceeds the {limit_mb} MiB upload limit"


# Other errors
class AssistantOtherError(BaseErrorCode):
    Code: int = 10499
    Msg: str = "Assistant request failed. Reason: {reason}. Reference: {reference_id}"

    def __init__(self, exception: Exception | None = None, msg: str | None = None, code: int | None = None, **kwargs):
        from bisheng.common.services.failure_context import FailureContextAdapter

        cause = exception if exception is not None else RuntimeError("Unknown assistant failure")
        kwargs.update(
            reason=FailureContextAdapter.public_detail(cause),
            reference_id=FailureContextAdapter.reference(cause),
        )
        super().__init__(exception=exception, msg=msg, code=code, **kwargs)

    def __str__(self):
        # Keep the original exception for logs, while every wire format stays redacted.
        return self.message
