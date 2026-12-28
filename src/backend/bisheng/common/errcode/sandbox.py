from .base import BaseErrorCode


class SandboxUnreachableError(BaseErrorCode):
    Code: int = 28001
    Msg: str = "Isolation environment unreachable"


class SandboxCapacityExceededError(BaseErrorCode):
    Code: int = 28002
    Msg: str = "Isolation environment at capacity"


class SandboxExecTimeoutError(BaseErrorCode):
    Code: int = 28003
    Msg: str = "Execution timed out with no deliverable"


class SandboxCopyInLimitError(BaseErrorCode):
    Code: int = 28004
    Msg: str = "Copy-in skipped an oversized file"


class SandboxCodeNodeOutputError(BaseErrorCode):
    Code: int = 28005
    Msg: str = "Code node output is not serializable"


class SandboxProtocolError(BaseErrorCode):
    Code: int = 28006
    Msg: str = "Isolation environment response is invalid"


class SandboxCodeNodeOutputTooLargeError(BaseErrorCode):
    Code: int = 28007
    Msg: str = "Code node result is {size} bytes, over the {limit}-byte limit"


class SandboxCodeNodeNoResultError(BaseErrorCode):
    Code: int = 28008
    Msg: str = "Code node finished without returning a result from main"


class SandboxEndpointInvalidError(BaseErrorCode):
    Code: int = 28009
    Msg: str = (
        "Sandbox address must be http or https, include a hostname and a legal port, "
        "must not be empty, must be unique after stripping a trailing slash, and at most 32"
    )


class SandboxConfigurationError(BaseErrorCode):
    Code: int = 28010
    Msg: str = "请为深度研究配置有效的代码执行器 (local、container、e2b 或 lumicage) 后重试"


class SandboxRuntimeLimitError(BaseErrorCode):
    Code: int = 28011
    Msg: str = "Script time limit must be a whole number from 10 to 3600 seconds"


class SandboxTerminationUnknownError(BaseErrorCode):
    Code: int = 28012
    Msg: str = "The execution environment did not confirm termination. No files were delivered. Do not retry."
