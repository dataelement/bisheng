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
    WorkBuddyEmployeeBinding,
    WorkBuddyEmployeeIdentity,
    WorkBuddyIntrospectionUnavailable,
    find_employee_binding,
    introspect_employee,
)

_BEARER = re.compile(r"Bearer ([A-Za-z0-9._~+/\-]+=*)", re.IGNORECASE | re.ASCII)
_ISSUER_BASE = "https://oauth2.account.tencent.com/authz/oidc/v2"


async def validate_workbuddy_mcp(authorization: str | None) -> OpenApiPrincipal:
    match = _BEARER.fullmatch(authorization or "") if len(authorization or "") <= 8199 else None
    if match is None:
        raise OpenApiCredentialInvalidError()
    conf = settings.open_mcp.workbuddy
    secret = conf.client_secret.get_secret_value()
    if not conf.enabled or not conf.enterprise_id or not conf.client_id or not secret or not conf.upload_origin:
        raise OpenApiAuthDependencyUnavailableError()

    try:
        async with httpx.AsyncClient(timeout=3.0, follow_redirects=False, trust_env=False) as client:

            async def post_form(url: str, form: dict[str, str]) -> dict:
                response = await client.post(url, data=form)
                if response.status_code != 200:
                    raise WorkBuddyIntrospectionUnavailable()
                return response.json()

            identity = await introspect_employee(
                post_form,
                token=match[1],
                issuer=f"{_ISSUER_BASE}/{conf.enterprise_id}",
                enterprise_id=conf.enterprise_id,
                client_id=conf.client_id,
                client_secret=secret,
                now=int(time.time()),
            )
    except (httpx.HTTPError, ValueError, WorkBuddyIntrospectionUnavailable) as exc:
        logger.warning("WorkBuddy MCP introspection unavailable: {}", type(exc).__name__)
        raise OpenApiAuthDependencyUnavailableError() from None
    if identity is None:
        raise OpenApiCredentialInvalidError()

    binding = find_employee_binding(
        identity,
        (
            WorkBuddyEmployeeBinding(WorkBuddyEmployeeIdentity(conf.enterprise_id, subject), conf.tenant_id, user_id)
            for subject, user_id in conf.employee_bindings.items()
            if user_id > 0
        ),
    )
    if binding is None:
        raise WorkBuddyEmployeeUnboundError()
    try:
        holder = await OwnerRepository.get_active_natural_person(binding.user_id)
        if holder is None or holder.tenant_id != binding.tenant_id:
            raise WorkBuddyEmployeeUnboundError()
        if settings.multi_tenant.enabled:
            with bypass_tenant_filter():
                tenant = await TenantDao.aget_by_id(binding.tenant_id)
            if tenant is None or tenant.status != "active":
                raise WorkBuddyEmployeeUnboundError()
        await assert_tenant_active(binding.tenant_id)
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
