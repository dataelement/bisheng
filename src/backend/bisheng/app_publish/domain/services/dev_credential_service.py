"""The local-development credential of a cloud workbench (v3.1.0 F006, plan v1.4 §4.5).

While an employee tries a cloud workbench on their own machine there is no entry
proxy and no runtime credential: the Desktop starts the cloud service locally and
needs something to inject so the service can call platform models and knowledge
bases **through the same faces and with the same range rules as online**. This
module issues that something.

* **Issue** (``DevCredentialService.issue``): the Desktop asks with the employee's
  Desktop session, the project ``slug`` and the manifest's ``capabilities``. The
  declaration is resolved the way a publish precheck resolves it, stored on a
  ``dev_credential_subject`` row (one per employee, Desktop session and slug) and a
  short-lived ``bs-dev-`` credential is minted for that subject. The response is
  the environment the Desktop injects plus the employee's own visitor token.
* **Resolve** (``resolve_dev_credential``): ``SUBJECT_RESOLVERS['dev_credential']``.
  Every (cache-expired) authentication re-checks the Desktop session, the person
  and the ``plugin_workbench_cloud`` menu, so logging out, being disabled or
  losing the menu ends the credential within the credential cache bound.
* **Declaration** (``load_dev_declaration``): what the capability bus and the
  model face read in place of a hosted application's approved version.

The subject acts **as the employee**: the principal's authorization subject is the
employee, model calls and retrievals are attributed to them, and the capability
bus narrows every call to ``declared ∩ what the employee may use``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from bisheng.app_publish.domain.models.dev_credential_subject import (
    DevCredentialSubject,
    DevCredentialSubjectDao,
    dev_capability_ref,
    dev_subject_id_of,
)
from bisheng.app_publish.domain.schemas.app_manifest import CapabilityDeclaration
from bisheng.common.errcode.app_publish import AppCloudWorkbenchPermissionError, AppPackageInvalidError
from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_api.domain.models.api_credential import (
    REVOKE_REASON_REISSUED,
    SUBJECT_KIND_DEV_CREDENTIAL,
    ApiCredential,
)
from bisheng.open_api.domain.repositories.credential_repository import CredentialRepository
from bisheng.open_api.domain.schemas.credential import KeyIssueRequest
from bisheng.open_api.domain.services.credential_service import AuditOperator, CredentialService

#: Plan §4.5: short-lived, renewed by the Desktop before it runs out.
DEV_CREDENTIAL_TTL_SECONDS = 8 * 3600
#: Renewal keeps this many earlier credentials of the same subject alive (a
#: local service started with the previous token keeps working until it expires).
DEV_CREDENTIAL_KEEP_PREVIOUS = 2
PLATFORM_API_BASE_ENV = "BISHENG_PLATFORM_API_BASE"


class DevCredentialRequest(BaseModel):
    """What the Desktop sends: the project's slug and the manifest's capabilities."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=64)
    capabilities: CapabilityDeclaration = Field(default_factory=CapabilityDeclaration)


async def _is_administrator(actor) -> bool:
    from bisheng.app_publish.domain.services.desktop_publish_service import _is_administrator as administrator

    return await administrator(actor)


async def _holds_cloud_menu(actor) -> bool:
    from bisheng.app_publish.domain.services.desktop_publish_service import _holds_cloud_menu as holds

    return await holds(actor)


def _platform_api_base() -> str:
    """The platform address a locally running service should call (same keys as online)."""
    runtime = settings.app_runtime
    for candidate in (
        runtime.runtime_platform_base_url,
        (settings.open_api.public_base_url or ""),
        runtime.entry_base_url,
    ):
        base = (candidate or "").strip().rstrip("/")
        if base:
            return base
    return ""


def _stored_declaration(declaration: CapabilityDeclaration, knowledge) -> dict:
    return {
        "models": [one.name for one in declaration.models],
        "knowledge": [
            {"label": one.label, "knowledge_id": one.knowledge_id, "knowledge_name": one.knowledge_name}
            for one in knowledge
        ],
    }


def _issue_access_token(ref: str, user_id: int, tenant_id: int) -> str | None:
    """The employee's own visitor token for the local service (online the entry injects it)."""
    from bisheng.app_runtime.domain.services.entry_authz_service import _issue_obo_token, _obo_signing_snapshot

    config = replace(_obo_signing_snapshot(), ttl=DEV_CREDENTIAL_TTL_SECONDS)
    token, _ = _issue_obo_token(
        app_id=ref, user_id=int(user_id), tenant_id=int(tenant_id), subject_kind="user", config=config
    )
    return token


