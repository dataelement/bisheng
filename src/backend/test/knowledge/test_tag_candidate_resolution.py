"""F002 T004: tag names become the file scope of a knowledge search.

覆盖 AC: AC-12, AC-13, AC-15, AC-16, AC-17
"""

from bisheng.common.errcode.tag import TagNotExistError
from bisheng.knowledge.domain.services.knowledge_space_tag_filter_service import KnowledgeSpaceTagFilterService

# kb 7: 制度={1,2,5}, 财务={3,4,5}; tag 99 is the pinned 财务 tag of kb 7.
TAG_FILES = {(7, 10): [1, 2, 5], (7, 20): [3, 4, 5], (7, 99): [3, 4, 5], (8, 30): [9]}
TAG_NAMES = {7: {"制度": [10], "财务": [20]}, 8: {"制度": [30]}}


class FakeRepo:
    def __init__(self, counts=None):
        self.counts = counts or []

    async def tag_belongs_to_space(self, space_id, tag_id):
        return (space_id, tag_id) in TAG_FILES

    async def list_tagged_file_ids(self, space_id, tag_id):
        return TAG_FILES.get((space_id, tag_id), [])

    async def tag_ids_by_name(self, space_id, names):
        own = TAG_NAMES.get(space_id, {})
        return {name: own[name] for name in names if name in own}

    async def count_tag_links(self, space_id):
        return self.counts


def service(**kw):
    return KnowledgeSpaceTagFilterService(repository=FakeRepo(**kw))


async def test_no_tags_means_no_limit():
    assert await service().resolve_candidate_file_ids(7) is None


async def test_any_union():
    assert await service().resolve_candidate_file_ids(7, ["制度", "财务"], "ANY") == [1, 2, 3, 4, 5]


async def test_all_intersection():
    assert await service().resolve_candidate_file_ids(7, ["制度", "财务"], "all") == [5]


async def test_names_are_trimmed_and_deduplicated():
    assert await service().resolve_candidate_file_ids(7, [" 制度 ", "制度", ""], "ANY") == [1, 2, 5]


async def test_selected_tag_intersects_agent_tags():
    # Pinned 财务 narrows the agent's 制度 to the file carrying both.
    assert await service().resolve_candidate_file_ids(7, ["制度"], "ANY", selected_tag_id=99) == [5]
    assert await service().resolve_candidate_file_ids(7, None, selected_tag_id=99) == [3, 4, 5]


async def test_unknown_tag_empty():
    assert await service().resolve_candidate_file_ids(7, ["不存在"], "ANY") == []


async def test_deleted_pinned_tag_never_widens_scope():
    svc = service()

    async def gone(filters):
        raise TagNotExistError()

    svc.validate_selection = gone
    assert await svc.resolve_candidate_file_ids(7, None, selected_tag_id=99) == []


async def test_tags_scoped_by_business():
    # 制度 of kb 8 never leaks into kb 7 and vice versa.
    assert await service().resolve_candidate_file_ids(8, ["制度"]) == [9]
    assert await service().resolve_candidate_file_ids(8, ["财务"]) == []


async def test_tag_list_ordered_and_capped():
    svc = service(counts=[("制度", 9), ("财务", 4), ("合同", 1)])
    assert await svc.list_available_tags(7, limit=2) == (["制度", "财务"], 1)
    assert await svc.list_available_tags(7, limit=5) == (["制度", "财务", "合同"], 0)
