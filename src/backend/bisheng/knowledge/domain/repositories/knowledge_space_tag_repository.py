"""Transactions for space-owned tags and per-file tag associations."""

from sqlalchemy import delete
from sqlmodel import col, select

from bisheng.common.errcode.knowledge_space import (
    SpaceFileChangeConflictError,
    SpaceFileNotFoundError,
    SpaceNotFoundError,
    SpaceTagExistsError,
)
from bisheng.common.errcode.tag import TagNotExistError
from bisheng.core.database import get_async_db_session
from bisheng.database.models.group_resource import ResourceTypeEnum
from bisheng.database.models.tag import Tag, TagBusinessTypeEnum, TagLink
from bisheng.knowledge.domain.models.knowledge import Knowledge
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile


class KnowledgeSpaceTagRepository:
    @staticmethod
    async def add(space_id: int, name: str, user_id: int) -> Tag:
        async with get_async_db_session() as session:
            async with session.begin():
                space = await session.exec(
                    select(Knowledge.id).where(Knowledge.id == space_id).with_for_update()
                )
                if space.first() is None:
                    raise SpaceNotFoundError()
                query = select(Tag.name).where(
                    Tag.business_type == TagBusinessTypeEnum.KNOWLEDGE_SPACE.value,
                    Tag.business_id == str(space_id),
                    Tag.name == name,
                )
                if name in (await session.exec(query)).all():
                    raise SpaceTagExistsError()
                tag = Tag(
                    business_type=TagBusinessTypeEnum.KNOWLEDGE_SPACE.value,
                    business_id=str(space_id),
                    name=name,
                    user_id=user_id,
                )
                session.add(tag)
                await session.flush()
                await session.refresh(tag)
                return tag

    @staticmethod
    async def update_file(
        space_id: int,
        file_id: int,
        tag_ids: list[int],
        user_id: int,
        *,
        expected_tag_ids: list[int] | None = None,
        validate_space: bool = False,
        append: bool = False,
    ) -> list[int]:
        requested = set(tag_ids)
        async with get_async_db_session() as session:
            async with session.begin():
                file = await session.exec(
                    select(KnowledgeFile.id).where(
                        KnowledgeFile.id == file_id,
                        KnowledgeFile.knowledge_id == space_id,
                    ).with_for_update()
                )
                if file.first() is None:
                    raise SpaceFileNotFoundError()
                if validate_space and requested:
                    found = await session.exec(
                        select(Tag.id).where(
                            Tag.business_type == TagBusinessTypeEnum.KNOWLEDGE_SPACE.value,
                            Tag.business_id == str(space_id),
                            col(Tag.id).in_(requested),
                        ).order_by(col(Tag.id)).with_for_update()
                    )
                    if set(found.all()) != requested:
                        raise TagNotExistError()
                link_filter = (
                    TagLink.resource_id == str(file_id),
                    TagLink.resource_type == ResourceTypeEnum.SPACE_FILE.value,
                )
                current = set((await session.exec(select(TagLink.tag_id).where(*link_filter))).all())
                if expected_tag_ids is not None:
                    current_tags = set()
                    if current:
                        current_tags = set((await session.exec(select(Tag.id).where(col(Tag.id).in_(current)))).all())
                    if current_tags != set(expected_tag_ids):
                        raise SpaceFileChangeConflictError(msg="File tags changed. Read the current tags and confirm again.")
                desired = current | requested if append else requested
                if removed := current - desired:
                    await session.exec(delete(TagLink).where(*link_filter, col(TagLink.tag_id).in_(removed)))
                session.add_all([
                    TagLink(
                        resource_id=str(file_id),
                        resource_type=ResourceTypeEnum.SPACE_FILE.value,
                        tag_id=tag_id,
                        user_id=user_id,
                    )
                    for tag_id in desired - current
                ])
                return sorted(desired)