class DevCredentialService:
    @classmethod
    async def issue(cls, actor, principal, request: DevCredentialRequest) -> dict:
        """Mint a credential for ``actor`` (a Desktop actor) bound to ``principal``'s session.

        Raises ``AppCloudWorkbenchPermissionError`` (16234) when the employee holds no
        ``plugin_workbench_cloud`` menu and is not an administrator, and
        ``AppPackageInvalidError`` (16202) when a declared knowledge base cannot be resolved —
        the same answers a publish gives, so the Desktop shows the same copy.
        """
        from bisheng.app_publish.domain.services.app_credential_service import HOSTED_APP_TOKEN_ENV
        from bisheng.app_publish.domain.services.capability_bus_service import (
            MODEL_API_KEY_ENV,
            MODEL_BASE_URL_ENV,
            MODEL_BASE_URL_RESERVED_ENV,
            _resolve_knowledge_refs,
            derive_scopes,
            model_face_base_url,
        )

        if not await _is_administrator(actor) and not await _holds_cloud_menu(actor):
            raise AppCloudWorkbenchPermissionError()
        tenant_id, user_id = int(actor.tenant_id), int(actor.user_id)
        declaration = request.capabilities
        knowledge = await _resolve_knowledge_refs(declaration, tenant_id=tenant_id)
        broken = [one.label for one in knowledge if not one.resolved]
        if broken:
            raise AppPackageInvalidError(
                msg="声明的知识库无法解析: " + ", ".join(broken),
                details={"reason": "knowledge_reference_invalid", "labels": broken},
                hints=["按管理后台里的知识库名称或 id 修正 capabilities.knowledge_bases 后重试"],
            )
        async with get_async_db_session() as session, session.begin():
            subject = await DevCredentialSubjectDao.aupsert(
                session,
                tenant_id=tenant_id,
                user_id=user_id,
                dsh_session_id=str(principal.session_id),
                session_reference=getattr(principal, "platform_reference", None),
                slug=request.slug,
                declaration=_stored_declaration(declaration, knowledge),
            )
            subject_id = int(subject.id)
        operator = AuditOperator(user_id=user_id, tenant_id=tenant_id)
        await cls._trim(subject_id, operator)
        expires_at = datetime.now().replace(microsecond=0) + timedelta(seconds=DEV_CREDENTIAL_TTL_SECONDS)
        issued = await CredentialService.issue(
            tenant_id=tenant_id,
            subject_kind=SUBJECT_KIND_DEV_CREDENTIAL,
            subject_id=subject_id,
            request=KeyIssueRequest(
                name=f"dev:{request.slug}", scopes=derive_scopes(declaration), expires_at=expires_at
            ),
            created_by=user_id,
            audit_operator=operator,
        )
        ref = dev_capability_ref(subject_id)
        env = {HOSTED_APP_TOKEN_ENV: issued.plaintext}
        platform_base = _platform_api_base()
        if platform_base:
            env[PLATFORM_API_BASE_ENV] = platform_base
        if declaration.models:
            env[MODEL_API_KEY_ENV] = issued.plaintext
            base_url = model_face_base_url()
            if base_url:
                env[MODEL_BASE_URL_ENV] = base_url
                env[MODEL_BASE_URL_RESERVED_ENV] = base_url
        logger.info(
            "app_publish.dev_credential_issued subject_id={} user_id={} slug={} scopes={}",
            subject_id,
            user_id,
            request.slug,
            issued.scopes,
        )
        return {
            "credential_id": issued.id,
            "token": issued.plaintext,
            "expires_at": expires_at,
            "access_token": _issue_access_token(ref, user_id, tenant_id),
            "capability_ref": ref,
            "env": env,
            "declaration": {
                "models": [one.name for one in declaration.models],
                "knowledge": [
                    {"label": one.label, "knowledge_id": one.knowledge_id, "knowledge_name": one.knowledge_name}
                    for one in knowledge
                ],
            },
        }

    @staticmethod
    async def _trim(subject_id: int, operator: AuditOperator) -> int:
        """Keep the newest ``DEV_CREDENTIAL_KEEP_PREVIOUS`` live credentials; revoke the rest."""
        rows = await CredentialRepository.list_by_subject(
            SUBJECT_KIND_DEV_CREDENTIAL, subject_id, include_revoked=False
        )
        live = sorted((row for row in rows if row.is_valid_at(datetime.now())), key=lambda row: row.id, reverse=True)
        revoked = 0
        for row in live[DEV_CREDENTIAL_KEEP_PREVIOUS:]:
            await CredentialService.revoke(
                SUBJECT_KIND_DEV_CREDENTIAL,
                subject_id,
                int(row.id),
                reason=REVOKE_REASON_REISSUED,
                audit_operator=operator,
            )
            revoked += 1
        return revoked


# ---------------------------------------------------------------------------
# Resolution: who is behind a ``bs-dev-`` token right now
# ---------------------------------------------------------------------------


async def _load_subject(subject_id: int) -> DevCredentialSubject | None:
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            return await DevCredentialSubjectDao.aget(session, int(subject_id))


def _session_active_sync(session_id: str) -> bool:
    from bisheng.dsh.domain.repositories.local_session import DshSessionRepository
    from bisheng.dsh.operations_runtime import repository_scope

    with bypass_tenant_filter(), repository_scope(DshSessionRepository) as repository:
        row = repository.get(session_id)
        if row is None or row.state != "ACTIVE":
            return False
        return row.expires_at > datetime.utcnow()


