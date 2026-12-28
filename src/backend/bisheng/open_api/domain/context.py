"""Immutable identities propagated through Open API execution paths."""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Literal

from pydantic import BaseModel, ConfigDict

from bisheng.open_api.domain.scopes import is_scope_granted


class OpenApiPrincipal(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    credential_id: int
    actor_kind: Literal["service_account", "natural_person", "hosted_app", "dev_credential"]
    actor_id: int
    actor_name: str
    tenant_id: int
    # The subject's non-integer identity, when its kind has one. ``hosted_app``
    # is the only such kind today: ``actor_id`` is the ``hosted_app_subject``
    # surrogate (``subject_id`` is an integer column) while the application is
    # addressed everywhere else by its uuid ``app.id``, which is what this
    # carries. Defaulted so a principal cached by an older release still
    # validates.
    subject_ref: str | None = None
    resource_owner_user_id: int | None
    scopes: frozenset[str]
    mode: Literal["S", "D"] = "S"
    authorization_subject_type: Literal["service_account", "user"]
    authorization_subject_id: int
    effective_user_id: int | None
    preview_session_id: str | None = None
    preview_version_id: str | None = None
    preview_purpose: str | None = None
    preview_viewer_user_id: int | None = None
    preview_capability_user_id: int | None = None
    preview_obo_expires_at: int | None = None
    on_behalf_of_user_id: int | None = None
    end_user_id: str | None = None

    def has_scope(self, scope: str) -> bool:
        # Implied scopes are resolved here; ``scopes`` keeps the issued grant.
        return is_scope_granted(scope, self.scopes)


class OpenApiExecutionSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: int
    actor_kind: Literal["service_account", "natural_person", "hosted_app", "dev_credential"]
    actor_id: int
    authorization_subject_type: Literal["service_account", "user"]
    authorization_subject_id: int
    resource_owner_user_id: int | None
    effective_user_id: int | None
    preview_session_id: str | None = None
    preview_version_id: str | None = None
    preview_purpose: str | None = None
    preview_viewer_user_id: int | None = None
    preview_capability_user_id: int | None = None
    preview_obo_expires_at: int | None = None
    mode: Literal["S", "D"]
    credential_id: int | None
    trace_id: str
    channel: Literal["open_api_v2", "public_v3"]
    # Privilege facts resolved once at the synchronous entry point so the async
    # (Celery) leg authorizes against the same identity instead of silently
    # re-deriving a weaker one. Defaults keep in-flight messages produced by an
    # older release valid, and keep ``from_principal`` (v2) byte-identical.
    # ``PermissionActor`` force-clears both for service accounts, so a forged
    # snapshot cannot buy privilege on that path.
    super_admin: bool = False
    tenant_admin_tenant_ids: frozenset[int] = frozenset()

    @property
    def acts_as_platform_user(self) -> bool:
        """The call runs as one known platform user: a PAT holder or an X-On-Behalf-Of target.

        ``effective_user_id`` alone is not enough: a public v3 (guest link) snapshot
        also carries it, but there it names the link's default operator, not the visitor.
        """
        return (
            self.channel == "open_api_v2"
            and self.actor_kind in ("natural_person", "service_account")
            and self.effective_user_id is not None
        )

    @classmethod
    def from_principal(cls, principal: OpenApiPrincipal, *, trace_id: str) -> OpenApiExecutionSnapshot:
        return cls(
            tenant_id=principal.tenant_id,
            actor_kind=principal.actor_kind,
            actor_id=principal.actor_id,
            authorization_subject_type=principal.authorization_subject_type,
            authorization_subject_id=principal.authorization_subject_id,
            resource_owner_user_id=principal.resource_owner_user_id,
            effective_user_id=principal.effective_user_id,
            mode=principal.mode,
            credential_id=principal.credential_id,
            trace_id=trace_id,
            channel="open_api_v2",
            preview_session_id=principal.preview_session_id,
            preview_version_id=principal.preview_version_id,
            preview_purpose=principal.preview_purpose,
            preview_viewer_user_id=principal.preview_viewer_user_id,
            preview_capability_user_id=principal.preview_capability_user_id,
            preview_obo_expires_at=principal.preview_obo_expires_at,
        )


current_open_api_principal: ContextVar[OpenApiPrincipal | None] = ContextVar("current_open_api_principal", default=None)


def get_current_open_api_principal() -> OpenApiPrincipal | None:
    return current_open_api_principal.get()


def set_current_open_api_principal(principal: OpenApiPrincipal | None) -> Token:
    return current_open_api_principal.set(principal)


def reset_current_open_api_principal(token: Token) -> None:
    current_open_api_principal.reset(token)
