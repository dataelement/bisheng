from bisheng.common.errcode import BaseErrorCode


class DashboardMaxError(BaseErrorCode):
    Code: int = 17000
    Msg: str = "Creation is allowed at most 20 kanban boards"


class DashBoardShareAuthError(BaseErrorCode):
    Code: int = 17005
    Msg: str = "No Kanban sharing permissions"


class QueryDatasetNotFoundError(BaseErrorCode):
    Code: int = 17010
    Msg: str = "Corresponding dataset configuration not found"


class QueryVirtualMaxError(BaseErrorCode):
    Code: int = 17011
    Msg: str = "Virtual indicators can only be queried individually"


class QueryMetricNotFoundError(BaseErrorCode):
    Code = 17012
    Msg = "No corresponding metric configurations found"


class QueryAggregationNotFoundError(BaseErrorCode):
    Code = 17013
    Msg = "No corresponding summary method found"


class QueryDimensionNotFoundError(BaseErrorCode):
    Code = 17014
    Msg = "No corresponding dimension configurations found"


class QueryOperatorNotFoundError(BaseErrorCode):
    Code = 17015
    Msg = "Corresponding operator configuration not found"


class UsageTelemetryError(BaseErrorCode):
    HttpStatus = 400
    ErrorType = "invalid_request_error"

    def __init__(self, msg: str | None = None):
        super().__init__(msg=msg)
        self.Msg = self.message


class UsageInvalidEventsError(UsageTelemetryError):
    Code: int = 17020
    ClientCode = "usage_invalid_events"
    Msg = "Invalid usage telemetry events."


class UsagePayloadTooLargeError(UsageTelemetryError):
    Code: int = 17021
    HttpStatus = 413
    ClientCode = "usage_payload_too_large"
    Msg = "Usage telemetry payload is too large."


class UsageScopeDeniedError(UsageTelemetryError):
    Code: int = 17022
    HttpStatus = 403
    ErrorType = "permission_error"
    ClientCode = "usage_scope_denied"
    Msg = "Usage statistics are outside the authorized scope."


class UsageInvalidQueryError(UsageTelemetryError):
    Code: int = 17023
    ClientCode = "usage_invalid_query"
    Msg = "Unsupported usage statistics query."


class UsageQueryBudgetExceededError(UsageTelemetryError):
    Code: int = 17024
    HttpStatus = 422
    ClientCode = "usage_query_budget_exceeded"
    Msg = "Usage query exceeds the supported budget. Reduce the range or groups."


class UsageDependencyUnavailableError(UsageTelemetryError):
    Code: int = 17025
    HttpStatus = 503
    ErrorType = "server_error"
    ClientCode = "usage_dependency_unavailable"
    Msg = "Usage statistics are temporarily unavailable."
