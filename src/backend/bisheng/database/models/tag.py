from datetime import datetime
from enum import StrEnum

from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint
from sqlmodel import Field, and_, col, delete, func, select, text

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.database.models.group_resource import ResourceTypeEnum


class TagBusinessTypeEnum(StrEnum):
    KNOWLEDGE_SPACE = "knowledge_space"
    APPLICATION = "application"
    KNOWLEDGE = "knowledge"

    @property
    def storage_values(self) -> tuple[str, ...]:
        # Legacy application tags stored the enum name instead of its value.
        return (self.value, self.name) if self is TagBusinessTypeEnum.APPLICATION else (self.value,)


class TagBase(SQLModelSerializable):
    """
    Tag Form
    """

    name: str | None = Field(default=None, index=True, description="Label Name")
    business_type: str = Field(default=TagBusinessTypeEnum.APPLICATION, description="Business Type")
    business_id: str | None = Field(default=None, sa_column=Column(String(36)), description="Business ID")
    user_id: int = Field(default=0, description="Create UserID")
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )
    create_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, index=True, server_default=text("CURRENT_TIMESTAMP")),
        description="Creation Time",
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class Tag(TagBase, table=True):
    id: int | None = Field(default=None, index=True, primary_key=True, description="Tag UniqueID")


class TagLinkBase(SQLModelSerializable):
    """
    Label Association Table
    """

    tag_id: int = Field(index=True, description="labelID")
    resource_id: str = Field(description="Resource UniqueID")
    resource_type: int = Field(description="Resource Type")  # Usegroup_resource.ResourceTypeEnumEnumeration
    user_id: int = Field(default=0, description="Create UserID")
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )
    create_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, index=True, server_default=text("CURRENT_TIMESTAMP")),
        description="Creation Time",
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class TagLink(TagLinkBase, table=True):
    __table_args__ = (UniqueConstraint("resource_id", "resource_type", "tag_id", name="resource_tag_uniq"),)
    id: int | None = Field(default=None, index=True, primary_key=True, description="Tag Association UniqueID")


def _tenant_delete(model, *conditions):
    """Bulk DELETE bypasses ORM SELECT events; scope each affected table."""
    return apply_strict_tenant_filter(delete(model).where(*conditions), model.tenant_id)


