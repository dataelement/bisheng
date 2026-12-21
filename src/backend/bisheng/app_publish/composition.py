"""Composition root of the publish pipeline (design D16).

One function, :func:`register`, called once per **process**. It subscribes F055
to the events F054 publishes and installs the ``hosted_app`` credential subject
resolver — the wiring that cannot be resolved lazily at the call site: nobody
imports this module in order to delete an application or to authenticate a
runtime credential, so both have to be installed up front.

**It must be called from two places, and only calling one is the worst
outcome.** The API process handles deletions from the detail page; the Celery
worker runs the approval outbox and anything a task triggers. Wire only the API
and everything works when a developer tests it by hand, while in production the
worker never cancels an in-flight approval — and the trail is a single log
line. The two call sites are ``main.py``'s ``lifespan`` and ``worker/main.py``'s
``on_worker_init``.

Why the scenario handler is *not* registered here: the runtime handler factory
builds it from a hard-coded branch, on demand, in whichever process asks. That
is deliberate — a registry filled by a composition root fails exactly the way
K1 ③ warns about (approval passes, the factory finds no handler, the outbox
records a failure and the application silently never goes online) whenever the
root has not run. A branch that imports what it needs cannot be forgotten.
:func:`register` therefore *verifies* the branch resolves and leaves the
mechanism alone.
"""

from __future__ import annotations

from loguru import logger

from bisheng.app_publish.domain.services.app_publish_scenario_handler import SCENARIO_CODE

_app_reference_read_runtime = None


def _app_reference_runtime(identity_port, authorization_context=None):
    from bisheng.app_publish.application.reference_access import HostedAppReferenceReadRuntime
    from bisheng.app_publish.application.reference_source_owner import HostedAppReferenceSourceOwner
    from bisheng.knowledge.application.reference_read_legacy_evidence import KnowledgeReferenceReadLegacyEvidence
    from bisheng.knowledge.application.source_read_target_owner import KnowledgeSourceReadTargetOwner
    from bisheng.llm.application.source_read_target_owner import ModelSourceReadTargetOwner
    from bisheng.resource_reference.application.contracts import SourceType, TargetType
    from bisheng.resource_reference.application.source_verification import SourceReadVerifier
    from bisheng.resource_reference.domain.repositories.source_read_repository import SourceReadRepository

    owner = HostedAppReferenceSourceOwner(authorization_context=authorization_context)
    verifier = SourceReadVerifier({SourceType.HOSTED_APP_VERSION: owner}, identity_port)
    legacy = KnowledgeReferenceReadLegacyEvidence(verifier)
    model = ModelSourceReadTargetOwner(verifier, legacy_evidence=legacy)
    knowledge = KnowledgeSourceReadTargetOwner(verifier, legacy_evidence=legacy)
    return HostedAppReferenceReadRuntime(
        owner,
        verifier,
        SourceReadRepository(verifier),
        {TargetType.MODEL: model, TargetType.KNOWLEDGE_SPACE: knowledge, TargetType.KNOWLEDGE_FILE: knowledge},
    )


def _app_user_reference_runtime(authorization_context=None):
    from bisheng.app_publish.application.reference_read_identity import AppManagementSourceReadIdentity

    return _app_reference_runtime(AppManagementSourceReadIdentity(authorization_context), authorization_context)


async def on_app_deleted_revoke_credential(*, app_id: str, actor_user_id: int, tenant_id: int) -> None:
    """Revoke the deleted application's runtime credential (AC-58).

    A **separate** subscriber from :func:`on_app_deleted` rather than two steps
    in one: the hook fan-out collects failures per subscriber, so cancelling the
    approval and killing the key each get audited on their own instead of one
    swallowing the other's failure.

    Deliberately not paired with a re-issue anywhere: going offline deactivates
    the subject through :func:`resolve_hosted_app` (the application is no longer
    ``online``) and resuming revives the same key, so only deletion is terminal.
    """
    from bisheng.app_publish.domain.services.app_credential_service import AppRuntimeCredentialService

    await AppRuntimeCredentialService.revoke(app_id)


async def on_app_deleted(*, app_id: str, actor_user_id: int, tenant_id: int) -> None:
    """Cancel whatever release of this application was still under approval (AC-35).

    Notifies the **approvers**, not the applicant: the applicant is the person
    who just pressed delete. The approvers are the ones left holding a task
    that points at an application which no longer exists.

    Raising here does **not** roll the deletion back — by the time hooks run the
    container and the volume are already gone, and undoing the state change
    would leave "the app exists but its data does not". F054 records the failure
    as ``app.delete_hook_failed`` instead, and the publish face judges "was this
    cancelled" from the application's own state rather than trusting that this
    hook arrived (design D10).
    """
    from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService

    instance = await ApprovalCenterService.cancel_instance_by_business(
        scenario_code=SCENARIO_CODE,
        business_resource_type="app",
        business_resource_id=str(app_id),
        tenant_id=int(tenant_id or 0),
        reason="应用已删除, 发布申请自动取消",
        operator_user_id=int(actor_user_id or 0),
    )
    if instance is not None:
        logger.info(f"app_publish.release_cancelled app_id={app_id} instance_id={instance.id}")


async def on_app_deleted_secrets(*, app_id: str, actor_user_id: int, tenant_id: int) -> None:
    from bisheng.app_publish.application.runtime_secrets import delete_for_app

    await delete_for_app(app_id)


