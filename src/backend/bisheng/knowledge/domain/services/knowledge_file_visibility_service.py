"""F029 KnowledgeFileVisibilityService.

Implements the two-layer F048 ``visible`` filter shared by
KnowledgeSpaceChatService.chat_folder, WorkStationService.queryChunksFromDB
and CitationResolveService.

Design rationale: see
features/v2.6.0/029-knowledge-qa-permission-filter/spec.md §4 (AD-01/02/03/08).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from fastapi import Request

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.knowledge_space import SpacePermissionDeniedError
from bisheng.common.errcode.permission import InvalidCatalogActionError
from bisheng.core.config.settings import KnowledgeQAFilterConf
from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeState, KnowledgeTypeEnum
from bisheng.knowledge.domain.repositories.retrieval_file_repository import KnowledgeRetrievalFileRepository
from bisheng.knowledge.domain.services.knowledge_processing_guard import require_space_processing_idle
from bisheng.permission.application.access import get_f048_resource_adapter
from bisheng.permission.application.business_authorization import (
    batch_check_business_actions,
    batch_check_verified_business_actions,
    batch_check_verified_business_visible,
)
from bisheng.permission.application.identity import resolve_permission_actor
from bisheng.permission.domain.services.data_scope import DATA_SCOPE_ALL

_FILE_PERMISSION_BATCH_SIZE = 100


@dataclass
class IndexFilter:
    """Index-layer filter to be injected into Milvus / ES search_kwargs.

    Strategy values:
    - ``in``    — ``document_id in [visible ids]``; small visible set.
    - ``notin`` — ``document_id not in [excluded ids]``; almost everything
      visible.
    - ``none``  — no index filter; both sides are too large
      (result-layer post-filter alone enforces visibility).
    - ``empty`` — user has zero visible files in the space; caller must skip
      retrieval entirely.
    """

    strategy: str
    milvus_expr: str | None = None
    es_filter: list | None = None
    accessible_size: int = 0
    excluded_ids: list[int] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return self.strategy == "empty"


class KnowledgeFileVisibilityService:
    """Centralised view_file visibility decisions for AI Q&A retrieval paths.

    Mirrors the constructor shape of ``KnowledgeSpaceChatService`` so callers
    can build it from the same FastAPI dependency factory and share the same
    request-scoped login_user.

    Attributes:
        version_repo: injected via the FastAPI factory; used to exclude
            non-primary file ids from the candidate pool.
    """

    def __init__(self, request: Request, login_user: UserPayload):
        self.request = request
        self.login_user = login_user
        # version_repo is attached by the FastAPI dependency factory.
        self.version_repo = None

    # ------------------------------------------------------------------
    # Lazy KnowledgeSpaceService accessor used by the space-level gate.
    # ------------------------------------------------------------------

    def _space_service(self):
        from bisheng.knowledge.domain.services.knowledge_space_service import (
            KnowledgeSpaceService,
        )

        if not hasattr(self, "_knowledge_space_service"):
            self._knowledge_space_service = KnowledgeSpaceService(self.request, self.login_user)
        return self._knowledge_space_service

    def _config(self) -> KnowledgeQAFilterConf:
        """Read the runtime config; fresh lookup keeps Redis cache TTL semantics."""
        try:
            from bisheng.common.services.config_service import settings

            conf = settings.knowledge_qa_filter
        except (AttributeError, ImportError):
            conf = None
        return conf or KnowledgeQAFilterConf()

    # ------------------------------------------------------------------
    # is_space_visible — AC-11
    # ------------------------------------------------------------------

    async def is_space_visible(self, space_id: int) -> bool:
        """Non-throwing wrapper around the concrete space ``visible`` gate.

        Returns False on an ordinary authorization denial. Business/resource
        errors still propagate.
        """
        svc = self._space_service()
        try:
            await svc._require_read_permission(space_id)
            await svc._require_action(
                "knowledge_space",
                space_id,
                "visible",
            )
            return True
        except SpacePermissionDeniedError:
            return False

    # ------------------------------------------------------------------
    # build_index_prefilter — AD-02 strategy decision
    # ------------------------------------------------------------------

    async def build_index_prefilter(
        self,
        space_id: int,
        candidate_file_ids: list[int] | None,
    ) -> IndexFilter:
        """Decide the Milvus / ES filter for the upcoming retrieval round.

        See spec §4 AD-02 for the IN / NOT-IN / none strategy matrix.
        """
        # candidate_file_ids carries the explicit folder / tag business scope.
        # Unlike the permission set, it has NO result-layer backstop
        # (post_filter_retrievable_files enforces visibility and primary
        # version, not folder / tag scope), so whenever it is provided it MUST
        # be pushed down into the index — it can never be dropped via the
        # both-sides-too-large 'none' shortcut.
        has_business_scope = candidate_file_ids is not None

        non_primary_ids = await self._non_primary_ids(space_id)
        space_primary_ids = await self._list_primary_file_ids_in_space(
            space_id,
            non_primary_ids=non_primary_ids,
        )
        candidates = set(space_primary_ids)
        if has_business_scope:
            candidates &= {int(x) for x in candidate_file_ids}

        scoped = await self._batch_visible_file_ids(space_id, candidates)
        await self._require_retrieval_processing_idle(space_id, has_visible_files=bool(scoped))

        if not scoped:
            return IndexFilter(strategy="empty", accessible_size=0)

        k = len(scoped)
        threshold = self._config().index_filter_threshold

        if k <= threshold:
            sorted_ids = sorted(scoped)
            return IndexFilter(
                strategy="in",
                milvus_expr=f"document_id in {sorted_ids}",
                es_filter=[{"terms": {"metadata.document_id": sorted_ids}}],
                accessible_size=k,
            )

        # NOT IN path beats IN when the complement is smaller than the
        # configured threshold. When a business scope is in force we must still
        # push down even past the threshold, so fall back to whichever of the
        # IN / NOT-IN lists is smaller rather than dropping the scope.
        # Historical versions remain in Milvus / ES until explicitly deleted.
        # A NOT-IN filter must therefore exclude them as well as permission-
        # invisible primary files. The result-layer retrievable-file filter is
        # still the hard backstop when this complement is too large to push down.
        complement = sorted((space_primary_ids - scoped) | non_primary_ids)
        if complement and (len(complement) <= threshold or (has_business_scope and len(complement) <= k)):
            return IndexFilter(
                strategy="notin",
                milvus_expr=f"document_id not in {complement}",
                es_filter=[{"bool": {"must_not": {"terms": {"metadata.document_id": complement}}}}],
                accessible_size=k,
                excluded_ids=complement,
            )

        if has_business_scope:
            # Large explicit scope with a large complement: enforce via IN. The
            # folder / tag boundary is correctness, not an optimisation, so a
            # big IN list is preferable to leaking outside it.
            sorted_ids = sorted(scoped)
            return IndexFilter(
                strategy="in",
                milvus_expr=f"document_id in {sorted_ids}",
                es_filter=[{"terms": {"metadata.document_id": sorted_ids}}],
                accessible_size=k,
            )

        # Permission-only path, both sides too large — push the work entirely to
        # the result layer (post_filter_retrievable_files is the backstop).
        return IndexFilter(strategy="none", accessible_size=k)

    # ------------------------------------------------------------------
    # post_filter_visible_files — AD-01 / AD-08
    # ------------------------------------------------------------------

    async def post_filter_visible_files(
        self,
        space_id: int,
        file_ids: Iterable[int],
        *,
        business_read: bool = False,
    ) -> set[int]:
        """Return the subset of ``file_ids`` allowing F048 ``visible``.

        Empty input short-circuits before building the permission context.
        Business rows and permission snapshots are loaded in bounded batches.
        Ordinary and data-scope-narrowed actors reach the exact F048 ``visible``
        decision; full-scope super administrators retain the facade shortcut.
        Detail reads opt into business visibility for same-tenant administrators;
        retrieval and personal membership consumers retain exact visibility.
        """
        return await self._batch_visible_file_ids(space_id, file_ids, business_read=business_read)

    async def _batch_visible_file_ids(
        self,
        space_id: int,
        file_ids: Iterable[int],
        *,
        business_read: bool = False,
    ) -> set[int]:
        """Load bounded business batches and permission snapshots for both filters."""

        normalized_ids = sorted({int(value) for value in file_ids})
        if not normalized_ids:
            return set()

        from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
        from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFileDao

        actor = await resolve_permission_actor(self.login_user)
        unrestricted_super_admin = actor.super_admin and actor.data_scope == DATA_SCOPE_ALL
        knowledge = None
        adapter = None
        if not unrestricted_super_admin:
            knowledge = await KnowledgeDao.aquery_by_id(space_id)
            if knowledge is None:
                return set()
            adapter = await get_f048_resource_adapter("knowledge_file")

        visible_ids: set[int] = set()
        for offset in range(0, len(normalized_ids), _FILE_PERMISSION_BATCH_SIZE):
            batch_ids = normalized_ids[offset : offset + _FILE_PERMISSION_BATCH_SIZE]
            items = await KnowledgeFileDao.aget_file_by_ids(batch_ids)
            items = [item for item in items if item.knowledge_id == space_id and item.file_type != FileType.DIR.value]
            if not items:
                continue
            if unrestricted_super_admin:
                # Preserve the full-scope shortcut; narrowed tokens must still
                # reach the runtime's data-scope checks on verified targets.
                action_map = await batch_check_business_actions(
                    self.login_user,
                    resource_type="knowledge_file",
                    resource_ids=(item.id for item in items),
                    actions=("visible",),
                )
                visible_ids.update(
                    int(item.id) for item in items if "visible" in action_map.get(str(item.id), frozenset())
                )
                continue
            targets = await adapter.resolve_permission_targets_from_rows(
                rows=items,
                knowledge=knowledge,
                actor=actor,
                action="visible",
            )
            try:
                if business_read:
                    actions = await batch_check_verified_business_actions(
                        actor=actor, targets=targets, actions=("visible",)
                    )
                    visible_map = {key: "visible" in codes for key, codes in actions.items()}
                else:
                    visible_map = await batch_check_verified_business_visible(actor=actor, targets=targets)
            except InvalidCatalogActionError:
                # Match the action-list facade: a disabled action adds no access.
                break
            visible_ids.update(
                int(item.id) for item in items if visible_map.get(("knowledge_file", str(item.id)), False)
            )
        return visible_ids

    async def post_filter_retrievable_files(
        self,
        space_id: int,
        file_ids: Iterable[int],
    ) -> set[int]:
        """Return visible successful current-primary files eligible for RAG retrieval.

        Non-primary versions stay indexed by design, so index filters are only
        an optimization. This result-layer intersection is the correctness
        boundary for IN, NOT-IN, and unfiltered retrieval strategies.
        """
        visible_ids = await self.post_filter_visible_files(space_id, file_ids)
        await self._require_retrieval_processing_idle(space_id, has_visible_files=bool(visible_ids))
        if not visible_ids:
            return set()
        successful_ids = await self._successful_file_ids(space_id, visible_ids)
        return successful_ids - await self._non_primary_ids(space_id) if successful_ids else set()

    # ------------------------------------------------------------------
    # Internal helpers (patched by tests via monkeypatch)
    # ------------------------------------------------------------------

    async def _require_retrieval_processing_idle(self, space_id: int, *, has_visible_files: bool) -> None:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if (
            space is None
            or space.type != KnowledgeTypeEnum.SPACE.value
            or (space.state != KnowledgeState.REBUILDING.value and space.model_transition is None)
        ):
            return
        # An independently visible child already proves the original retrieval
        # qualification. Only an empty file scope needs the existing space gate.
        if has_visible_files or await self.is_space_visible(space_id):
            require_space_processing_idle(space, operation="retrieval")

    async def _list_primary_file_ids_in_space(
        self,
        space_id: int,
        *,
        non_primary_ids: set[int] | None = None,
    ) -> set[int]:
        """List successful primary-version file ids without affecting delivery visibility."""
        all_ids = await self._successful_file_ids(space_id)
        excluded = non_primary_ids
        if excluded is None:
            excluded = await self._non_primary_ids(space_id)
        return all_ids - excluded

    async def _successful_file_ids(self, space_id: int, file_ids: Iterable[int] | None = None) -> set[int]:
        """Re-read success and actual SPACE primary links on each retrieval round."""
        async with get_async_db_session() as session:
            return await KnowledgeRetrievalFileRepository().alist_successful_files(
                session, space_id=space_id, file_ids=file_ids
            )

    async def _non_primary_ids(self, space_id: int) -> set[int]:
        """Resolve the set of non-primary file ids for the given space."""
        if self.version_repo is not None:
            excluded = await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([space_id])
            return {int(x) for x in (excluded or [])}

        from bisheng.knowledge.domain.repositories.implementations.knowledge_document_version_repository_impl import (
            KnowledgeDocumentVersionRepositoryImpl,
        )

        async with get_async_db_session() as session:
            repo = KnowledgeDocumentVersionRepositoryImpl(session)
            excluded = await repo.find_non_primary_file_ids_by_knowledge_ids([space_id])
        return {int(x) for x in (excluded or [])}
