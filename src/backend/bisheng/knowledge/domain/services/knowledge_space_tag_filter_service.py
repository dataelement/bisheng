"""Resolve immutable user tag selections into index-level retrieval scope."""

from bisheng.common.errcode.tag import TagNotExistError
from bisheng.knowledge.domain.repositories.knowledge_space_tag_repository import KnowledgeSpaceTagRepository


class KnowledgeSpaceTagFilterService:
    def __init__(self, repository: KnowledgeSpaceTagRepository | None = None):
        self.repository = repository or KnowledgeSpaceTagRepository()

    async def validate_selection(self, filters: dict[int, int]) -> None:
        for space_id, tag_id in filters.items():
            if not await self.repository.tag_belongs_to_space(space_id, tag_id):
                raise TagNotExistError()

    async def resolve_candidate_file_ids(
        self,
        kb_id: int,
        tag_names: list[str] | None = None,
        mode: str = "ANY",
        selected_tag_id: int | None = None,
    ) -> list[int] | None:
        """Files of one knowledge base a search may cover, or None for no tag limit.

        The pinned tag always applies; the agent's tags can only narrow it (AC-15).
        An empty list means the tags match no file (AC-16).
        """
        scopes: list[set[int]] = []
        if selected_tag_id is not None:
            try:
                await self.validate_selection({kb_id: selected_tag_id})
                scopes.append(set(await self.repository.list_tagged_file_ids(kb_id, selected_tag_id)))
            except TagNotExistError:
                # Deleted mid-task: never widen to the whole space.
                scopes.append(set())
        names = list(dict.fromkeys(name.strip() for name in tag_names or [] if name and name.strip()))
        if names:
            ids_by_name = await self.repository.tag_ids_by_name(kb_id, names)
            per_name: list[set[int]] = []
            for name in names:
                files: set[int] = set()
                for tag_id in ids_by_name.get(name, []):
                    files.update(await self.repository.list_tagged_file_ids(kb_id, tag_id))
                per_name.append(files)
            scopes.append(set.intersection(*per_name) if mode.upper() == "ALL" else set.union(*per_name))
        if not scopes:
            return None
        return sorted(set.intersection(*scopes))

    async def list_available_tags(self, kb_id: int, limit: int) -> tuple[list[str], int]:
        """Tag names to advertise for one knowledge base, and how many were left out."""
        names = [name for name, _ in await self.repository.count_tag_links(kb_id)]
        return names[:limit], max(len(names) - limit, 0)
