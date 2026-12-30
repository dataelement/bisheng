"""Open API authentication and identity errors (module 260)."""

from bisheng.common.errcode.base import BaseErrorCode


class OpenApiAuthError(BaseErrorCode):
    """Base error carrying the real status used by the v2 exception handler."""

    http_status: int = 401

    def __init__(
        self,
        exception: Exception | None = None,
        msg: str | None = None,
        code: int | None = None,
        http_status: int | None = None,
        **kwargs,
    ):
        super().__init__(exception=exception, msg=msg, code=code, **kwargs)
        if http_status is not None:
            self.http_status = http_status


class OpenApiCredentialMissingError(OpenApiAuthError):
    Code = 26001
    Msg = "Missing or malformed API credential"
    http_status = 401


class OpenApiCredentialInvalidError(OpenApiAuthError):
    Code = 26002
    Msg = "Invalid, revoked, or expired API credential"
    http_status = 401


class OpenApiScopeMissingError(OpenApiAuthError):
    Code = 26003
    Msg = "API credential lacks the required scope"
    http_status = 403

    def __init__(self, required: str, **kwargs):
        super().__init__(required=required, **kwargs)


class OpenApiDelegationNotAllowedError(OpenApiAuthError):
    Code = 26004
    Msg = "Delegation is not enabled or the target is outside the allowed scope"
    http_status = 403


class OpenApiDelegationTargetInvalidError(OpenApiAuthError):
    Code = 26005
    Msg = "Delegation target is invalid"
    http_status = 403


class OpenApiDelegationModeUnsupportedError(OpenApiAuthError):
    Code = 26006
    Msg = "This endpoint does not support delegated identity"
    http_status = 403


class OpenApiPrivilegedTargetError(OpenApiAuthError):
    Code = 26007
    Msg = "Privileged users cannot be delegation targets"
    http_status = 403


class OpenApiIdentityHeaderConflictError(OpenApiAuthError):
    Code = 26010
    Msg = "X-On-Behalf-Of and X-End-User cannot be used together"
    http_status = 400


class OpenApiAsyncUnsupportedError(OpenApiAuthError):
    Code = 26015
    Msg = "Asynchronous execution is not available on this endpoint"
    http_status = 400


class OpenApiDelegationHeaderRequiredError(OpenApiAuthError):
    Code = 26016
    Msg = "X-On-Behalf-Of is required for a delegated credential"
    http_status = 400


class OpenApiTaskModeUnsupportedError(OpenApiAuthError):
    Code = 26017
    Msg = "Task mode is not available through the Open API"
    http_status = 400


class OpenApiEndUserInvalidError(OpenApiAuthError):
    Code = 26018
    Msg = "X-End-User must contain at most 128 printable ASCII bytes"
    http_status = 400


class OpenApiRemovedIdentityInputError(OpenApiAuthError):
    Code = 26019
    Msg = "Use X-On-Behalf-Of instead of removed identity inputs"
    http_status = 400


class ServiceAccountNotFoundError(OpenApiAuthError):
    Code = 26020
    Msg = "Service account not found"
    http_status = 404


class ServiceAccountOwnerInvalidError(OpenApiAuthError):
    Code = 26021
    Msg = "Resource owner or delegation target is invalid"
    http_status = 400


class ServiceAccountOperationForbiddenError(OpenApiAuthError):
    Code = 26022
    Msg = "This operation is not allowed for a service account"
    http_status = 403


class OpenApiExtensionScopeNotDeployedError(OpenApiAuthError):
    Code = 26023
    Msg = "The requested extension scope is not deployed"
    http_status = 400


class OpenApiDelegateConfigurationInvalidError(OpenApiAuthError):
    Code = 26024
    Msg = "Delegation configuration is invalid"
    http_status = 400


class OpenApiUnknownScopeError(OpenApiAuthError):
    Code = 26025
    Msg = "Unknown API scope"
    http_status = 400


class ApiCredentialNotFoundError(OpenApiAuthError):
    Code = 26026
    Msg = "API credential not found"
    http_status = 404


class ServiceAccountInactiveError(OpenApiAuthError):
    Code = 26027
    Msg = "Service account is disabled or deleted"
    http_status = 401


class ServiceAccountOwnerForbiddenError(OpenApiAuthError):
    Code = 26029
    Msg = "A service account cannot be a resource owner"
    http_status = 403


