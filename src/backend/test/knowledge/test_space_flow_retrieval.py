"""F041 unit tests — space retrieval helpers (identity, no tenant switch).

Covers design decision 2/3 + gotcha 5.10: building the config-author identity for
knowledge-space retrieval must NOT switch the current tenant ContextVar.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.documents import Document

from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.knowledge.domain.services import space_flow_retrieval
from bisheng.knowledge.domain.services.knowledge_file_visibility_service import IndexFilter


async def test_scoped_login_user_no_tenant_switch():
    """abuild_scoped_login_user builds the author payload without touching the
    current tenant ContextVar (gotcha 5.10)."""
    with tenant_execution_scope(7):
        fake_user = SimpleNamespace(user_id=42, user_name="author")
        fake_payload = SimpleNamespace(user_id=42, user_name="author", tenant_id=7)

        with (
            patch.object(space_flow_retrieval.UserDao, "aget_user", AsyncMock(return_value=fake_user)),
            patch.object(
                space_flow_retrieval.UserPayload,
                "init_login_user",
                AsyncMock(return_value=fake_payload),
            ) as init_mock,
        ):
            result = await space_flow_retrieval.abuild_scoped_login_user(user_id=42, tenant_id=7)

        assert result is fake_payload
        # Resource scope must not be asserted as the author's expected Home.
        assert "tenant_id" not in init_mock.await_args.kwargs
        assert init_mock.await_args.kwargs["user_id"] == 42
        # The crucial invariant: current tenant is untouched.
        assert get_current_tenant_id() == 7


async def test_scoped_login_user_none_when_missing():
    """No user_id / unknown user → None (caller treats as 'no visible files')."""
    assert await space_flow_retrieval.abuild_scoped_login_user(user_id=None, tenant_id=1) is None

    with patch.object(space_flow_retrieval.UserDao, "aget_user", AsyncMock(return_value=None)):
        assert await space_flow_retrieval.abuild_scoped_login_user(user_id=999, tenant_id=1) is None


async def test_root_author_in_child_flow_uses_real_home_policy(monkeypatch):
    """AC-43: exercise the real payload initializer and Home consistency rule."""
    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.role.application import effective_roles
    from bisheng.utils import http_middleware

    async def current_policy(user_id, *, expected_home_tenant_id=None):
        # Run the actual policy consistency check; the old helper passes 60
        # here and raises 24006 before returning an identity.
        subject = SimpleNamespace(home_tenant_id=1, bindings=[])
        effective_roles._resolve(subject, [], [], expected_home_tenant_id)
        return effective_roles.EffectiveRoles(user_id, 1, (), (), frozenset(), False)

    monkeypatch.setattr(effective_roles, "load_effective_roles", current_policy)
    monkeypatch.setattr(
        space_flow_retrieval.UserDao,
        "aget_user",
        AsyncMock(return_value=SimpleNamespace(user_id=42, user_name="author")),
    )
    fresh = AsyncMock(return_value=True)
    monkeypatch.setattr(http_middleware, "_check_is_global_super", fresh)
    with tenant_execution_scope(60):
        identity = await space_flow_retrieval.abuild_scoped_login_user(42, 60)
        assert (identity.user_id, identity.tenant_id) == (42, 1)
        assert get_current_tenant_id() == 60
    assert fresh.await_args.kwargs["force_refresh"] is True


# --- filter-combination helpers (pure) ---


def test_and_milvus_expr_combines_and_skips_empty():
    assert space_flow_retrieval._and_milvus_expr(None, None) is None
    assert space_flow_retrieval._and_milvus_expr("document_id in [1]", None) == "(document_id in [1])"
    assert (
        space_flow_retrieval._and_milvus_expr("document_id in [1]", "meta == 'x'")
        == "(document_id in [1]) and (meta == 'x')"
    )


def test_merge_es_clauses_concats():
    assert space_flow_retrieval._merge_es_clauses(None, None) == []
    assert space_flow_retrieval._merge_es_clauses([{"a": 1}], None, [{"b": 2}]) == [{"a": 1}, {"b": 2}]


# --- aretrieve_space_documents guards + drop logic ---


async def test_aretrieve_returns_empty_when_no_identity_or_spaces():
    assert (
        await space_flow_retrieval.aretrieve_space_documents(
            space_ids=[5], query="q", identity_user=None, max_content=1000
        )
        == []
    )
    ident = SimpleNamespace(user_id=1, is_admin=lambda: False)
    assert (
        await space_flow_retrieval.aretrieve_space_documents(
            space_ids=[], query="q", identity_user=ident, max_content=1000
        )
        == []
    )


def _mock_retrieval(
    vis_instance,
    docs,
    retriever_cls_target="bisheng.knowledge.domain.services.space_flow_retrieval.KnowledgeRetrieverTool",
):
    """Patch the heavy retrieval deps of _aretrieve_one_space (Milvus/ES = 测试降级)."""
    vector = MagicMock()
    vector.as_retriever = MagicMock(return_value=MagicMock())
    rag = MagicMock()
    rag.init_knowledge_milvus_vectorstore = AsyncMock(return_value=vector)
    rag.init_knowledge_es_vectorstore = AsyncMock(return_value=vector)
    tool_instance = MagicMock()
    tool_instance.ainvoke = AsyncMock(return_value=docs)
    return (
        patch("bisheng.knowledge.domain.knowledge_rag.KnowledgeRag", rag),
        patch(retriever_cls_target, MagicMock(return_value=tool_instance)),
    )


async def test_space_filter_open_runtime_drops_unauthorized():
    """AC-12/AC-13: only files the (runtime) user has view_file on survive."""
    runtime = SimpleNamespace(user_id=7, is_admin=lambda: False)
    space = SimpleNamespace(id=5)

    doc_ok = Document(page_content="ok", metadata={"document_id": 1})
    doc_no = Document(page_content="nope", metadata={"document_id": 2})

    vis = MagicMock()
    vis.build_index_prefilter = AsyncMock(
        return_value=IndexFilter(strategy="in", milvus_expr="document_id in [1, 2]", es_filter=[], accessible_size=2)
    )
    vis.post_filter_retrievable_files = AsyncMock(return_value={1})  # only file 1 is retrievable
    vis._config = MagicMock(
        return_value=SimpleNamespace(retrieval_initial_multiplier=1, retrieval_expansion_multiplier=2)
    )
    vis_cls = MagicMock(return_value=vis)

    rag_patch, tool_patch = _mock_retrieval(vis, [doc_ok, doc_no])
    with (
        patch("bisheng.knowledge.domain.models.knowledge.KnowledgeDao.aquery_by_id", AsyncMock(return_value=space)),
        patch(
            "bisheng.knowledge.domain.services.knowledge_file_visibility_service.KnowledgeFileVisibilityService",
            vis_cls,
        ),
        rag_patch,
        tool_patch,
    ):
        result = await space_flow_retrieval.aretrieve_space_documents(
            space_ids=[5], query="q", identity_user=runtime, max_content=1000
        )

    assert [d.metadata["document_id"] for d in result] == [1]  # unauthorized doc 2 dropped
    # Visibility service built with the runtime identity (AC-12).
    assert vis_cls.call_args.args[1] is runtime


async def test_space_filter_close_author_identity():
    """AC-14: toggle OFF filters by the config-author identity (not the runtime user)."""
    author = SimpleNamespace(user_id=99, is_admin=lambda: False)
    space = SimpleNamespace(id=5)
    doc = Document(page_content="c", metadata={"document_id": 1})

    vis = MagicMock()
    vis.build_index_prefilter = AsyncMock(
        return_value=IndexFilter(strategy="in", milvus_expr="document_id in [1]", es_filter=[], accessible_size=1)
    )
    vis.post_filter_retrievable_files = AsyncMock(return_value={1})
    vis._config = MagicMock(
        return_value=SimpleNamespace(retrieval_initial_multiplier=1, retrieval_expansion_multiplier=2)
    )
    vis_cls = MagicMock(return_value=vis)

    rag_patch, tool_patch = _mock_retrieval(vis, [doc])
    with (
        patch("bisheng.knowledge.domain.models.knowledge.KnowledgeDao.aquery_by_id", AsyncMock(return_value=space)),
        patch(
            "bisheng.knowledge.domain.services.knowledge_file_visibility_service.KnowledgeFileVisibilityService",
            vis_cls,
        ),
        rag_patch,
        tool_patch,
    ):
        result = await space_flow_retrieval.aretrieve_space_documents(
            space_ids=[5], query="q", identity_user=author, max_content=1000
        )

    assert len(result) == 1
    assert vis_cls.call_args.args[1] is author  # author drives the filter


def test_build_space_knowledge_tool_defaults_rrf_weights_when_none():
    """Regression: agent-node / assistant callers omit rrf_weights, so
    build_space_knowledge_tool passes None. KnowledgeRetrieverTool.rrf_weights is
    typed List[float] and pydantic v2 rejects an explicit None — the inner
    SpaceKnowledgeRetrieverTool must be built with the default [0.5, 0.5] instead
    of raising ValidationError. (KnowledgeRagTool is patched out to isolate the
    fix from its unrelated real-llm requirement.)"""
    with patch.object(space_flow_retrieval, "KnowledgeRagTool", MagicMock()) as rag_tool_cls:
        space_flow_retrieval.build_space_knowledge_tool(
            name="knowledge_space_retriever",
            description="desc",
            llm=MagicMock(),
            space_ids=[5],
            identity_user_id=7,
            invoke_user_id=7,
            tenant_id=1,
            # rrf_weights intentionally omitted → defaults to None inside the builder
        )
    inner = rag_tool_cls.call_args.kwargs["knowledge_retriever_tool"]
    assert inner.rrf_weights == [0.5, 0.5]  # None was normalized, not rejected
    assert inner.space_ids == [5]
    assert inner.access_scope == "per_user"


@pytest.mark.parametrize("scope", ["per_user", "shared"])
async def test_missing_creator_never_opens_shared_space(scope):
    with patch.object(space_flow_retrieval, "abuild_scoped_login_user", AsyncMock(return_value=None)):
        assert (
            await space_flow_retrieval._aretrieve_space_with_session(
                space_ids=[5],
                query="q",
                identity_user_id=99,
                invoke_user_id=7,
                tenant_id=1,
                max_content=1000,
                rrf_weights=None,
                rerank=None,
                access_scope=scope,
            )
            == []
        )
    assert (
        await space_flow_retrieval.aretrieve_space_documents(
            space_ids=[5],
            query="q",
            identity_user=None,
            max_content=1000,
            access_scope=scope,
        )
        == []
    )


async def test_disabled_creator_is_not_an_authorization_identity():
    with patch.object(space_flow_retrieval.UserDao, "aget_user", AsyncMock(return_value=SimpleNamespace(delete=1))):
        assert await space_flow_retrieval.abuild_scoped_login_user(99, 1) is None


async def test_creator_postfilter_rechecks_revocation_and_bills_runner():
    creator = SimpleNamespace(user_id=99)
    visibility = MagicMock()
    visibility.build_index_prefilter = AsyncMock(return_value=IndexFilter(strategy="none"))
    visibility.post_filter_retrievable_files = AsyncMock(side_effect=[{1}, set(), set()])
    visibility._config.return_value = SimpleNamespace(retrieval_initial_multiplier=1, retrieval_expansion_multiplier=2)
    doc = Document(page_content="protected", metadata={"document_id": 1})
    rag_patch, tool_patch = _mock_retrieval(visibility, [doc])
    with (
        patch(
            "bisheng.knowledge.domain.models.knowledge.KnowledgeDao.aquery_by_id",
            AsyncMock(return_value=SimpleNamespace(id=5)),
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_file_visibility_service.KnowledgeFileVisibilityService",
            return_value=visibility,
        ),
        rag_patch as rag,
        tool_patch,
    ):
        args = {
            "space_ids": [5],
            "query": "q",
            "identity_user": creator,
            "invoke_user_id": 7,
            "max_content": 1000,
            "access_scope": "shared",
        }
        assert await space_flow_retrieval.aretrieve_space_documents(**args) == [doc]
        assert await space_flow_retrieval.aretrieve_space_documents(**args) == []
    assert all(call.args[0] == 7 for call in rag.init_knowledge_milvus_vectorstore.await_args_list)
    assert doc.metadata["access_scope"] == "shared"


async def test_creator_file_check_keeps_the_callers_data_scope():
    from bisheng.permission.application.data_scope import DATA_SCOPE_PERSONAL
    from bisheng.permission.application.identity import (
        PermissionActor,
        get_current_permission_actor,
        reset_current_permission_actor,
        set_current_permission_actor,
    )

    visibility = MagicMock()
    checked = []

    async def pre(*args):
        assert get_current_permission_actor() is None
        return IndexFilter(strategy="none")

    async def post(*args):
        actor = get_current_permission_actor()
        checked.append(actor)
        return {1, 2} if actor is None else {2}

    visibility.build_index_prefilter = pre
    visibility.post_filter_retrievable_files = post
    docs = [Document(page_content="protected", metadata={"document_id": ident}) for ident in (1, 2)]
    rag_patch, tool_patch = _mock_retrieval(visibility, docs)
    caller = PermissionActor(user_id=7, tenant_id=1, data_scope=DATA_SCOPE_PERSONAL)
    token = set_current_permission_actor(caller)
    try:
        with (
            patch(
                "bisheng.knowledge.domain.models.knowledge.KnowledgeDao.aquery_by_id",
                AsyncMock(return_value=SimpleNamespace(id=5)),
            ),
            patch(
                "bisheng.knowledge.domain.services.knowledge_file_visibility_service.KnowledgeFileVisibilityService",
                return_value=visibility,
            ),
            rag_patch,
            tool_patch,
        ):
            result = await space_flow_retrieval.aretrieve_space_documents(
                space_ids=[5],
                query="q",
                identity_user=SimpleNamespace(user_id=99),
                invoke_user_id=7,
                max_content=1000,
                access_scope="shared",
                retrieval_multipliers=(1,),
            )
        assert [doc.metadata["document_id"] for doc in result] == [2]
        assert checked == [None, caller]
        assert get_current_permission_actor() is caller
    finally:
        reset_current_permission_actor(token)
