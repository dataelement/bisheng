"""Transport-neutral Open API identity and permission context lifecycle."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from typing import Any

from bisheng.common.errcode.open_api import (
    OpenApiAuthDependencyUnavailableError,
    OpenApiAuthError,
    OpenApiDelegateLocalDevRefusedError,
    OpenApiDelegationModeUnsupportedError,
    OpenApiEndpointUnregisteredError,
    OpenApiHostedAppEndpointRefusedError,
    OpenApiScopeMissingError,
    PersonalTokenDisabledError,
)
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, current_tenant_id, visible_tenant_ids
from bisheng.open_api.domain.context import (
    OpenApiPrincipal,
    reset_current_open_api_principal,
    set_current_open_api_principal,
)
from bisheng.open_api.domain.scopes import (
    CAPABILITY_BUS_ACTOR_KINDS,
    DELEGATE_SCOPE_CODE,
    HOSTED_APP_ACTOR_KIND,
    LOCAL_DEV_TOOLKIT_SCOPE_CODES,
    OpenApiScopeMarker,
)
from bisheng.open_api.domain.services.credential_validator import validate_bearer
from bisheng.open_api.domain.services.identity_service import (
    assert_no_removed_identity_headers,
    resolve_request_identity,
)
from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService
from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
from bisheng.permission.application.identity import (
    reset_current_permission_actor,
    set_current_permission_actor,
)
from bisheng.permission.domain.services.permission_action_service import PermissionActor

OPEN_API_PRINCIPAL_SCOPE_KEY = "open_api_principal"
BeforeIdentityCheck = Callable[[], Awaitable[None]]
CredentialValidator = Callable[[str | None], Awaitable[OpenApiPrincipal]]


@asynccontextmanager
async def open_api_access_context(
    *,
    authorization: str | None,
    headers: Iterable[tuple[str, str]],
    marker: OpenApiScopeMarker | None,
    on_behalf_of: str | None,
    end_user: str | None,
    connection_scope: dict[str, Any] | None = None,
    before_identity_check: BeforeIdentityCheck | None = None,
    credential_validator: CredentialValidator = validate_bearer,
    settings_obj: Any = settings,
    tenant_setting_service: Any = TenantSettingService,
) -> AsyncIterator[OpenApiPrincipal]:
    """Authenticate and install the same execution context for HTTP or MCP."""

    headers = tuple(headers)
    principal = await credential_validator(authorization)
    tenant_token = current_tenant_id.set(principal.tenant_id)
    visible_token = visible_tenant_ids.set(frozenset({DEFAULT_TENANT_ID, principal.tenant_id}))
    principal_token = None
    permission_token = None
    if connection_scope is not None:
        connection_scope[OPEN_API_PRINCIPAL_SCOPE_KEY] = principal
    pat_data_scope = DATA_SCOPE_ALL
    try:
        if principal.actor_kind == "natural_person":
            if not settings_obj.open_api.pat_enabled:
                raise PersonalTokenDisabledError()
            try:
                tenant_policy = await tenant_setting_service.get_policy(principal.tenant_id)
            except OpenApiAuthError:
                raise
            except Exception as exc:
                raise OpenApiAuthDependencyUnavailableError() from exc
            if not tenant_policy.enabled:
                raise PersonalTokenDisabledError()
            pat_data_scope = tenant_policy.data_scope

        if marker is None:
            raise OpenApiEndpointUnregisteredError()
        # App factory (F055 AC-52): a hosted application's scopes come from its
        # capability declaration, and one declared knowledge base buys
        # ``knowledge:read`` — which also admits routes that execute as the
        # application's owner. So this subject is admitted per route,
        # default-deny, and only the capability faces opt in (``hosted_app``).
        # The MCP transport marker never opts in.
        if principal.actor_kind in CAPABILITY_BUS_ACTOR_KINDS and not marker.hosted_app:
            raise OpenApiHostedAppEndpointRefusedError()
        # App factory (INV-31 runtime half): the local development toolkit
        # scopes execute as the service account itself and never carry
        # delegation. Checked before the scope check so a delegated key hears
        # the real reason instead of 26003 or 26016.
        if marker.scope in LOCAL_DEV_TOOLKIT_SCOPE_CODES and principal.has_scope(DELEGATE_SCOPE_CODE):
            raise OpenApiDelegateLocalDevRefusedError()
        if marker.scope is not None and not principal.has_scope(marker.scope):
            raise OpenApiScopeMissingError(required=marker.scope)

        assert_no_removed_identity_headers(headers)
        if before_identity_check is not None:
            await before_identity_check()
        principal = await resolve_request_identity(
            principal,
            on_behalf_of=on_behalf_of,
            end_user=end_user,
        )
        if principal.actor_kind == HOSTED_APP_ACTOR_KIND:
            from bisheng.open_api.domain.services.model_range_policy import (
                ACCESS_TOKEN_HEADER,
                get_access_subject_verifier,
            )
            from bisheng.open_api.domain.services.preview_context import bind_preview_principal

            token = next((value for key, value in headers if key.lower() == ACCESS_TOKEN_HEADER.lower()), None)
            verified = (
                get_access_subject_verifier().verify(
                    token, app_id=principal.subject_ref or "", tenant_id=principal.tenant_id
                )
                if token
                else None
            )
            # Invalid signed identity is never downgraded to app_self.
            if token and verified is None:
                from bisheng.common.errcode.model_face import ModelFaceAccessTokenRefusedError
                from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError

                # The model face documents its own code (F051 AC-22): 26002 would
                # tell the application that its API key is the invalid part.
                if marker.scope == "model:invoke":
                    raise ModelFaceAccessTokenRefusedError()
                raise OpenApiCredentialInvalidError()
            principal = await bind_preview_principal(principal, verified)
        if connection_scope is not None:
            connection_scope[OPEN_API_PRINCIPAL_SCOPE_KEY] = principal
        if principal.mode not in marker.modes:
            raise OpenApiDelegationModeUnsupportedError()

        super_admin = False
        tenant_admin_tenant_ids: frozenset[int] = frozenset()
        if principal.actor_kind == "natural_person":
            from bisheng.permission.application.relation_api import is_tenant_admin
            from bisheng.utils.http_middleware import _check_is_global_super

            try:
                super_admin = await _check_is_global_super(principal.actor_id)
                if not super_admin and await is_tenant_admin(principal.actor_id, principal.tenant_id):
                    tenant_admin_tenant_ids = frozenset({principal.tenant_id})
            except OpenApiAuthError:
                raise
            except Exception as exc:
                raise OpenApiAuthDependencyUnavailableError() from exc

        actor = PermissionActor(
            subject_type=principal.authorization_subject_type,
            subject_id=principal.authorization_subject_id,
            tenant_id=principal.tenant_id,
            super_admin=super_admin,
            tenant_admin_tenant_ids=tenant_admin_tenant_ids,
            data_scope=pat_data_scope,
        )
        from contextlib import nullcontext

        from bisheng.dsh.domain.services import chat_credits

        principal_token = set_current_open_api_principal(principal)
        permission_token = set_current_permission_actor(actor)
        billing_scope = (
            chat_credits.billing_context(open_api_unbilled=True)
            if principal.actor_kind != HOSTED_APP_ACTOR_KIND
            else nullcontext()
        )
        with billing_scope:
            yield principal
    finally:
        if permission_token is not None:
            reset_current_permission_actor(permission_token)
        if principal_token is not None:
            reset_current_open_api_principal(principal_token)
        visible_tenant_ids.reset(visible_token)
        current_tenant_id.reset(tenant_token)


__all__ = ["OPEN_API_PRINCIPAL_SCOPE_KEY", "open_api_access_context"]
