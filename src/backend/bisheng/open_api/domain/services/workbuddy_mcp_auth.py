"""Resolve the employee principal for the dedicated WorkBuddy MCP transport."""

import re
import time

import httpx
from loguru import logger

from bisheng.common.errcode.open_api import (
    OpenApiAuthDependencyUnavailableError,
    OpenApiCredentialInvalidError,
    WorkBuddyEmployeeUnboundError,
)
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.database.models.tenant import TenantDao
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_api.domain.repositories.owner_repository import OwnerRepository
from bisheng.open_api.domain.services.credential_validator import assert_tenant_active
from bisheng.open_api.domain.services.personal_token_service import PERSONAL_TOKEN_SCOPE, PERSONAL_TOKEN_WRITE_SCOPE
from bisheng.open_api.domain.services.workbuddy_mcp_token import (
    WorkBuddyIntrospectionUnavailable,
    get_employee_external_id,
    introspect_employee,
)
from bisheng.user.domain.models.user import UserDao

_BEARER = re.compile(r"Bearer ([A-Za-z0-9._~+/\-]+=*)", re.IGNORECASE | re.ASCII)
_ISSUER_BASE = "https://oauth2.account.tencent.com/authz/oidc/v2"
_WECOM_SOURCE = "wecom"


async def validate_workbuddy_mcp(authorization: str | None) -> OpenApiPrincipal:
    match = _BEARER.fullmatch(authorization or "") if len(authorization or "") <= 8199 else None
    if match is None:
        raise OpenApiCredentialInvalidError()
    conf = settings.open_mcp.workbuddy
    secret = conf.client_secret.get_secret_value()
    tenant_id = conf.tenant_id
    if (
        not conf.enabled or not conf.enterprise_id or not conf.client_id or not secret
        or not conf.upload_origin or tenant_id is None
    ):
        raise OpenApiAuthDependencyUnavailableError()

    issuer = f"{_ISSUER_BASE}/{conf.enterprise_id}"
    try:
        async with httpx.AsyncClient(timeout=3.0, follow_redirects=False, trust_env=False) as client:

            async def post_form(url: str, form: dict[str, str]) -> dict:
                response = await client.post(url, data=form)
                if response.status_code != 200:
                    raise WorkBuddyIntrospectionUnavailable()
                return response.json()

            async def get_userinfo(url: str, token: str) -> dict:
                response = await client.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
                if response.status_code == 401:
                    raise OpenApiCredentialInvalidError()
                if response.status_code != 200:
                    raise WorkBuddyIntrospectionUnavailable()
                return response.json()

            identity = await introspect_employee(
                post_form,
                token=match[1],
                issuer=issuer,
                enterprise_id=conf.enterprise_id,
                client_id=conf.client_id,
                client_secret=secret,
                now=int(time.time()),
            )
            if identity is None:
                raise OpenApiCredentialInvalidError()
            external_id = await get_employee_external_id(get_userinfo, issuer=issuer, token=match[1], identity=identity)
    except (httpx.HTTPError, ValueError, WorkBuddyIntrospectionUnavailable) as exc:
        logger.warning("WorkBuddy MCP identity provider unavailable: {}", type(exc).__name__)
        raise OpenApiAuthDependencyUnavailableError() from None
    if external_id is None:
        raise WorkBuddyEmployeeUnboundError()
    try:
        # Use the existing-only web login's exact source/external_id match.
        with bypass_tenant_filter():
            user = await UserDao.aget_by_source_external_id(_WECOM_SOURCE, external_id)
        if (
            user is None or user.source != _WECOM_SOURCE or user.external_id != external_id
            or user.delete != 0 or user.user_id is None
        ):
            raise WorkBuddyEmployeeUnboundError()
        holder = await OwnerRepository.get_active_natural_person(user.user_id)
        if holder is None or holder.tenant_id != tenant_id:
            raise WorkBuddyEmployeeUnboundError()
        if settings.multi_tenant.enabled:
            with bypass_tenant_filter():
                tenant = await TenantDao.aget_by_id(tenant_id)
            if tenant is None or tenant.status != "active":
                raise WorkBuddyEmployeeUnboundError()
        await assert_tenant_active(tenant_id)
    except OpenApiCredentialInvalidError:
        raise WorkBuddyEmployeeUnboundError() from None
    except WorkBuddyEmployeeUnboundError:
        raise
    except Exception as exc:
        logger.warning("WorkBuddy MCP identity lookup unavailable: {}", type(exc).__name__)
        raise OpenApiAuthDependencyUnavailableError() from None

    return OpenApiPrincipal(
        credential_id=0,
        actor_kind="natural_person",
        actor_id=holder.user_id,
        actor_name=holder.user_name,
        tenant_id=holder.tenant_id,
        resource_owner_user_id=holder.user_id,
        scopes=frozenset({PERSONAL_TOKEN_SCOPE, PERSONAL_TOKEN_WRITE_SCOPE}),
        authorization_subject_type="user",
        authorization_subject_id=holder.user_id,
        effective_user_id=holder.user_id,
    )
