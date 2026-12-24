from .base import BaseErrorCode


# Data source errors (F017), module code: 283
class DataSourceNotFoundError(BaseErrorCode):
    Code: int = 28301
    Msg: str = "The data source does not exist or you have no permission to use it"


class DataSourceConnectionError(BaseErrorCode):
    Code: int = 28302
    Msg: str = "Cannot connect to the database"


class DataSourcePasswordRequiredError(BaseErrorCode):
    Code: int = 28303
    Msg: str = "Enter the password again after changing the address, database or user name"


class DataSourceRuleInvalidError(BaseErrorCode):
    Code: int = 28304
    Msg: str = "The data rule is invalid"


class DataSourceQueryRefusedError(BaseErrorCode):
    Code: int = 28305
    Msg: str = "The query cannot be run"


class DataSourceIdentityForbiddenError(BaseErrorCode):
    Code: int = 28306
    Msg: str = "Only the application creator can query with the creator's permissions"


class DataSourceTypeUnavailableError(BaseErrorCode):
    Code: int = 28307
    Msg: str = "This database type is not available"
