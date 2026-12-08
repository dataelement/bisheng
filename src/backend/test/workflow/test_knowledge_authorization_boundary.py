"""Client auth toggles cannot turn ordinary KB retrieval into an unchecked collection read."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.mark.parametrize(
    "toggle,expected_user",
    [(True, 7), (False, 22)],
)
def test_rag_filters_references_before_constructing_vector_clients(monkeypatch, toggle, expected_user):
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth
    from bisheng.workflow.common.knowledge import RagUtils

    node = object.__new__(RagUtils)
    node.user_id = 7
    node.flow_user_id = 22
    node.tenant_id = 1
    node._knowledge_auth = toggle
    node._knowledge_value = [11, 99]
    node._knowledge_vector_list = {}
    node._keyword_weight = 0.5
    node._vector_weight = 0.5
    node._retriever_kwargs = {"k": 100}
    node.user_info = SimpleNamespace(user_name="runtime")
    node._fetch_non_primary_file_ids = Mock(return_value=[])
    allowed = Mock(return_value=[11])
    monkeypatch.setattr(auth, "authorized_knowledge_ids", allowed)
    vector = Mock(return_value={})
    monkeypatch.setattr("bisheng.workflow.common.knowledge.KnowledgeRag.get_multi_knowledge_vectorstore_sync", vector)
    node.init_knowledge_retriever()
    allowed.assert_called_once_with(
        identity_user_id=expected_user,
        tenant_id=1,
        knowledge_ids=[11, 99],
        access_scope="per_user" if toggle else "shared",
    )
    assert vector.call_args.kwargs["knowledge_ids"] == [11]
    node._knowledge_vector_list = {99: {"knowledge": object()}}
    allowed.return_value = []
    vector.reset_mock()
    node.init_knowledge_retriever()
    assert node._knowledge_vector_list == {}
    assert node._multi_milvus_retriever is None and node._multi_es_retriever is None
    vector.assert_not_called()


def test_qa_does_not_use_hardcoded_auth_bypass_without_checked_ids(monkeypatch):
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth
    from bisheng.workflow.nodes.qa_retriever.qa_retriever import QARetrieverNode

    node = object.__new__(QARetrieverNode)
    node.user_id = 7
    node.tenant_id = 1
    node._qa_knowledge_id = [99]
    node._retriever = None
    node._score = 0.6
    node.user_info = SimpleNamespace(user_name="runtime")
    allowed = Mock(return_value=[])
    monkeypatch.setattr(auth, "authorized_knowledge_ids", allowed)
    vectors = Mock(return_value={})
    monkeypatch.setattr(
        "bisheng.workflow.nodes.qa_retriever.qa_retriever.KnowledgeRag.get_multi_knowledge_vectorstore_sync", vectors
    )
    node._init_retriever()
    allowed.assert_called_once_with(identity_user_id=7, tenant_id=1, knowledge_ids=[99])
    assert not vectors.called or vectors.call_args.kwargs["knowledge_ids"] == []


@pytest.mark.parametrize("identity", [None, SimpleNamespace(user_id=7)])
async def test_authority_helper_never_returns_unpermitted_ids(monkeypatch, identity):
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth

    monkeypatch.setattr(auth, "abuild_scoped_login_user", AsyncMock(return_value=identity))
    monkeypatch.setattr(auth.KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(return_value={11}))
    monkeypatch.setattr(
        auth.KnowledgeDao,
        "aget_list_by_ids",
        AsyncMock(return_value=[SimpleNamespace(id=11, tenant_id=1), SimpleNamespace(id=99, tenant_id=1)]),
    )
    from bisheng.core.context.tenant import current_tenant_id

    token = current_tenant_id.set(1)
    try:
        result = await auth.aauthorized_knowledge_ids(identity_user_id=7, tenant_id=1, knowledge_ids=[11, 99])
        assert result == ([] if identity is None else [11])
    finally:
        current_tenant_id.reset(token)


@pytest.mark.parametrize("scope,expected_actor,expected", [("shared", 22, []), ("per_user", 7, [11])])
async def test_creator_check_cannot_be_replaced_by_the_ambient_api_actor(monkeypatch, scope, expected_actor, expected):
    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth
    from bisheng.permission.application.identity import (
        PermissionActor,
        get_current_permission_actor,
        reset_current_permission_actor,
        resolve_permission_actor,
        set_current_permission_actor,
    )

    identity = SimpleNamespace(user_id=22, tenant_id=1, is_global_super=False)
    monkeypatch.setattr(auth, "abuild_scoped_login_user", AsyncMock(return_value=identity))
    monkeypatch.setattr(
        auth.KnowledgeDao, "aget_list_by_ids", AsyncMock(return_value=[SimpleNamespace(id=11, tenant_id=1)])
    )
    checked = []

    async def current_rights(user, ids):
        actor = await resolve_permission_actor(user)
        checked.append(actor.subject_id)
        return set(ids) if actor.super_admin else set()

    monkeypatch.setattr(auth.KnowledgeRag, "afilter_usable_knowledge_ids", current_rights)
    caller = PermissionActor(user_id=7, tenant_id=1, super_admin=True)
    token = set_current_permission_actor(caller)
    try:
        with tenant_execution_scope(1):
            result = await auth.aauthorized_knowledge_ids(
                identity_user_id=22, tenant_id=1, knowledge_ids=[11], access_scope=scope
            )
        assert result == expected and checked == [expected_actor]
        assert get_current_permission_actor() is caller
        monkeypatch.setattr(
            auth.KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(side_effect=RuntimeError("unavailable"))
        )
        with tenant_execution_scope(1), pytest.raises(RuntimeError, match="unavailable"):
            await auth.aauthorized_knowledge_ids(
                identity_user_id=22, tenant_id=1, knowledge_ids=[11], access_scope=scope
            )
        assert get_current_permission_actor() is caller
    finally:
        reset_current_permission_actor(token)


async def test_creator_sharing_preserves_the_callers_personal_data_scope(monkeypatch):
    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth
    from bisheng.permission.application.data_scope import DATA_SCOPE_PERSONAL
    from bisheng.permission.application.identity import (
        PermissionActor,
        get_current_permission_actor,
        reset_current_permission_actor,
        resolve_permission_actor,
        set_current_permission_actor,
    )

    identity = SimpleNamespace(user_id=22, tenant_id=1, is_global_super=False)
    monkeypatch.setattr(auth, "abuild_scoped_login_user", AsyncMock(return_value=identity))
    monkeypatch.setattr(
        auth.KnowledgeDao,
        "aget_list_by_ids",
        AsyncMock(return_value=[SimpleNamespace(id=ident, tenant_id=1) for ident in (11, 99)]),
    )
    checked = []

    async def current_rights(user, ids):
        actor = await resolve_permission_actor(user)
        checked.append((actor.subject_id, actor.data_scope))
        return {11} if actor.data_scope == DATA_SCOPE_PERSONAL else set(ids)

    monkeypatch.setattr(auth.KnowledgeRag, "afilter_usable_knowledge_ids", current_rights)
    caller = PermissionActor(user_id=7, tenant_id=1, data_scope=DATA_SCOPE_PERSONAL)
    token = set_current_permission_actor(caller)
    try:
        with tenant_execution_scope(1):
            assert await auth.aauthorized_knowledge_ids(
                identity_user_id=22, tenant_id=1, knowledge_ids=[11, 99], access_scope="shared"
            ) == [11]
        assert [actor for actor, _ in checked] == [7, 22]
        assert get_current_permission_actor() is caller
    finally:
        reset_current_permission_actor(token)


async def test_foreign_rows_cannot_pass_even_when_policy_stub_allows(monkeypatch):
    from bisheng.core.context.tenant import current_tenant_id
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth

    monkeypatch.setattr(auth, "abuild_scoped_login_user", AsyncMock(return_value=SimpleNamespace(user_id=7)))
    monkeypatch.setattr(auth.KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(return_value={99}))
    monkeypatch.setattr(
        auth.KnowledgeDao, "aget_list_by_ids", AsyncMock(return_value=[SimpleNamespace(id=99, tenant_id=8)])
    )
    token = current_tenant_id.set(1)
    try:
        assert await auth.aauthorized_knowledge_ids(identity_user_id=7, tenant_id=1, knowledge_ids=[99]) == []
    finally:
        current_tenant_id.reset(token)
