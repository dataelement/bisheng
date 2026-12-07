"""F041: knowledge-space retrieval helpers shared by workflow nodes and assistants.

The permission toggle selects whose current view_file rights apply:
ON uses the runner, OFF uses the creator. A missing identity always denies
retrieval. Citation access_scope describes source sharing, not authorization.

Lives in the knowledge domain (not ``workflow/common``) so both workflow nodes and
``AssistantAgent`` can import it without a cross-module workflow dependency.
See ``features/v2.6.0/041-knowledge-space-select-flow-assistant/design.md``
(decisions 1/2/3, gotchas 5.2/5.3/5.10).
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from langchain_core.documents import Document
from loguru import logger
from pydantic import Field

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
from bisheng.permission.application.identity import (
    get_current_permission_actor,
    reset_current_permission_actor,
    set_current_permission_actor,
)
from bisheng.tool.domain.langchain.knowledge import KnowledgeRagTool, KnowledgeRetrieverTool
from bisheng.user.domain.models.user import UserDao

# Default RRF fusion weights [vector, keyword] when the caller supplies none.
# KnowledgeRetrieverTool.rrf_weights is typed List[float]; pydantic v2 rejects an
# explicitly-passed None, so agent-node / assistant callers (which omit weights)
# must be normalized to this list, mirroring RagUtils' 0.5/0.5 default.
_DEFAULT_RRF_WEIGHTS = [0.5, 0.5]


@contextmanager
def knowledge_permission_scope(access_scope: str):
    # An API caller's ambient actor must not replace the selected creator.
    token = set_current_permission_actor(None) if access_scope == "shared" else None
    try:
        yield
    finally:
        if token is not None:
            reset_current_permission_actor(token)


def has_narrowed_knowledge_actor() -> bool:
    actor = get_current_permission_actor()
    return actor is not None and actor.data_scope != DATA_SCOPE_ALL


async def abuild_scoped_login_user(user_id: int | None, tenant_id: int | None) -> UserPayload | None:
    """Build a ``UserPayload`` for ``user_id`` scoped to ``tenant_id`` WITHOUT
    switching the current tenant ContextVar.

    Unlike ``resolve_operator`` (F030), this NEVER calls ``set_current_tenant_id``:
    the workflow node / assistant is mid-execution in the flow's tenant, and
    switching to the author's active tenant would pollute subsequent
    tenant-scoped queries in the same node (design gotcha 5.10). The identity
    keeps its authoritative Home. ``tenant_id`` is the resource execution scope,
    never an assertion about the author's Home. Retrieval still checks the
    resource scope and the selected identity's current action permissions.

    Returns ``None`` when ``user_id`` is falsy or the user no longer exists — the
    caller treats a ``None`` identity as "no visible files" (empty retrieval).
    """
    if not user_id:
        return None
    user = await UserDao.aget_user(user_id)
    if not user or getattr(user, "delete", 0):
        return None
    return await UserPayload.init_login_user(
        user_id=user.user_id,
        user_name=user.user_name,
        require_current_super=True,
    )


def _and_milvus_expr(*exprs: str | None) -> str | None:
    """AND-combine Milvus boolean expressions, ignoring empties."""
    parts = [f"({e})" for e in exprs if e]
    return " and ".join(parts) if parts else None


def _merge_es_clauses(*clause_lists: list | None) -> list:
    """Concatenate ES filter-clause lists (ES ``filter`` is AND across clauses)."""
    merged: list = []
    for clauses in clause_lists:
        if clauses:
            merged.extend(clauses)
    return merged


async def _aretrieve_one_space(
    *,
    space,
    query: str,
    identity_user: UserPayload,
    invoke_user_id: int,
    access_scope: str,
    max_content: int | None,
    metadata_filter_fn: Any,
    rrf_weights: list | None,
    rerank: Any,
    sort_by_source_and_index: bool,
    version_repo: Any,
    request: Any,
    retrieval_multipliers: tuple[int, ...] | None = None,
) -> list[Document]:
    """Retrieve with current file permissions before and after vector search."""
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
    from bisheng.knowledge.domain.services.knowledge_file_visibility_service import (
        KnowledgeFileVisibilityService,
    )

    visibility = KnowledgeFileVisibilityService(request, identity_user)
    visibility.version_repo = version_repo
    with knowledge_permission_scope(access_scope):
        index_filter = await visibility.build_index_prefilter(space.id, None)
    identity_label = identity_user.user_id

    if index_filter.is_empty:
        logger.info(
            "space_flow_retrieval | space_id={} strategy=empty identity_user={} dropped=all",
            space.id,
            identity_label,
        )
        return []

    # Per-space metadata filter (AC-08) — conditions are keyed by knowledge_id, so
    # each space resolves its own expr/filter rather than one flat filter for all.
    extra_milvus_expr: str | None = None
    extra_es_filter: list | None = None
    if metadata_filter_fn is not None:
        extra_milvus_expr, extra_es_filter = metadata_filter_fn(space)

    base_milvus = _and_milvus_expr(index_filter.milvus_expr, extra_milvus_expr)
    base_es = _merge_es_clauses(index_filter.es_filter, extra_es_filter)

    conf = visibility._config()
    multipliers = retrieval_multipliers or (conf.retrieval_initial_multiplier, conf.retrieval_expansion_multiplier)

    survivors: list[Document] = []
    for attempt_idx, multiplier in enumerate(multipliers, start=1):
        base_k = 100
        milvus_kwargs: dict[str, Any] = {"k": base_k * multiplier, "param": {"ef": 110}}
        if base_milvus:
            milvus_kwargs["expr"] = base_milvus
        es_kwargs: dict[str, Any] = {"k": base_k * multiplier}
        if base_es:
            es_kwargs["filter"] = base_es

        milvus_vector = await KnowledgeRag.init_knowledge_milvus_vectorstore(invoke_user_id, knowledge=space)
        es_vector = await KnowledgeRag.init_knowledge_es_vectorstore(knowledge=space)
        retriever_tool = KnowledgeRetrieverTool(
            vector_retriever=milvus_vector.as_retriever(search_kwargs=milvus_kwargs),
            elastic_retriever=es_vector.as_retriever(search_kwargs=es_kwargs),
            max_content=max_content,
            rrf_weights=rrf_weights or _DEFAULT_RRF_WEIGHTS,
            rrf_remove_zero_score=True,
            rerank=rerank,
            sort_by_source_and_index=sort_by_source_and_index,
        )
        docs: list[Document] = await retriever_tool.ainvoke(query)

        unique_file_ids = {
            int(d.metadata.get("document_id")) for d in docs if d.metadata and d.metadata.get("document_id") is not None
        }
        with knowledge_permission_scope(access_scope):
            permitted = await visibility.post_filter_retrievable_files(space.id, unique_file_ids)
        if access_scope == "shared" and has_narrowed_knowledge_actor():
            permitted &= await visibility.post_filter_retrievable_files(space.id, unique_file_ids)
        survivors = [d for d in docs if int(d.metadata.get("document_id", -1)) in permitted]

        logger.info(
            "space_flow_retrieval | space_id={} strategy={} identity_user={} attempt={} hit={} kept={} dropped={}",
            space.id,
            index_filter.strategy,
            identity_label,
            attempt_idx,
            len(docs),
            len(survivors),
            len(docs) - len(survivors),
        )
        if survivors:
            break
    return survivors


async def aretrieve_space_documents(
    *,
    space_ids: list[int | str],
    query: str,
    identity_user: UserPayload | None,
    max_content: int | None,
    invoke_user_id: int | None = None,
    metadata_filter_fn: Any = None,
    rrf_weights: list | None = None,
    rerank: Any = None,
    sort_by_source_and_index: bool = True,
    version_repo: Any = None,
    request: Any = None,
    access_scope: str = "per_user",
    retrieval_multipliers: tuple[int, ...] | None = None,
) -> list[Document]:
    """Retrieve using the selected identity, billing model calls to the runner.

    access_scope is persisted for citation resolution; it never skips file checks.
    """
    if not space_ids:
        return []
    if identity_user is None:
        return []

    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    docs: list[Document] = []
    for raw_id in space_ids:
        try:
            space = await KnowledgeDao.aquery_by_id(int(raw_id))
        except (TypeError, ValueError):
            continue
        if not space:
            continue
        docs.extend(
            await _aretrieve_one_space(
                space=space,
                query=query,
                identity_user=identity_user,
                invoke_user_id=invoke_user_id if invoke_user_id is not None else identity_user.user_id,
                access_scope=access_scope,
                max_content=max_content,
                metadata_filter_fn=metadata_filter_fn,
                rrf_weights=rrf_weights,
                rerank=rerank,
                sort_by_source_and_index=sort_by_source_and_index,
                version_repo=version_repo,
                request=request,
                **({"retrieval_multipliers": retrieval_multipliers} if retrieval_multipliers is not None else {}),
            )
        )
    # Stamp the access gate so the citation registry (T008) persists it per source.
    for d in docs:
        if d.metadata is None:
            d.metadata = {}
        d.metadata["access_scope"] = access_scope
    return docs


async def _aretrieve_space_with_session(
    *,
    space_ids: list[int | str],
    query: str,
    identity_user_id: int | None,
    invoke_user_id: int,
    tenant_id: int | None,
    max_content: int | None,
    rrf_weights: list | None,
    rerank: Any,
    access_scope: str = "per_user",
) -> list[Document]:
    """Resolve identity + open a version-repo session, then retrieve. Shared by the
    tool-based entries (agent node / assistant)."""
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.domain.repositories.implementations.knowledge_document_version_repository_impl import (
        KnowledgeDocumentVersionRepositoryImpl,
    )

    identity_user = await abuild_scoped_login_user(identity_user_id, tenant_id)
    if identity_user is None:
        return []
    async with get_async_db_session() as session:
        version_repo = KnowledgeDocumentVersionRepositoryImpl(session)
        return await aretrieve_space_documents(
            space_ids=space_ids,
            query=query,
            identity_user=identity_user,
            invoke_user_id=invoke_user_id,
            max_content=max_content,
            rrf_weights=rrf_weights,
            rerank=rerank,
            version_repo=version_repo,
            access_scope=access_scope,
        )


class SpaceKnowledgeRetrieverTool(KnowledgeRetrieverTool):
    """F041 drop-in replacement for ``KnowledgeRetrieverTool`` that retrieves from
    knowledge spaces through the F029 view_file filter.

    Exposes the same ``_run(query)`` / ``_arun(query)`` contract so the agent node
    and assistant (which reach into ``tool.knowledge_retriever_tool``) work
    unchanged. Callers invoke it directly rather than through ``invoke``: as an
    internal retrieval step it must not open a tool run of its own, which would
    show up as a stray card in the chat. Sync ``_run`` hops onto the single persistent loop via
    ``run_async_safe`` (never ``asyncio.run`` — gotcha 5.2); ``_arun`` awaits directly.
    """

    space_ids: list = Field(default_factory=list)
    identity_user_id: int | None = None
    invoke_user_id: int
    space_tenant_id: int | None = None
    access_scope: str = "per_user"

    def _run(self, query: str, **kwargs: Any) -> list[Document]:
        from bisheng.utils.async_utils import run_async_safe

        return run_async_safe(self._aretrieve(query), timeout=120)

    async def _arun(self, query: str, **kwargs: Any) -> list[Document]:
        return await self._aretrieve(query)

    async def _aretrieve(self, query: str) -> list[Document]:
        return await _aretrieve_space_with_session(
            space_ids=self.space_ids,
            query=query,
            identity_user_id=self.identity_user_id,
            invoke_user_id=self.invoke_user_id,
            tenant_id=self.space_tenant_id,
            max_content=self.max_content,
            rrf_weights=self.rrf_weights,
            rerank=self.rerank,
            access_scope=self.access_scope,
        )


def build_space_knowledge_tool(
    *,
    name: str,
    description: str,
    llm: Any,
    space_ids: list[int | str],
    identity_user_id: int | None,
    invoke_user_id: int,
    tenant_id: int | None,
    max_content: int = 15000,
    rrf_weights: list | None = None,
    rerank: Any = None,
    access_scope: str = "per_user",
) -> KnowledgeRagTool:
    """Build an LLM-facing knowledge tool backed by knowledge-space retrieval.

    The toggle selects the runner or creator identity; both are checked on every
    retrieval. invoke_user_id remains the runner for model invocation and billing.
    """
    space_retriever = SpaceKnowledgeRetrieverTool(
        space_ids=list(space_ids),
        identity_user_id=identity_user_id,
        invoke_user_id=invoke_user_id,
        space_tenant_id=tenant_id,
        max_content=max_content,
        # KnowledgeRetrieverTool.rrf_weights is List[float]; pydantic v2 rejects an
        # explicit None, so normalize here (agent-node / assistant omit weights).
        rrf_weights=rrf_weights or _DEFAULT_RRF_WEIGHTS,
        rerank=rerank,
        access_scope=access_scope,
    )
    return KnowledgeRagTool(
        name=name,
        description=description,
        llm=llm,
        knowledge_retriever_tool=space_retriever,
    )
