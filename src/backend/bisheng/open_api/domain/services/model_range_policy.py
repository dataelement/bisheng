"""Which models a credential may call, and who the call is attributed to (F051 D7).

Two things are decided here and neither of them reads a request header for its
answer:

* **range** comes from the credential's subject — a service-account key gets the
  whole tenant's enabled set, a hosted application gets its effective capability
  declaration intersected with that set;
* **subject** (audit attribution only) comes from a signed short-lived access
  token, never from a header a caller could simply write.

The two ports are defined here and their implementations belong elsewhere — the
declaration read to F055, token verification to F054 — but **both are installed
by one caller**, ``app_publish/composition.py``, because registering one without
the other is the shape that hurts: a readable declaration plus an unverifiable
token would serve every call while attributing all of them to the application
itself. Their defaults fail closed, so a hosted-app credential that appears in a
process which did not wire that composition root is refused rather than let
through with the tenant-wide range.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from loguru import logger

from bisheng.common.errcode.knowledge import KnowledgeUnificationError
from bisheng.common.errcode.model_face import (
    ModelFaceAccessTokenRefusedError,
    ModelFaceCatalogUnavailableError,
    ModelFaceError,
    ModelFaceIdentityHeaderRefusedError,
    ModelFaceModelRevokedError,
)
from bisheng.llm.domain.services.model_catalog import ModelRange, ResolvedModel
from bisheng.open_api.domain.context import OpenApiPrincipal

ACCESS_TOKEN_HEADER = "X-BiSheng-Access-Token"
END_USER_HEADER = "X-End-User"

SUBJECT_KIND_USER = "user"
SUBJECT_KIND_APP_SELF = "app_self"

HOSTED_APP_ACTOR_KIND = "hosted_app"
#: F006: a cloud workbench's local-development credential — the same declared
#: range, but the subject is the employee the credential was issued to.
DEV_CREDENTIAL_ACTOR_KIND = "dev_credential"
CAPABILITY_BUS_ACTOR_KINDS = frozenset({HOSTED_APP_ACTOR_KIND, DEV_CREDENTIAL_ACTOR_KIND})


@dataclass(frozen=True, slots=True)
class AccessSubject:
    user_id: int
    preview_session: str | None = None
    expires_at: int | None = None


@dataclass(frozen=True, slots=True)
class ResolvedSubject:
    subject_kind: str
    subject_id: int | None = None
    app_id: str | None = None


class HostedAppDeclarationPort(Protocol):
    """Reads a hosted application's **effective** capability declaration.

    ``None`` means "cannot tell right now" and must lead to a refusal; an empty
    frozenset means "declared zero models", which refuses every model by name
    with a different code.
    """

    async def declared_model_names(self, app_id: str, tenant_id: int) -> frozenset[str] | None: ...

    async def assert_model_binding(
        self, principal: OpenApiPrincipal, requested: str, resolved: ResolvedModel
    ) -> None: ...


class AccessSubjectVerifierPort(Protocol):
    """Verifies the short-lived access token app-proxy issues per visitor."""

    def verify(self, token: str, *, app_id: str, tenant_id: int) -> AccessSubject | None: ...


class _UnregisteredDeclarationPort:
    async def declared_model_names(self, app_id: str, tenant_id: int) -> frozenset[str] | None:
        logger.error(
            "model_range_policy.declaration_port_missing | app_id={} tenant_id={}",
            app_id,
            tenant_id,
        )
        return None


class _NullAccessSubjectVerifier:
    def verify(self, token: str, *, app_id: str, tenant_id: int) -> AccessSubject | None:
        return None


_declaration_port: HostedAppDeclarationPort = _UnregisteredDeclarationPort()
_access_subject_verifier: AccessSubjectVerifierPort = _NullAccessSubjectVerifier()


def register_hosted_app_declaration_port(port: HostedAppDeclarationPort) -> None:
    global _declaration_port
    _declaration_port = port


def register_access_subject_verifier(port: AccessSubjectVerifierPort) -> None:
    global _access_subject_verifier
    _access_subject_verifier = port


def get_hosted_app_declaration_port() -> HostedAppDeclarationPort:
    return _declaration_port


def get_access_subject_verifier() -> AccessSubjectVerifierPort:
    return _access_subject_verifier


def _header(headers: Mapping[str, str] | None, name: str) -> str | None:
    if headers is None:
        return None
    value = headers.get(name)
    if value is None:
        # Starlette headers are case-insensitive; a plain dict in a test is not.
        lowered = name.lower()
        for key, candidate in headers.items():
            if key.lower() == lowered:
                value = candidate
                break
    return value


async def assert_hosted_model_binding(principal: OpenApiPrincipal, requested: str, resolved: ResolvedModel) -> None:
    """The effective UUID binding must agree with the actual provider identity."""
    if principal.actor_kind != HOSTED_APP_ACTOR_KIND:
        return
    admit = getattr(_declaration_port, "assert_model_binding", None)
    if not callable(admit):
        raise ModelFaceCatalogUnavailableError()
    try:
        if await admit(principal, requested, resolved) is not None:
            raise ModelFaceCatalogUnavailableError()
    except ModelFaceError:
        raise
    except KnowledgeUnificationError as error:
        if error.code == 10994:
            raise ModelFaceCatalogUnavailableError(exception=error) from error
        raise ModelFaceModelRevokedError(model=requested, exception=error) from error
    except Exception as error:
        raise ModelFaceCatalogUnavailableError(exception=error) from error


async def _dev_credential_range(principal: OpenApiPrincipal, access_token: str | None):
    """F006: the declared range of a development subject; the subject is always the employee.

    The visitor header is optional here — locally the Desktop injects the employee's
    own token so the service sees the same headers as online — but when present it
    must name that same employee: a token for somebody else is a forgery, not a
    delegation.
    """
    ref = principal.subject_ref or ""
    employee = int(principal.authorization_subject_id)
    if access_token is not None:
        verified = _access_subject_verifier.verify(access_token, app_id=ref, tenant_id=principal.tenant_id)
        if verified is None or int(verified.user_id) != employee or getattr(verified, "preview_session", None):
            raise ModelFaceAccessTokenRefusedError()
    subject = ResolvedSubject(subject_kind=SUBJECT_KIND_USER, subject_id=employee, app_id=ref)
    try:
        declared = await _declaration_port.declared_model_names(ref, principal.tenant_id)
    except Exception as exc:
        raise ModelFaceCatalogUnavailableError(exception=exc) from exc
    if declared is None:
        raise ModelFaceCatalogUnavailableError()
    return ModelRange(kind="declared", declared=frozenset(declared)), subject


async def resolve_range_and_subject(
    principal: OpenApiPrincipal,
    headers: Mapping[str, str] | None = None,
) -> tuple[ModelRange, ResolvedSubject]:
    """Decide the callable range and the audit subject, in a fixed order.

    The order is part of the contract, not an implementation detail: a caller
    that sent a header it should not have must always be told about the header,
    even when the model name happens to be wrong too. Otherwise an agent's
    correction loop gets a different answer each round.

    1. delegation-style identity header → refuse (26505)
    2. access token header → refuse or verify (26504)
    3. establish the range (26516 / declaration)
    4. name resolution — done by the caller, against the range returned here
    """

    if _header(headers, END_USER_HEADER) is not None:
        # The shared /api/v2 base validates this header's format and then adopts
        # it without a word. This face carries no delegation at all, so a
        # well-formed value is refused here rather than quietly believed.
        raise ModelFaceIdentityHeaderRefusedError()

    access_token = _header(headers, ACCESS_TOKEN_HEADER)

    if principal.actor_kind == DEV_CREDENTIAL_ACTOR_KIND:
        return await _dev_credential_range(principal, access_token)
    if principal.actor_kind != HOSTED_APP_ACTOR_KIND:
        if access_token is not None:
            # No third party is present in local development, so a service
            # account key presenting a visitor token is a forgery attempt, not
            # a mistake worth tolerating.
            raise ModelFaceAccessTokenRefusedError()
        return ModelRange(kind="tenant"), ResolvedSubject(
            subject_kind=principal.actor_kind,
            subject_id=principal.actor_id,
        )

    # ``subject_ref`` is ``app.id`` (a uuid); ``actor_name`` is the application's
    # *display name*, which is what this used to read. The two are never
    # interchangeable: the declaration lookup keys on the uuid and the call
    # record's ``app_id`` column is queried by it, so a display name here made
    # every hosted-app model call resolve its declaration against a name and
    # land in the ledger under one (F055 T055 note ①). Falling back to
    # ``actor_name`` is not an option — a wrong id must fail closed, and
    # ``declared_model_names`` answering ``None`` is exactly that.
    app_id = principal.subject_ref or ""

    # Step 2 before step 3, always: a forged or expired token is refused whether
    # or not the declaration happens to be readable this second. Reading the
    # declaration first would answer 26516 ("cannot tell right now, try again")
    # to a caller whose token is permanently invalid.
    verified = None
    subject = ResolvedSubject(subject_kind=SUBJECT_KIND_APP_SELF, app_id=app_id)
    if access_token is not None:
        verified = _access_subject_verifier.verify(
            access_token,
            app_id=app_id,
            tenant_id=principal.tenant_id,
        )
        if verified is None:
            # An expired or forged token must not degrade to "the app itself" —
            # that would make attribution something the caller can steer.
            raise ModelFaceAccessTokenRefusedError()
        subject = ResolvedSubject(
            subject_kind=SUBJECT_KIND_USER,
            subject_id=verified.user_id,
            app_id=app_id,
        )

    if principal.preview_session_id:
        from bisheng.open_api.domain.services.preview_context import revalidate_preview

        context = await revalidate_preview(principal)
        if verified is None or (verified.user_id, verified.preview_session) != (
            context.viewer_user_id,
            context.session_id,
        ):
            raise ModelFaceAccessTokenRefusedError()
    elif access_token is not None and getattr(verified, "preview_session", None):
        raise ModelFaceAccessTokenRefusedError()
    try:
        declared = await _declaration_port.declared_model_names(app_id, principal.tenant_id)
    except Exception as exc:
        raise ModelFaceCatalogUnavailableError(exception=exc) from exc
    if declared is None:
        raise ModelFaceCatalogUnavailableError()

    return ModelRange(kind="declared", declared=frozenset(declared)), subject


__all__ = [
    "ACCESS_TOKEN_HEADER",
    "CAPABILITY_BUS_ACTOR_KINDS",
    "DEV_CREDENTIAL_ACTOR_KIND",
    "END_USER_HEADER",
    "HOSTED_APP_ACTOR_KIND",
    "SUBJECT_KIND_APP_SELF",
    "SUBJECT_KIND_USER",
    "AccessSubject",
    "AccessSubjectVerifierPort",
    "HostedAppDeclarationPort",
    "ResolvedSubject",
    "assert_hosted_model_binding",
    "get_access_subject_verifier",
    "get_hosted_app_declaration_port",
    "register_access_subject_verifier",
    "register_hosted_app_declaration_port",
    "resolve_range_and_subject",
]