class OpenApiAuthDependencyUnavailableError(OpenApiAuthError):
    Code = 26030
    Msg = "Credential validation service unavailable"
    http_status = 503


class OpenApiEndpointUnregisteredError(OpenApiAuthError):
    Code = 26031
    Msg = "Endpoint has no registered API scope"
    http_status = 500


class PersonalTokenDisabledError(OpenApiAuthError):
    Code = 26040
    Msg = "Personal access tokens are not enabled"
    http_status = 403


class PersonalTokenScopeInvalidError(OpenApiAuthError):
    Code = 26041
    Msg = "Personal access token scope is not allowed"
    http_status = 400


class PersonalTokenTtlExceededError(OpenApiAuthError):
    Code = 26042
    Msg = "Personal access token expiry exceeds the allowed maximum"
    http_status = 400


class PersonalTokenHolderInvalidError(OpenApiAuthError):
    Code = 26043
    Msg = "Personal access token holder is no longer active in this tenant"
    http_status = 401


class WorkBuddyEmployeeUnboundError(OpenApiAuthError):
    Code = 26064
    Msg = "WorkBuddy employee has no active account binding in this tenant"
    http_status = 403


class PersonalTokenEndpointNotAllowedError(OpenApiAuthError):
    """Personal tokens may only call the knowledge list, file list and retrieve endpoints.

    The payload never names the endpoint's resources; retrying or asking for scopes will not help.
    """

    Code = 26050
    Msg = "Personal access token cannot call this endpoint"
    http_status = 403


class PersonalTokenDataScopeError(OpenApiAuthError):
    """F066: the tenant narrowed personal tokens to holder-created knowledge.

    Deliberately separate from 26003 (missing scope): 26003 means "ask an
    admin for the scope", 26044 means "tenant policy — retrying or adding
    scopes will not help".  The payload never names the denied resource
    (anti-enumeration).
    """

    Code = 26044
    Msg = "Personal access token data scope is restricted to holder-created knowledge"
    http_status = 403

    def __init__(self, **kwargs):
        kwargs.setdefault("scope", "personal_only")
        super().__init__(**kwargs)


class QwenworkSsoError(OpenApiAuthError):
    """Base for the Qwen Office sign-in errors.

    They all come out of one endpoint, so a caller can tell them apart from
    the rest of the platform's errors without knowing their codes.
    """

    http_status = 403


class QwenworkSsoDisabledError(QwenworkSsoError):
    """The Qwen Office sign-in exchange is not turned on for this deployment."""

    Code = 26060
    Msg = "Qwen Office sign-in is not enabled"
    http_status = 403


class QwenworkSsoTokenInvalidError(QwenworkSsoError):
    """The SSO did not vouch for the token: missing, expired or revoked."""

    Code = 26061
    Msg = "Qwen Office sign-in token is missing or no longer valid"
    http_status = 401


class QwenworkSsoUserNotFoundError(QwenworkSsoError):
    """The SSO knows the employee, but no active account here carries that id.

    The payload never echoes the id: an unknown caller must not learn which
    employee ids exist here.
    """

    Code = 26062
    Msg = "No active account matches this Qwen Office sign-in"
    http_status = 403


class QwenworkSsoNoActiveTenantError(QwenworkSsoUserNotFoundError):
    """The account is here, but it belongs to no active tenant of ours.

    Same code, same message and same HTTP status as its parent — the
    caller learns no more than "no active account matches". It is a class
    of its own so the refusal audit can file the two causes apart: an
    employee missing from the library is fixed in ``user_source`` /
    ``user_id_field``, an account without a tenant binding is fixed in the
    org sync.
    """


class QwenworkSsoUnavailableError(QwenworkSsoError):
    """The SSO userinfo endpoint could not be reached or answered garbage.

    Also used when the answer is not something we can act on: an id we do
    not know. Those are deployment faults rather than a caller's, so the
    message says which one it was.
    """

    Code = 26063
    Msg = "The sign-in service could not verify the token right now"
    http_status = 503


class QwenworkSsoAmbiguousAccountError(QwenworkSsoUnavailableError):
    """The answer named more than one account here.

    A class of its own for the same reason as
    ``QwenworkSsoNoActiveTenantError``: this is the one refusal an
    operator has to act on, and it must not be recognised by the wording
    of its message — a rewording would silently stop the audit.
    """

    Code = 26063
    Msg = "The unified sign-in answer names more than one account here"
    http_status = 503
