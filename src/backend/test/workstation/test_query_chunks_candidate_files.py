"""F002 T005: a tag scope reaches the index even when it is large.

The scope-routing cases (pushdown, empty scope reported, resolver error) live in
test_knowledge_space_tag_selection.py::test_both_indexes_receive_scope_before_retrieval.

覆盖 AC: AC-14, AC-16, AC-23
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from bisheng.knowledge.domain.services.knowledge_file_visibility_service import KnowledgeFileVisibilityService
from bisheng.workstation.domain.services.workstation_service import WorkStationService


def _visibility(monkeypatch, *, primary, visible, non_primary=frozenset(), threshold=5):
    svc = KnowledgeFileVisibilityService(request=None, login_user=MagicMock())
    monkeypatch.setattr(svc, "_non_primary_ids", AsyncMock(return_value=set(non_primary)))
    monkeypatch.setattr(svc, "_list_primary_file_ids_in_space", AsyncMock(return_value=set(primary)))
    monkeypatch.setattr(svc, "_batch_visible_file_ids", AsyncMock(side_effect=lambda _s, ids: set(ids) & set(visible)))
    monkeypatch.setattr(svc, "_require_retrieval_processing_idle", AsyncMock())
    monkeypatch.setattr(svc, "_config", lambda: SimpleNamespace(index_filter_threshold=threshold))
    return svc


async def test_large_candidate_set_still_pushed(monkeypatch):
    # 20 tagged files, threshold 5, complement of 30 > scope: a permission-only
    # filter would give up ("none"); a tag scope must still be an IN list.
    primary = range(1, 51)
    tagged = list(range(1, 21))
    svc = _visibility(monkeypatch, primary=primary, visible=primary)
    scope = await svc.build_index_prefilter(7, candidate_file_ids=tagged)
    assert scope.strategy == "in"
    assert scope.milvus_expr == f"document_id in {tagged}"


async def test_invisible_tagged_files_never_enter_scope(monkeypatch):
    svc = _visibility(monkeypatch, primary=range(1, 11), visible={1, 2})
    scope = await svc.build_index_prefilter(7, candidate_file_ids=[1, 2, 3])
    assert scope.milvus_expr == "document_id in [1, 2]"


async def test_scope_helper(monkeypatch):
    build = AsyncMock(return_value="filter")
    monkeypatch.setattr(KnowledgeFileVisibilityService, "build_index_prefilter", build)
    user = MagicMock()
    assert await WorkStationService._candidate_scope(7, None, user) is None
    assert await WorkStationService._candidate_scope(7, {8: [1]}, user) is None
    assert (await WorkStationService._candidate_scope(7, {7: []}, user)).is_empty
    build.assert_not_awaited()
    assert await WorkStationService._candidate_scope(7, {7: [3, 4]}, user) == "filter"
    build.assert_awaited_once_with(7, candidate_file_ids=[3, 4])
