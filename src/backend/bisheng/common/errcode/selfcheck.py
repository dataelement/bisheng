from .base import BaseErrorCode


class SelfcheckRunInProgressError(BaseErrorCode):
    Code: int = 28201
    Msg: str = "A self-check run is already in progress"


class SelfcheckNotSuperAdminError(BaseErrorCode):
    Code: int = 28202
    Msg: str = "Only the global super administrator can use the setup guide and self-check"


class SelfcheckBotNameTakenError(BaseErrorCode):
    Code: int = 28203
    Msg: str = "A user named selfcheck_bot exists and was not created by self-check"


class SelfcheckRunNotFoundError(BaseErrorCode):
    Code: int = 28204
    Msg: str = "Self-check run not found"


class OnboardingSettingKeyNotAllowedError(BaseErrorCode):
    Code: int = 28205
    Msg: str = "The setup guide cannot change setting {key}"