async def _capability_env(*, app_id: str, capabilities) -> dict[str, str]:
    """``runtime_env_ports`` provider — the environment one hosted container starts with.

    Issuing happens here, at the last possible moment before the container is
    created (design D13): the plaintext is returned once, injected, and never
    stored, and the previous instance's key is revoked by the same call.

    ``capabilities`` is the declaration of the version **about to run**, handed
    over by the caller. Reading it back through the application row would find
    the version that is running *now*, i.e. the old one, and derive the old
    scopes for the new container.
    """
    from bisheng.app_publish.domain.services.capability_bus_service import (
        parse_declaration,
        runtime_capability_env,
    )

    return await runtime_capability_env(app_id, declaration=parse_declaration(capabilities))


def register() -> None:
    """Install F055's subscriptions in this process. Safe to call more than once.

    Idempotence is by callable identity inside
    ``lifecycle_hooks.register_app_deleted_hook``, which matters because a
    worker that re-initialises would otherwise cancel the same approval twice.
    """
    from bisheng.app_publish.application.reference_access import configure_hosted_app_reference_runtimes
    from bisheng.app_publish.application.reference_read_identity import AppSourceReadIdentity

    global _app_reference_read_runtime
    if _app_reference_read_runtime is None:
        _app_reference_read_runtime = _app_reference_runtime(AppSourceReadIdentity())
    configure_hosted_app_reference_runtimes(_app_reference_read_runtime, _app_user_reference_runtime)

    from bisheng.app_publish.domain.services.app_credential_service import (
        assert_hosted_app_executable,
        resolve_hosted_app,
    )
    from bisheng.app_publish.domain.services.capability_bus_service import HostedAppDeclarationAdapter
    from bisheng.app_publish.domain.services.dev_credential_service import (
        assert_dev_credential_executable,
        resolve_dev_credential,
    )
    from bisheng.app_runtime.domain.services import lifecycle_hooks
    from bisheng.app_runtime.domain.services.entry_authz_service import AccessSubjectVerifier
    from bisheng.app_runtime.domain.services.runtime_env_ports import register_capability_env_provider
    from bisheng.open_api.domain.models.api_credential import SUBJECT_KIND_DEV_CREDENTIAL, SUBJECT_KIND_HOSTED_APP
    from bisheng.open_api.domain.services.credential_validator import SUBJECT_RESOLVERS
    from bisheng.open_api.domain.services.execution_context import SUBJECT_EXECUTION_GUARDS
    from bisheng.open_api.domain.services.model_range_policy import (
        register_access_subject_verifier,
        register_hosted_app_declaration_port,
    )

    lifecycle_hooks.register_app_deleted_hook(on_app_deleted)
    lifecycle_hooks.register_app_deleted_hook(on_app_deleted_revoke_credential)
    lifecycle_hooks.register_app_deleted_hook(on_app_deleted_secrets)
    # Registered here rather than declared in ``open_api`` so the dependency
    # keeps pointing F055 → the credential base and never back (F049 design D2:
    # "defined and registered by F055"). Until this runs, a ``hosted_app``
    # credential is refused with 26002 by ``_resolve_from_database`` — which is
    # the fail-closed behaviour we want in a process that did not wire F055.
    from bisheng.app_publish.application.preview_access import PreviewCapabilityProvider
    from bisheng.open_api.domain.services.preview_context import register_preview_provider

    register_preview_provider(PreviewCapabilityProvider())
    SUBJECT_RESOLVERS[SUBJECT_KIND_HOSTED_APP] = resolve_hosted_app
    # The same registration for the asynchronous leg. **Both or neither** — a
    # process that resolves the subject at admission but cannot re-check it at
    # execution would let a queued task outlive the stop that was supposed to
    # end it, so this pair belongs in one function.
    SUBJECT_EXECUTION_GUARDS[SUBJECT_KIND_HOSTED_APP] = assert_hosted_app_executable
    # F006: the cloud workbench's local-development credential, same pair, same rule.
    SUBJECT_RESOLVERS[SUBJECT_KIND_DEV_CREDENTIAL] = resolve_dev_credential
    SUBJECT_EXECUTION_GUARDS[SUBJECT_KIND_DEV_CREDENTIAL] = assert_dev_credential_executable
    # The capability bus, in three registrations that must land together.
    #
    # ``model_range_policy`` defines two ports and fails closed on both: an
    # unregistered declaration port answers 26516 to every hosted-app model
    # call, and an unregistered verifier turns every visitor token into a
    # refusal. Registering one without the other is the shape that hurts —
    # a readable declaration plus an unverifiable token would attribute every
    # call to 「应用自身」 while still serving it.
    #
    # The access-token verifier is F054's by ownership (it issues the token) and
    # is installed from here because F055 is the only composition root either
    # side has. The dependency still points F055 → F054 → nothing.
    register_hosted_app_declaration_port(HostedAppDeclarationAdapter())
    register_access_subject_verifier(AccessSubjectVerifier())
    # And the injection side: F054's start path asks this provider for the
    # environment a hosted application needs, so ``app_runtime`` never imports
    # ``app_publish`` (RULE-5). Unregistered = no capability environment, which
    # is exactly right in a process that did not wire F055.
    register_capability_env_provider(_capability_env)
    logger.debug(
        "app_publish.composition registered (app-deleted hooks + hosted_app subject resolver and guard "
        "+ capability declaration port, access-subject verifier and runtime env provider)"
    )
