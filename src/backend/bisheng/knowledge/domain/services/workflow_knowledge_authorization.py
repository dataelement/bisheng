"""Resolve workflow KB authority before any vector clients are constructed."""

from bisheng.core.context.tenant import get_current_tenant_id, get_visible_tenant_ids
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.services.space_flow_retrieval import (
    abuild_scoped_login_user,
    has_narrowed_knowledge_actor,
    knowledge_permission_scope,
)
from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool
from bisheng.utils.async_utils import run_async_safe


async def _acandidate_knowledge_ids(*, tenant_id, knowledge_ids):
    current_tenant = get_current_tenant_id()
    tenant_id = tenant_id if tenant_id is not None else current_tenant
    if tenant_id is None or (current_tenant is not None and tenant_id != current_tenant):
        return [], tenant_id
    ids = list(dict.fromkeys(int(item) for item in knowledge_ids))
    if not ids:
        return [], tenant_id
    visible = get_visible_tenant_ids() or frozenset({tenant_id})
    rows = await KnowledgeDao.aget_list_by_ids(ids)
    candidates = {
        row.id
        for row in rows
        if row.tenant_id == tenant_id
        or (row.tenant_id == 1 and row.tenant_id in visible and bool(getattr(row, "is_shared", False)))
    }
    return [item for item in ids if item in candidates], tenant_id


async def aauthorized_knowledge_ids(*, identity_user_id, tenant_id, knowledge_ids, access_scope="per_user"):
    """Check the selected runner/creator's current rights within the resource scope."""
    candidates, tenant_id = await _acandidate_knowledge_ids(tenant_id=tenant_id, knowledge_ids=knowledge_ids)
    if not candidates:
        return candidates
    identity = await abuild_scoped_login_user(identity_user_id, tenant_id)
    if identity is None:
        return []
    if access_scope == "shared" and has_narrowed_knowledge_actor():
        caller_permitted = await KnowledgeRag.afilter_usable_knowledge_ids(identity, candidates)
        candidates = [item for item in candidates if item in caller_permitted]
    with knowledge_permission_scope(access_scope):
        permitted = await KnowledgeRag.afilter_usable_knowledge_ids(identity, candidates)
    return [item for item in candidates if item in permitted]


def authorized_knowledge_ids(*, identity_user_id, tenant_id, knowledge_ids, access_scope="per_user"):
    if not knowledge_ids:
        return []
    return run_async_safe(
        aauthorized_knowledge_ids(
            identity_user_id=identity_user_id,
            tenant_id=tenant_id,
            knowledge_ids=knowledge_ids,
            access_scope=access_scope,
        ),
        timeout=60,
    )


class AuthorizedKnowledgeRetrieverTool(KnowledgeRetrieverTool):
    """Cached agent tools must recheck authority on each invocation."""

    retriever: KnowledgeRetrieverTool
    knowledge_id: int
    identity_user_id: int | None
    tenant_id: int
    invoke_user_id: int
    access_scope: str

    def _run(self, query: str, **kwargs):
        return run_async_safe(self._arun(query, **kwargs), timeout=120)

    async def _arun(self, query: str, **kwargs):
        allowed = await aauthorized_knowledge_ids(
            identity_user_id=self.identity_user_id,
            tenant_id=self.tenant_id,
            knowledge_ids=[self.knowledge_id],
            access_scope=self.access_scope,
        )
        if not allowed:
            return []
        knowledge = await KnowledgeDao.aquery_by_id(self.knowledge_id)
        if knowledge is None or knowledge.type not in {0, 1, 3}:
            return []
        if knowledge.type == 3:
            from bisheng.knowledge.domain.services.space_flow_retrieval import _aretrieve_space_with_session

            return await _aretrieve_space_with_session(
                space_ids=allowed,
                query=query,
                identity_user_id=self.identity_user_id,
                invoke_user_id=self.invoke_user_id,
                tenant_id=self.tenant_id,
                max_content=self.retriever.max_content,
                rrf_weights=self.retriever.rrf_weights,
                rerank=self.retriever.rerank,
                access_scope=self.access_scope,
            )
        return await self.retriever._arun(query, **kwargs)


def guard_knowledge_tool(tool, *, knowledge_id, identity_user_id, tenant_id, invoke_user_id, access_scope):
    tool.knowledge_retriever_tool = AuthorizedKnowledgeRetrieverTool(
        retriever=tool.knowledge_retriever_tool,
        knowledge_id=knowledge_id,
        identity_user_id=identity_user_id,
        tenant_id=tenant_id,
        invoke_user_id=invoke_user_id,
        access_scope=access_scope,
    )
    return tool
