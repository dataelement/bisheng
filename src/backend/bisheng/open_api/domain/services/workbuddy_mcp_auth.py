"""Resolve the employee principal for the dedicated WorkBuddy MCP transport."""

import os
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
from bisheng.user.domain.services.synced_account import find_synced_account

_BEARER = re.compile(r"Bearer ([A-Za-z0-9._~+/\-]+=*)", re.IGNORECASE | re.ASCII)
_ISSUERS = {
    "tencent": "https://oauth2.account.tencent.com/authz/oidc/v2",
    "captialpoc": "https://captialpoc.copilot.qq.com/eid/gw/oauth2/authz/oidc/v2",
}
_WECOM_SOURCE = "wecom"


async def validate_workbuddy_mcp(authorization: str | None) -> OpenApiPrincipal:
    match = _BEARER.fullmatch(authorization or "") if len(authorization or "") <= 8199 else None
    if match is None:
        raise OpenApiCredentialInvalidError()
    conf = settings.open_mcp.workbuddy
    secret = os.environ.get("WORKBUDDY_MCP_CLIENT_SECRET", conf.client_secret.get_secret_value()).strip()
    tenant_id = conf.tenant_id
    if (
        not conf.enabled or not conf.enterprise_id or not conf.client_id or not secret
        or not conf.upload_origin or tenant_id is None
    ):
        raise OpenApiAuthDependencyUnavailableError()

    issuer = f"{_ISSUERS[conf.provider]}/{conf.enterprise_id}"
    try:
        async with httpx.AsyncClient(timeout=3.0, follow_redirects=False, trust_env=False) as client:

            async def post_form(url: str, form: dict[str, str]) -> dict:
                response = await client.post(url, data=form)
                logger.info("WorkBuddy MCP provider={} introspect http={}", conf.provider, response.status_code)
                if response.status_code != 200:
                    raise WorkBuddyIntrospectionUnavailable()
                return response.json()

            async def get_userinfo(url: str, token: str) -> dict:
                response = await client.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
                logger.info("WorkBuddy MCP provider={} userinfo http={}", conf.provider, response.status_code)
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
                token_client_id="codebuddy" if conf.provider == "captialpoc" else conf.client_id,
                now=int(time.time()),
            )
            if identity is None:
                logger.warning("WorkBuddy MCP rejected introspection provider={}", conf.provider)
                raise OpenApiCredentialInvalidError()
            external_id = await get_employee_external_id(get_userinfo, issuer=issuer, token=match[1], identity=identity)
    except (httpx.HTTPError, ValueError, WorkBuddyIntrospectionUnavailable) as exc:
        logger.warning("WorkBuddy MCP identity provider unavailable: {}", type(exc).__name__)
        raise OpenApiAuthDependencyUnavailableError() from None
    if external_id is None:
        logger.warning("WorkBuddy MCP userinfo identity mismatch or invalid alias")
        raise WorkBuddyEmployeeUnboundError()
    try:
        # Use the existing-only web login's exact source/external_id match.
        with bypass_tenant_filter():
            user = await find_synced_account(_WECOM_SOURCE, external_id)
        if user is None:
            logger.warning("WorkBuddy MCP no unique active WeCom account")
            raise WorkBuddyEmployeeUnboundError()
        holder = await OwnerRepository.get_active_natural_person(user.user_id)
        if holder is None or holder.tenant_id != tenant_id:
            logger.warning("WorkBuddy MCP inactive employee or wrong tenant tenant_id={}", tenant_id)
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

    logger.info("WorkBuddy MCP matched user_id={} tenant_id={}", holder.user_id, tenant_id)
    scopes = {PERSONAL_TOKEN_SCOPE}
    if conf.write_enabled:
        scopes.add(PERSONAL_TOKEN_WRITE_SCOPE)
    return OpenApiPrincipal(
        credential_id=0,
        actor_kind="natural_person",
        actor_id=holder.user_id,
        actor_name=holder.user_name,
        tenant_id=holder.tenant_id,
        resource_owner_user_id=holder.user_id,
        scopes=frozenset(scopes),
        authorization_subject_type="user",
        authorization_subject_id=holder.user_id,
        effective_user_id=holder.user_id,
    )