class TagDao(Tag):
    @classmethod
    def search_tags(
        cls,
        keyword: str | None = None,
        page: int = 0,
        limit: int = 0,
        *,
        business_type: TagBusinessTypeEnum,
        business_id: str,
    ) -> list[Tag]:
        """Get all tags by default Paginable"""
        statement = select(Tag)
        if keyword:
            statement = statement.where(Tag.name.like(f"%{keyword}%"))
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        statement = statement.where(col(Tag.business_type).in_(business_type.storage_values), Tag.business_id == business_id)

        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    def count_tags(cls, keyword: str | None = None, *, business_type: TagBusinessTypeEnum, business_id: str) -> int:
        """Count the number of tags"""
        statement = select(func.count(Tag.id))
        if keyword:
            statement = statement.where(Tag.name.like(f"%{keyword}%"))
        statement = statement.where(col(Tag.business_type).in_(business_type.storage_values), Tag.business_id == business_id)
        with get_sync_db_session() as session:
            return session.scalar(statement)

    @classmethod
    def insert_tag(cls, data: Tag) -> Tag:
        """Insert a new label data"""
        with get_sync_db_session() as session:
            session.add(data)
            session.commit()
            session.refresh(data)
            return data

    @classmethod
    async def ainsert_tag(cls, data: Tag) -> Tag:
        """Insert a new label data"""
        async with get_async_db_session() as session:
            session.add(data)
            await session.commit()
            await session.refresh(data)
            return data

    @classmethod
    async def get_tag(cls, tag_id: int) -> Tag | None:
        """Find a tag by id asynchronously."""
        statement = select(Tag).where(Tag.id == tag_id)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.first()

    @classmethod
    def update_tag(cls, data: Tag) -> Tag:
        """Update a new label data"""
        if data.id is None:
            raise ValueError("Tag ID cannot be None for update operation")

        with get_sync_db_session() as session:
            session.add(data)
            session.commit()
            session.refresh(data)
            return data

    @classmethod
    async def aupdate_tag(cls, tag_id: int, **kwargs) -> Tag:
        """Update a tag asynchronously."""
        async with get_async_db_session() as session:
            statement = select(Tag).where(Tag.id == tag_id)
            result = await session.exec(statement)
            data = result.first()
            if data is None:
                raise ValueError("Tag does not exist")

            for key, value in kwargs.items():
                setattr(data, key, value)

            session.add(data)
            await session.commit()
            await session.refresh(data)
            return data

    @classmethod
    def delete_tag(cls, tag_id: int) -> bool:
        """Delete a label data"""
        with get_sync_db_session() as session:
            # Delete tag data
            session.exec(_tenant_delete(Tag, col(Tag.id) == tag_id))
            # Delete data associated with tags
            session.exec(_tenant_delete(TagLink, col(TagLink.tag_id) == tag_id))
            session.commit()
            return True

    @classmethod
    async def delete_business_tag(cls, tag_id: int, business_type: TagBusinessTypeEnum, business_id: str) -> bool:
        """Delete a label data"""
        statement = _tenant_delete(
            Tag, col(Tag.business_type) == business_type, col(Tag.business_id) == business_id, col(Tag.id) == tag_id
        )
        async with get_async_db_session() as session:
            await session.exec(statement)
            await session.commit()
            return True

    @classmethod
    def _get_application_tag(cls, condition) -> Tag | None:
        statement = select(Tag).where(
            col(Tag.business_type).in_(TagBusinessTypeEnum.APPLICATION.storage_values),
            Tag.business_id == TagBusinessTypeEnum.APPLICATION.value,
            condition,
        )
        with get_sync_db_session() as session:
            return session.exec(apply_strict_tenant_filter(statement, Tag.tenant_id)).first()

    @classmethod
    def get_tag_by_name(cls, name: str) -> Tag | None:
        return cls._get_application_tag(Tag.name == name)

    @classmethod
    def get_tag_by_id(cls, tag_id: int) -> Tag | None:
        return cls._get_application_tag(Tag.id == tag_id)

    @classmethod
    def get_tags_by_ids(cls, tag_ids: list[int]) -> list[Tag]:
        """by TagIDFind Tags"""
        with get_sync_db_session() as session:
            statement = select(Tag).where(Tag.id.in_(tag_ids))
            return session.exec(statement).all()

    @classmethod
    async def aget_tags_by_ids(cls, tag_ids: list[int]) -> list[Tag]:
        """Find tags by ids asynchronously."""
        if not tag_ids:
            return []
        statement = select(Tag).where(Tag.id.in_(tag_ids))
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def get_tags_by_business(
        cls, business_type: TagBusinessTypeEnum, business_id: str, name: str | None = None
    ) -> list[Tag]:
        statement = select(Tag).where(Tag.business_type == business_type, Tag.business_id == business_id)
        if name:
            statement = statement.where(Tag.name == name)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def asearch_tags(
        cls,
        keyword: str | None = None,
        page: int = 1,
        limit: int = 10,
        *,
        business_type: TagBusinessTypeEnum,
        business_id: str,
    ) -> list[Tag]:
        """Search tags by business scope asynchronously."""
        statement = select(Tag).where(
            Tag.business_type == business_type,
            Tag.business_id == business_id,
        )
        if keyword:
            statement = statement.where(Tag.name.like(f"%{keyword}%"))
        statement = statement.order_by(Tag.id.desc())
        if page > 0 and limit > 0:
            statement = statement.offset((page - 1) * limit).limit(limit)

        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def acount_tags(
        cls,
        keyword: str | None = None,
        *,
        business_type: TagBusinessTypeEnum,
        business_id: str,
    ) -> int:
        """Count tags by business scope asynchronously."""
        statement = select(func.count(Tag.id)).where(
            Tag.business_type == business_type,
            Tag.business_id == business_id,
        )
        if keyword:
            statement = statement.where(Tag.name.like(f"%{keyword}%"))

        async with get_async_db_session() as session:
            return await session.scalar(statement)

    @classmethod
    def get_tags_by_resource(
        cls, resource_type: ResourceTypeEnum | None, resource_ids: list[str]
    ) -> dict[str, list[Tag]]:
        """Query all tags under resources"""
        if resource_type is None:
            statement = select(Tag.id, Tag.name, TagLink.resource_id).join(
                TagLink, and_(Tag.id == TagLink.tag_id, TagLink.resource_id.in_(resource_ids))
            )
        else:
            statement = select(Tag.id, Tag.name, TagLink.resource_id).join(
                TagLink,
                and_(
                    Tag.id == TagLink.tag_id,
                    TagLink.resource_id.in_(resource_ids),
                    TagLink.resource_type == resource_type.value,
                ),
            )
        with get_sync_db_session() as session:
            result = session.exec(statement).all()
        ret = {}
        for one in result:
            if one[2] not in ret:
                ret[one[2]] = []
            ret[one[2]].append(Tag(id=one[0], name=one[1]))
        return ret

    @classmethod
    def get_tags_by_resource_batch(
        cls, resource_type: list[ResourceTypeEnum], resource_ids: list[str]
    ) -> dict[str, list[Tag]]:
        """Query all tags under resources"""
        with get_sync_db_session() as session:
            statement = select(Tag.id, Tag.name, TagLink.resource_id).join(
                TagLink,
                and_(
                    Tag.id == TagLink.tag_id,
                    TagLink.resource_id.in_(resource_ids),
                    TagLink.resource_type.in_([x.value for x in resource_type]),
                ),
            )
            result = session.exec(statement).all()
            ret = {}
            for one in result:
                if one[2] not in ret:
                    ret[one[2]] = []
                ret[one[2]].append(Tag(id=one[0], name=one[1]))
            return ret

    @classmethod
    def get_resources_by_tags(cls, tag_ids: list[int], resource_type: ResourceTypeEnum) -> list[TagLink]:
        """Query all resources under tags"""

        statement = select(TagLink).where(TagLink.tag_id.in_(tag_ids), TagLink.resource_type == resource_type.value)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def aget_resources_by_tags(cls, tag_ids: list[int], resource_type: ResourceTypeEnum) -> list[TagLink]:
        """Query all resources under tags"""
        statement = select(TagLink).where(TagLink.tag_id.in_(tag_ids), TagLink.resource_type == resource_type.value)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).all()

    @classmethod
    async def aget_tagged_app_ids(
        cls, resource_ids: list[str], resource_types: list[ResourceTypeEnum], tag_id: int | None = None
    ) -> set[str]:
        """Match recent candidates against one square tag, or any application tag."""
        if not resource_ids:
            return set()
        statement = (
            select(TagLink.resource_id)
            .join(Tag, Tag.id == TagLink.tag_id)
            .where(
                col(TagLink.resource_id).in_(resource_ids),
                col(TagLink.resource_type).in_([item.value for item in resource_types]),
                col(Tag.business_type).in_(TagBusinessTypeEnum.APPLICATION.storage_values),
                Tag.business_id == TagBusinessTypeEnum.APPLICATION.value,
            )
            .distinct()
        )
        if tag_id is not None:
            statement = statement.where(Tag.id == tag_id)
        async with get_async_db_session() as session:
            return set((await session.exec(statement)).all())

    @classmethod
    async def aget_resource_tag_ids_batch(
        cls, resource_ids: list[str], resource_type: ResourceTypeEnum
    ) -> dict[str, list[int]]:
        """Query tag ids grouped by resource id asynchronously."""
        if not resource_ids:
            return {}

        statement = select(TagLink.resource_id, TagLink.tag_id).where(
            TagLink.resource_id.in_(resource_ids),
            TagLink.resource_type == resource_type.value,
        )
        async with get_async_db_session() as session:
            rows = (await session.exec(statement)).all()

        result: dict[str, list[int]] = {}
        for resource_id, tag_id in rows:
            result.setdefault(resource_id, []).append(tag_id)
        return result

    @classmethod
    def get_resources_by_tags_batch(cls, tag_ids: list[int], resource_type: list[ResourceTypeEnum]) -> list[TagLink]:
        """Query all resources under tags"""

        statement = select(TagLink).where(
            TagLink.tag_id.in_(tag_ids), TagLink.resource_type.in_([x.value for x in resource_type])
        )
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    def insert_tag_link(cls, tag_link: TagLink) -> TagLink:
        """Insert Label Associated Data"""
        with get_sync_db_session() as session:
            session.add(tag_link)
            session.commit()
            session.refresh(tag_link)
            return tag_link

    @classmethod
    def get_tag_link(cls, tag_link_id: int) -> TagLink:
        """Associate via tagsIDFind Label Associated Data"""
        with get_sync_db_session() as session:
            statement = select(TagLink).where(TagLink.id == tag_link_id)
            return session.exec(statement).first()

    @classmethod
    def delete_tag_link(cls, tag_link_id: int) -> bool:
        """Delete tag association data"""
        with get_sync_db_session() as session:
            # Delete tag association data
            session.exec(_tenant_delete(TagLink, TagLink.id == tag_link_id))
            session.commit()
            return True

    @classmethod
    def delete_resource_tag(cls, tag_id: int, resource_id: str, resource_type: ResourceTypeEnum) -> bool:
        """Delete tag association data"""
        statement = _tenant_delete(
            TagLink,
            TagLink.tag_id == tag_id,
            TagLink.resource_id == resource_id,
            TagLink.resource_type == resource_type.value,
        )
        with get_sync_db_session() as session:
            # Delete tag association data
            session.exec(statement)
            session.commit()
            return True

    @classmethod
    async def aupdate_resource_tags(
        cls, tag_ids: list[int], resource_id: str, resource_type: ResourceTypeEnum, user_id: int
    ) -> bool:
        """Update tag association data"""
        async with get_async_db_session() as session:
            # Delete original tag association data
            statement = _tenant_delete(
                TagLink, col(TagLink.resource_id) == resource_id, col(TagLink.resource_type) == resource_type.value
            )
            await session.exec(statement)
            # Insert new tag association data
            for tag_id in tag_ids:
                tag_link = TagLink(
                    tag_id=tag_id, resource_id=resource_id, resource_type=resource_type.value, user_id=user_id
                )
                session.add(tag_link)
            await session.commit()
            return True

    @classmethod
    async def add_tags(
        cls, tag_ids: list[int], resource_id: str, resource_type: ResourceTypeEnum, user_id: int
    ) -> bool:
        """Add tag association data"""
        exists_statement = select(TagLink).where(
            TagLink.resource_id == resource_id,
            TagLink.resource_type == resource_type.value,
        )
        async with get_async_db_session() as session:
            exists_tags = (await session.exec(exists_statement)).all()
            need_add_tags = set(tag_ids) - {one.tag_id for one in exists_tags}
            for one in need_add_tags:
                session.add(
                    TagLink(tag_id=one, resource_id=resource_id, resource_type=resource_type.value, user_id=user_id)
                )
            await session.commit()
            return True