async def _session_active(subject: DevCredentialSubject) -> bool:
    reference = subject.session_reference
    if reference is None:
        return await run_in_threadpool(_session_active_sync, subject.dsh_session_id)
    from bisheng.common.errcode.platform_auth import PlatformAuthError
    from bisheng.user.platform_auth_runtime import platform_auth_service

    if (
        not isinstance(reference, dict)
        or reference.get("kind") != "platform_session"
        or reference.get("session_id") != subject.dsh_session_id
        or reference.get("user_id") != subject.user_id
        or reference.get("tenant_id") != subject.tenant_id
    ):
        return False
    try:
        await platform_auth_service().validate_reference(reference)
    except PlatformAuthError as error:
        if error.http_status == 503:
            raise
        return False
    return True


async def _person_still_entitled(subject: DevCredentialSubject) -> bool:
    from bisheng.app_runtime.domain.services.desktop_apps_service import current_global_super
    from bisheng.user.domain.repositories.runtime_identity import current_runtime_person

    person = await current_runtime_person(int(subject.user_id))
    if person is None:
        return False
    _user, tenant = person
    if int(tenant) != int(subject.tenant_id):
        return False
    actor = SimpleNamespace(
        user_id=int(subject.user_id),
        tenant_id=int(subject.tenant_id),
        is_global_super=bool(await current_global_super(int(subject.user_id))),
    )
    return await _is_administrator(actor) or await _holds_cloud_menu(actor)


async def resolve_dev_credential(row: ApiCredential) -> OpenApiPrincipal:
    """``SUBJECT_RESOLVERS['dev_credential']`` — registered from the composition root.

    Every refusal is the same 26002 on purpose: a token that stopped working does not
    tell its holder whether the person was disabled, logged out or lost the menu.
    """
    subject = await _load_subject(int(row.subject_id))
    if subject is None or int(subject.tenant_id) != int(row.tenant_id or 0):
        raise OpenApiCredentialInvalidError()
    if not await _session_active(subject):
        raise OpenApiCredentialInvalidError()
    if not await _person_still_entitled(subject):
        raise OpenApiCredentialInvalidError()
    return OpenApiPrincipal(
        credential_id=row.id,
        actor_kind=SUBJECT_KIND_DEV_CREDENTIAL,
        actor_id=int(subject.id),
        actor_name=subject.slug,
        subject_ref=subject.capability_ref,
        tenant_id=row.tenant_id,
        resource_owner_user_id=int(subject.user_id),
        scopes=frozenset(row.scopes or []),
        mode="S",
        authorization_subject_type="user",
        authorization_subject_id=int(subject.user_id),
        # Like a hosted application: the routes that execute "as a person" are
        # refused for this subject (26052); only the capability faces admit it.
        effective_user_id=None,
    )


def assert_dev_credential_executable(credential: ApiCredential, snapshot) -> None:
    """``SUBJECT_EXECUTION_GUARDS['dev_credential']`` — the synchronous twin for queued work."""
    from sqlmodel import select

    from bisheng.core.database import get_sync_db_session

    with bypass_tenant_filter(), get_sync_db_session() as session:
        subject = session.exec(
            select(DevCredentialSubject).where(DevCredentialSubject.id == int(credential.subject_id))
        ).first()
    if subject is None or int(subject.tenant_id) != int(credential.tenant_id or 0):
        raise OpenApiCredentialInvalidError()
    from bisheng.utils.async_utils import run_async_safe

    if not run_async_safe(_session_active(subject)):
        raise OpenApiCredentialInvalidError()


# ---------------------------------------------------------------------------
# The declaration the capability bus reads for a ``dev:`` reference
# ---------------------------------------------------------------------------


async def load_dev_declaration(ref: str):
    """``EffectiveDeclaration`` of a development subject, or ``None`` when ``ref`` is not one / is gone."""
    from bisheng.app_publish.domain.services.capability_bus_service import DeclaredKnowledge, EffectiveDeclaration

    subject_id = dev_subject_id_of(ref)
    if subject_id is None:
        return None
    subject = await _load_subject(subject_id)
    if subject is None:
        return None
    declaration = subject.declaration or {}
    knowledge = tuple(
        DeclaredKnowledge(
            label=str(one.get("label") or ""),
            knowledge_id=one.get("knowledge_id"),
            knowledge_name=str(one.get("knowledge_name") or ""),
        )
        for one in declaration.get("knowledge") or []
    )
    return EffectiveDeclaration(
        app_id=ref,
        tenant_id=int(subject.tenant_id),
        version_id="dev",
        app_name=subject.slug,
        models=tuple(str(name) for name in declaration.get("models") or []),
        knowledge=knowledge,
    )


__all__ = [
    "DEV_CREDENTIAL_TTL_SECONDS",
    "DevCredentialRequest",
    "DevCredentialService",
    "assert_dev_credential_executable",
    "load_dev_declaration",
    "resolve_dev_credential",
]
