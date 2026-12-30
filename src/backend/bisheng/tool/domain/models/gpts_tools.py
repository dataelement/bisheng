import json
from datetime import datetime
from urllib.parse import urlsplit

from pydantic import model_validator
from sqlalchemy import Boolean, Column, DateTime, Integer, String, UniqueConstraint, case, false, func, text
from sqlmodel import Field, Text, col, or_, select, update

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.context.tenant import get_current_tenant_id, strict_tenant_filter, tenant_execution_scope
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType, LargeText
from bisheng.utils import generate_uuid, md5_hash
from bisheng.utils.mask_data import JsonFieldMasker

from ..const import AuthType, ToolPresetType


def _search_list_extra(value):
    """Return only known search configuration fields in generic responses."""
    try:
        data = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return "{}"
    if not isinstance(data, dict):
        return "{}"
    result = {
        key: data[key]
        for key, kind in (("enabled", bool), ("type", str), ("prompt", str))
        if type(data.get(key)) is kind
    }
    if isinstance(data.get("config"), dict):
        providers = {}
        for name in ("bing", "bocha", "jina", "serp", "tavily", "cloudsway", "searXNG", "deepseek"):
            provider = data["config"].get(name)
            if not isinstance(provider, dict):
                continue
            safe = {}
            for key in ("base_url", "server_url"):
                value = provider.get(key)
                if not isinstance(value, str):
                    continue
                if key in ("base_url", "server_url") and value:
                    try:
                        url = urlsplit(value)
                        if (
                            url.scheme not in ("http", "https")
                            or not url.hostname
                            or url.username
                            or url.password
                            or url.query
                            or url.fragment
                        ):
                            continue
                    except ValueError:
                        continue
                safe[key] = value
            if isinstance(provider.get("api_key"), str):
                safe["api_key"] = JsonFieldMasker().mask_api_key(provider["api_key"])
            providers[name] = safe
        result["config"] = providers
    return json.dumps(result, ensure_ascii=False)


class GptsToolsBase(SQLModelSerializable):
    name: str = Field(sa_column=Column(String(length=125), index=True))
    logo: str | None = Field(default=None, sa_column=Column(String(length=512), index=False))
    desc: str | None = Field(default=None, sa_column=Column(LargeText, index=False))
    tool_key: str = Field(sa_column=Column(String(length=125), index=False))
    type: int = Field(default=0, description="of the category to which they belongID")
    is_preset: int = Field(
        default=ToolPresetType.API.value,
        description="The category of the tool, the historical reason field is not renamed",
    )
    is_delete: int = Field(default=0, description="1 Indicates logical deletion")
    api_params: list[dict] | None = Field(
        default=None, sa_column=Column(JsonType), description="Used to storeapiParameter and other information"
    )
    user_id: int | None = Field(default=None, index=True, description="Create UserID, nullIndicates system creation")
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class GptsToolsTypeBase(SQLModelSerializable):
    id: int | None = Field(default=None, index=True, primary_key=True)
    name: str = Field(default="", sa_column=Column(String(length=1024)), description="Tool Category Name")
    logo: str | None = Field(default="", description="of the tool categorylogoFile URL")
    extra: str | None = Field(
        default="{}",
        sa_column=Column(Text),
        description="Configuration information for the tool category to store the configuration information required for the tool category",
    )
    description: str = Field(default="", description="Description of the tool category")
    server_host: str | None = Field(
        default="",
        description="The access root address of the custom tool, which must behttporhttpsWhat/the beginning?",
    )
    auth_method: int | None = Field(default=0, description="Authentication method of tool category")
    api_key: str | None = Field(
        default="", description="Tool Authenticationapi_key", sa_column=Column(String(length=2048)), max_length=1000
    )
    auth_type: str | None = Field(
        default=AuthType.BASIC.value, description="Authentication method of tool authentication"
    )
    is_preset: int | None = Field(
        default=ToolPresetType.API.value,
        description="The category of the tool, the historical reason field is not renamed",
    )
    user_id: int | None = Field(default=None, index=True, description="Create UserID, nullIndicates system creation")
    is_delete: int = Field(default=0, description="1 Indicates logical deletion")
    is_shared: bool = Field(
        default=False,
        sa_column=Column(
            Boolean,
            nullable=False,
            server_default=text("0"),
            comment="F017: Root tool type shared to all children (mirrors FGA shared_with tuples)",
        ),
    )
    # F006: usage mode of the tool group. Both 1 reads as auto-enabled; writers keep them exclusive.
    default_checked: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default=text("0"), comment="Usage mode: on by default"),
    )
    auto_enabled: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default=text("0"), comment="Usage mode: always on"),
    )
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class GptsTools(GptsToolsBase, table=True):
    __tablename__ = "t_gpts_tools"
    __table_args__ = (UniqueConstraint("tool_key", "tenant_id", name="uk_gpts_tools_key_tenant"),)
    extra: str | dict | None = Field(
        default=None,
        sa_column=Column(Text, index=False),
        description="Used to store additional information, such as parameter requirements, including &initdb_conf_key Data field"
        "Indicates that the configuration information is obtained from the system configuration,For multi-level use.with ",
    )
    id: int | None = Field(default=None, primary_key=True)


class GptsToolsType(GptsToolsTypeBase, table=True):
    creation_state: str = Field(
        default="READY", sa_column=Column(String(16), nullable=False, server_default=text("'READY'"))
    )
    __tablename__ = "t_gpts_tools_type"
    openapi_schema: str = Field(
        default="",
        sa_column=Column(Text),
        description="of the tool categoryschemaContent, complies withopenapiSpecified Data",
    )


class WebSearchSecret(SQLModelSerializable, table=True):
    __tablename__ = "t_web_search_secret"
    __table_args__ = (UniqueConstraint("tenant_id", "category_id", "provider", name="uk_web_search_secret_owner"),)

    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(sa_column=Column(Integer, nullable=False, index=True))
    category_id: int = Field(sa_column=Column(Integer, nullable=False, index=True))
    provider: str = Field(default="custom", sa_column=Column(String(32), nullable=False))
    key_id: str = Field(sa_column=Column(String(128), nullable=False))
    ciphertext: str = Field(sa_column=Column(Text, nullable=False))
    version: int = Field(default=1, sa_column=Column(Integer, nullable=False))
    updated_by: int = Field(sa_column=Column(Integer, nullable=False))
    updated_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )


class GptsToolsTypeRead(GptsToolsTypeBase):
    openapi_schema: str | None = Field(
        default="", description="of the tool categoryschemaContent, complies withopenapiSpecified Data"
    )
    children: list[GptsTools] | None = Field(default_factory=list, description="List of tools under the Tools category")
    parameter_name: str | None = Field(default="", description="Custom request header parameter name")
    api_location: str | None = Field(default="", description="Custom Request Header Parameter Position header or query")
    write: bool | None = Field(default=False, description="Do you have write access")
    delete: bool | None = Field(default=False, description="Do you have delete access")
    actions: list[str] | None = Field(default=None, description="Effective tool actions for current user")

    @model_validator(mode="after")
    def validate(self):
        # Needs to be populated when echoingapi_locationAndparameter_nameData field
        if self.extra and not self.api_location:
            try:
                result = json.loads(self.extra)
            except (ValueError, TypeError):
                if self.is_preset != ToolPresetType.PRESET.value:
                    raise
                result = {}
            if isinstance(result, dict):
                self.api_location = result.get("api_location")
                self.parameter_name = result.get("parameter_name")

    def mask_sensitive_data(self, *, search_category=False, ambiguous=False):
        # Build fresh rows for the response. Deep-copying a loaded SQLModel
        # also copies SQLAlchemy state which cannot track changes on the copy.
        self.children = [GptsTools.model_validate(child) for child in self.children or []]
        if search_category or ambiguous:
            self.extra = _search_list_extra(self.extra) if search_category else "{}"
            self.api_location = None
            self.parameter_name = None
            for child in self.children:
                if child.tool_key == "web_search" and child.extra:
                    child.extra = _search_list_extra(child.extra)
            return self
        json_masker = JsonFieldMasker()
        # The provisioning tool needs to be desensitizedextraData field
        if self.extra and self.is_preset == ToolPresetType.PRESET.value:
            extra_json = json.loads(self.extra)
            extra_json = json_masker.mask_json(extra_json)
            self.extra = json.dumps(extra_json, ensure_ascii=False)
        # Historical child overrides can also contain the same configuration.
        for child in self.children:
            if child.tool_key in ("image_generation", "dalle_image_generator") and child.extra:
                try:
                    child.extra = json.dumps(json_masker.mask_json(json.loads(child.extra)), ensure_ascii=False)
                except (ValueError, TypeError):
                    child.extra = None
            if child.tool_key == "web_search" and child.extra:
                try:
                    child_extra = json.loads(child.extra)
                    if not isinstance(child_extra, dict):
                        child.extra = None
                        continue
                    child_extra.pop("custom", None)
                    if isinstance(child_extra.get("config"), dict):
                        child_extra["config"].pop("custom", None)
                    child.extra = json.dumps(json_masker.mask_json(child_extra), ensure_ascii=False)
                except (ValueError, TypeError):
                    child.extra = None
        return self


class GptsToolsRead(GptsToolsBase):
    id: int


def assert_tool_ready(row):
    from bisheng.common.errcode.tool import ToolCreationPendingError

    if row is not None and row.is_preset != ToolPresetType.PRESET.value and row.creation_state != "READY":
        raise ToolCreationPendingError(resource_id=row.id)
    return row


class GptsToolsDao(GptsToolsBase):
    @classmethod
    def insert(cls, obj: GptsTools):
        with get_sync_db_session() as session:
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return obj

    @classmethod
    def query_by_name(cls, name: str) -> list[GptsTools]:
        with get_sync_db_session() as session:
            statement = select(GptsTools).where(GptsTools.name.like(f"%{name}%"))
            return session.exec(statement).all()

    @classmethod
    def update_tools(cls, data: GptsTools) -> GptsTools:
        with get_sync_db_session() as session:
            session.add(data)
            session.commit()
            session.refresh(data)
            return data

    @classmethod
    def update_tool_list(cls, data: list[GptsTools]) -> list[GptsTools]:
        with get_sync_db_session() as session:
            for one in data:
                session.add(one)
            session.commit()
            return data

    @classmethod
    def delete_tool(cls, data: GptsTools) -> GptsTools:
        data.is_delete = 1
        with get_sync_db_session() as session:
            session.add(data)
            if data.id is not None:
                from bisheng.dsh.domain.repositories.tool_pricing import ToolPricingRepository

                ToolPricingRepository.delete_for_tool_ids_sync(
                    session, tenant_id=data.tenant_id, tool_ids=[int(data.id)]
                )
            session.commit()
            session.refresh(data)
            return data

    @classmethod
    def delete_tool_by_ids(cls, tool_ids: list[int]) -> None:
        if not tool_ids:
            return
        with get_sync_db_session() as session:
            from bisheng.dsh.domain.repositories.tool_pricing import ToolPricingRepository

            statement = update(GptsTools).where(GptsTools.id.in_(tool_ids)).values(is_delete=1)
            session.exec(statement)
            ToolPricingRepository.delete_for_tool_ids_sync(session, tenant_id=None, tool_ids=[int(x) for x in tool_ids])
            session.commit()

    @classmethod
    def get_one_tool(cls, tool_id: int) -> GptsTools:
        with get_sync_db_session() as session:
            statement = select(GptsTools).where(GptsTools.id == tool_id)
            return session.exec(statement).first()

    @classmethod
    async def aget_one_tool(cls, tool_id: int) -> GptsTools:
        statement = select(GptsTools).where(GptsTools.id == tool_id)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.first()

    @classmethod
    def get_list_by_ids(cls, tool_ids: list[int]) -> list[GptsTools]:
        statement = select(GptsTools).where(col(GptsTools.id).in_(tool_ids)).where(GptsTools.is_delete == 0)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def aget_list_by_ids(cls, tool_ids: list[int]) -> list[GptsTools]:
        statement = select(GptsTools).where(col(GptsTools.id).in_(tool_ids)).where(GptsTools.is_delete == 0)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def get_list_by_type(cls, tool_type_ids: list[int]) -> list[GptsTools]:
        """
        Get all the tools under the Tools category
        """
        with get_sync_db_session() as session:
            statement = (
                select(GptsTools)
                .where(GptsTools.type.in_(tool_type_ids))
                .where(GptsTools.is_delete == 0)
                .order_by(GptsTools.create_time.desc())
            )
            return session.exec(statement).all()

    @classmethod
    async def aget_list_by_type(cls, tool_type_ids: list[int]) -> list[GptsTools]:
        """
        Get all the tools under the Tools category asynchronously
        """
        statement = (
            select(GptsTools)
            .where(GptsTools.type.in_(tool_type_ids))
            .where(GptsTools.is_delete == 0)
            .order_by(GptsTools.create_time.desc())
        )
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def aget_preset_child_keys(cls, tool_type_ids: list[int], tenant_id: int) -> dict[int, set[str]]:
        if not tool_type_ids:
            return {}
        statement = select(GptsTools.type, GptsTools.tool_key).where(
            GptsTools.type.in_(tool_type_ids), GptsTools.tenant_id == tenant_id
        )
        async with get_async_db_session() as session:
            rows = (await session.exec(statement)).all()
        keys = {}
        for category_id, tool_key in rows:
            keys.setdefault(category_id, set()).add(tool_key)
        return keys

    @classmethod
    def get_all_tool_type(cls, tool_type_ids: list[int]) -> list[GptsToolsType]:
        """
        Get all tool categories
        """
        with get_sync_db_session() as session:
            statement = select(GptsToolsType).filter(GptsToolsType.is_delete == 0, GptsToolsType.id.in_(tool_type_ids))
            return session.exec(statement).all()

    @classmethod
    async def aget_all_tool_type(cls, tool_type_ids: list[int]) -> list[GptsToolsType]:
        """get tool types by tool ids"""
        statement = select(GptsToolsType).filter(
            col(GptsToolsType.is_delete) == 0, col(GptsToolsType.id).in_(tool_type_ids)
        )
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def get_preset_tool_type(cls) -> list[GptsToolsType]:
        """
        Get all preset tool categories
        """
        with get_sync_db_session() as session:
            statement = select(GptsToolsType).where(
                GptsToolsType.is_preset == ToolPresetType.PRESET.value, GptsToolsType.is_delete == 0
            )
            statement = statement.order_by(GptsToolsType.update_time.desc())
            return session.exec(statement).all()

    @classmethod
    async def aget_preset_tool_type(cls) -> list[GptsToolsType]:
        """
        Get all preset tool categories asynchronously
        """
        statement = select(GptsToolsType).where(
            GptsToolsType.is_preset == ToolPresetType.PRESET.value, GptsToolsType.is_delete == 0
        )
        statement = statement.order_by(GptsToolsType.update_time.desc())
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def _get_user_tool_type_statement(
        cls,
        user_id: int,
        extra_tool_type_ids: list[int] | None = None,
        include_preset: bool = True,
        is_preset: ToolPresetType = None,
    ):
        """
        Get the value of all tool categories visible to the userstatement
        """
        statement = select(GptsToolsType).where(
            GptsToolsType.is_delete == 0,
            or_(GptsToolsType.is_preset == ToolPresetType.PRESET.value, GptsToolsType.creation_state == "READY"),
        )
        filters = []
        if extra_tool_type_ids:
            filters.append(or_(GptsToolsType.id.in_(extra_tool_type_ids), GptsToolsType.user_id == user_id))
        else:
            filters.append(GptsToolsType.user_id == user_id)
        if include_preset:
            filters.append(GptsToolsType.is_preset == ToolPresetType.PRESET.value)
        if is_preset is not None:
            statement = statement.where(GptsToolsType.is_preset == is_preset.value)
        statement = statement.where(or_(*filters))
        statement = statement.order_by(
            func.field(GptsToolsType.is_preset, ToolPresetType.PRESET.value).desc(), GptsToolsType.update_time.desc()
        )
        return statement

    @classmethod
    def get_user_tool_type(
        cls,
        user_id: int,
        extra_tool_type_ids: list[int] | None = None,
        include_preset: bool = True,
        is_preset: ToolPresetType = None,
    ) -> list[GptsToolsType]:
        """
        Get all tool categories visible to the user
        """
        statement = cls._get_user_tool_type_statement(user_id, extra_tool_type_ids, include_preset, is_preset)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def aget_user_tool_type(
        cls,
        user_id: int,
        extra_tool_type_ids: list[int] | None = None,
        include_preset: bool = True,
        is_preset: ToolPresetType = None,
    ) -> list[GptsToolsType]:
        """
        Get all tool categories visible to the user
        """
        statement = cls._get_user_tool_type_statement(user_id, extra_tool_type_ids, include_preset, is_preset)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def aget_tenant_tool_type(
        cls,
        tenant_id: int,
        include_preset: bool = True,
        is_preset: ToolPresetType = None,
        tool_type_ids: list[int] | None = None,
        include_preset_without_id_filter: bool = False,
    ) -> list[GptsToolsType]:
        """Get all tool categories under the current tenant.

        Used by admin-scope management views where a global super admin needs
        the scoped tenant's tool list instead of the operator's own user_id
        owned tools.
        """
        statement = select(GptsToolsType).where(
            GptsToolsType.is_delete == 0,
            GptsToolsType.tenant_id == tenant_id,
            or_(GptsToolsType.is_preset == ToolPresetType.PRESET.value, GptsToolsType.creation_state == "READY"),
        )
        if tool_type_ids is not None:
            id_condition = col(GptsToolsType.id).in_(tool_type_ids) if tool_type_ids else false()
            if include_preset_without_id_filter:
                statement = statement.where(or_(GptsToolsType.is_preset == ToolPresetType.PRESET.value, id_condition))
            elif not tool_type_ids:
                return []
            else:
                statement = statement.where(id_condition)
        if is_preset is not None:
            statement = statement.where(GptsToolsType.is_preset == is_preset.value)
        elif not include_preset:
            statement = statement.where(GptsToolsType.is_preset != ToolPresetType.PRESET.value)
        statement = statement.order_by(
            func.field(GptsToolsType.is_preset, ToolPresetType.PRESET.value).desc(),
            GptsToolsType.update_time.desc(),
        )
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def filter_tool_types_by_ids(
        cls,
        tool_type_ids: list[int],
        keyword: str | None = None,
        page: int = 0,
        limit: int = 0,
        include_preset: bool = False,
    ) -> (list[GptsToolsType], int):
        """
        By Tool CategoryidFilter Category
        """
        statement = select(GptsToolsType).where(
            GptsToolsType.is_delete == 0,
            or_(GptsToolsType.is_preset == ToolPresetType.PRESET.value, GptsToolsType.creation_state == "READY"),
        )
        count_statement = select(func.count(GptsToolsType.id)).where(
            GptsToolsType.is_delete == 0,
            or_(GptsToolsType.is_preset == ToolPresetType.PRESET.value, GptsToolsType.creation_state == "READY"),
        )
        if not include_preset:
            statement = statement.where(GptsToolsType.is_preset != ToolPresetType.PRESET.value)
            count_statement = count_statement.where(GptsToolsType.is_preset != ToolPresetType.PRESET.value)

        if tool_type_ids:
            statement = statement.where(GptsToolsType.id.in_(tool_type_ids))
            count_statement = count_statement.where(GptsToolsType.id.in_(tool_type_ids))
        if keyword:
            statement = statement.where(
                or_(GptsToolsType.name.like(f"%{keyword}%"), GptsToolsType.description.like(f"%{keyword}%"))
            )
            count_statement = count_statement.where(
                or_(GptsToolsType.name.like(f"%{keyword}%"), GptsToolsType.description.like(f"%{keyword}%"))
            )

        if limit and page:
            statement = statement.offset((page - 1) * limit).limit(limit).order_by(GptsToolsType.update_time.desc())
        with get_sync_db_session() as session:
            return session.exec(statement).all(), session.scalar(count_statement)

    @classmethod
    def get_one_tool_type(cls, tool_type_id: int) -> GptsToolsType:
        """
        Get details about a category, includingopenapiright of privacyschemaAgreement Wording
        """
        with get_sync_db_session() as session:
            statement = select(GptsToolsType).where(GptsToolsType.id == tool_type_id)
            return assert_tool_ready(session.exec(statement).first())

    @classmethod
    async def aget_one_tool_type(cls, tool_type_id: int) -> GptsToolsType:
        """
        Get details about a category asynchronously, includingopenapiright of privacyschemaAgreement Wording
        """
        statement = select(GptsToolsType).where(GptsToolsType.id == tool_type_id)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return assert_tool_ready(result.first())

    @classmethod
    async def get_one_tool_type_by_name(cls, user_id: int, tool_type_name: str) -> GptsToolsType:
        """
        Get the details of a tool category asynchronously
        """
        statement = select(GptsToolsType).filter(
            col(GptsToolsType.name) == tool_type_name,
            col(GptsToolsType.user_id) == user_id,
            col(GptsToolsType.is_delete) == 0,
        )
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.first()

    @classmethod
    async def insert_tool_type(cls, data: GptsToolsTypeRead, *, before_save=None) -> GptsToolsTypeRead:
        """
        Add Tool Category and the corresponding list of tools
        """
        children = data.children
        gpts_tool_type = GptsToolsType(**data.model_dump(exclude={"children"}), creation_state="PENDING")
        # Insert Tool Category
        async with get_async_db_session() as session:
            session.add(gpts_tool_type)
            await session.flush()
            if before_save:
                await before_save(session, gpts_tool_type.id)
            if children:
                # Insert Tools List
                for one in children:
                    one.tenant_id = gpts_tool_type.tenant_id
                    one.type = gpts_tool_type.id
                    one.tool_key = cls.get_tool_key(gpts_tool_type.id, one)
                session.add_all(children)
            await session.commit()
            await session.refresh(gpts_tool_type)
        res = GptsToolsTypeRead(**gpts_tool_type.model_dump(), children=children)
        return res

    @classmethod
    async def update_tool_type(
        cls,
        data: GptsToolsType,
        del_tool_ids: list[int],
        add_tool_list: list[GptsTools],
        update_tool_list: list[GptsTools],
        *,
        before_save=None,
    ):
        """
        Update Tool Category Information
        param data: GptsToolsType
        param del_tool_ids: Tools to removeid
        param add_tool_list: List of tools that need to be added
        param update_tool_list: List of tools that need to be updated
        """
        finally_children = []
        with tenant_execution_scope(int(data.tenant_id)), strict_tenant_filter():
            async with get_async_db_session() as session:
                if before_save:
                    await before_save(session, data.id)
                # Update tool category data
                session.add(data)
                # Delete a list of tools that don't exist
                if del_tool_ids:
                    from bisheng.dsh.domain.repositories.tool_pricing import ToolPricingRepository

                    delete_old_tools = (
                        update(GptsTools)
                        .where(
                            GptsTools.tenant_id == data.tenant_id,
                            GptsTools.type == data.id,
                            GptsTools.id.in_(del_tool_ids),
                        )
                        .values(is_delete=1)
                    )
                    await session.exec(delete_old_tools)
                    await ToolPricingRepository.adelete_for_tool_ids(
                        session, tenant_id=data.tenant_id, tool_ids=[int(x) for x in del_tool_ids]
                    )
                # Add Tool List
                for one in add_tool_list:
                    one.tenant_id = data.tenant_id
                    one.type = data.id
                    one.tool_key = cls.get_tool_key(data.id, one)
                    session.add(one)
                    finally_children.append(one)
                # Update Tool List
                for one in update_tool_list:
                    if one.type != data.id or one.tenant_id != data.tenant_id:
                        raise ValueError("Tool child does not belong to the verified parent")
                    session.add(one)
                    finally_children.append(one)
                await session.commit()
                await session.refresh(data)

    @classmethod
    async def aset_tool_type_is_shared(cls, tool_type_id: int, is_shared: bool) -> None:
        """F017: flip the is_shared flag on a tool type row. Small helper so the
        share-on-create path does not depend on ``update_tool_type``'s 4-arg
        contract when we only need to toggle one column.
        """
        async with get_async_db_session() as session:
            stmt = update(GptsToolsType).where(GptsToolsType.id == tool_type_id).values(is_shared=is_shared)
            await session.exec(stmt)
            await session.commit()

    @classmethod
    async def delete_tool_type(cls, tool_type_id: int, *, tenant_id: int) -> None:
        from bisheng.dsh.domain.repositories.tool_pricing import ToolPricingRepository

        group_scope = (
            GptsToolsType.id == tool_type_id,
            GptsToolsType.tenant_id == tenant_id,
            GptsToolsType.is_preset != ToolPresetType.PRESET.value,
        )
        child_scope = (
            GptsTools.type == tool_type_id,
            GptsTools.tenant_id == tenant_id,
            GptsTools.is_preset != ToolPresetType.PRESET.value,
        )
        with tenant_execution_scope(tenant_id), strict_tenant_filter():
            async with get_async_db_session() as session:
                # 锁定已鉴权的工具组。查询和更新使用相同的租户及工具组条件。
                kind = (
                    await session.exec(select(GptsToolsType.is_preset).where(*group_scope).with_for_update())
                ).first()
                if kind is None:
                    return
                if kind == ToolPresetType.MCP.value:
                    from bisheng.tool.domain.repositories.mcp_oauth import McpOAuthRepository

                    await McpOAuthRepository.retire(session, tenant_id, tool_type_id)
                tool_ids = (await session.exec(select(GptsTools.id).where(*child_scope))).all()
                await session.exec(update(GptsToolsType).where(*group_scope).values(is_delete=1))
                await session.exec(update(GptsTools).where(*child_scope).values(is_delete=1))
                await ToolPricingRepository.adelete_for_tool_ids(session, tenant_id=tenant_id, tool_ids=list(tool_ids))
                await session.commit()

    @classmethod
    def get_tool_key(cls, tool_type_id: int, gpt_tool: GptsTools) -> str:
        """
        of stitching custom toolstool_key
        """
        if gpt_tool.is_preset == ToolPresetType.MCP.value:
            return f"{gpt_tool.name}_{generate_uuid()[:8]}"
        return f"tool_type_{tool_type_id}_{md5_hash(gpt_tool.name)}"

    @classmethod
    async def update_tools_extra(cls, tool_type_id: int, extra: str) -> bool:
        async with get_async_db_session() as session:
            category = (await session.exec(select(GptsToolsType).where(GptsToolsType.id == tool_type_id))).first()
            if category and category.is_preset == ToolPresetType.PRESET.value:
                # Include deleted children: their keys still identify the preset category.
                keys = (
                    await session.exec(
                        select(GptsTools.tool_key).where(
                            GptsTools.type == tool_type_id, GptsTools.tenant_id == category.tenant_id
                        )
                    )
                ).all()
                if not keys or "web_search" in keys:
                    from fastapi import HTTPException

                    raise HTTPException(status_code=409, detail="Use web-search/settings with a revision")
            image_category = (
                category
                and category.is_preset == ToolPresetType.PRESET.value
                and set(keys) & {"image_generation", "dalle_image_generator"}
            )
            statement = update(GptsToolsType).where(col(GptsToolsType.id) == tool_type_id).values(extra=extra)
            if image_category:
                statement = statement.where(GptsToolsType.tenant_id == category.tenant_id)
            await session.exec(statement)
            statement = update(GptsTools).where(col(GptsTools.type) == tool_type_id).values(extra=text("NULL"))
            if image_category:
                statement = statement.where(GptsTools.tenant_id == category.tenant_id)
            await session.exec(statement)
            await session.commit()
            return True

    @staticmethod
    def _tool_by_key_statement(tool_key: str):
        """Select one builtin row by tool_key, preferring the current tenant's own row.

        Every tenant owns one row per builtin tool_key, and the tenant filter lets
        a child tenant also see root rows. Without an order, ``.first()`` may return
        the root row, whose id and tool type are not the ones the child tenant's
        users select and are authorized against. A visible row from another
        tenant is used only when the current tenant has none.
        """
        from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_TOOL_KEYS

        if tool_key in IMAGE_TOOL_KEYS:
            statement = select(GptsTools).where(col(GptsTools.tool_key).in_(IMAGE_TOOL_KEYS), GptsTools.is_delete == 0)
        else:
            statement = select(GptsTools).where(GptsTools.tool_key == tool_key)
        tenant_id = get_current_tenant_id()
        if tenant_id is not None:
            statement = statement.order_by(case((GptsTools.tenant_id == tenant_id, 0), else_=1))
        return statement.order_by(GptsTools.id)

    @classmethod
    def get_tool_by_tool_key(cls, tool_key: str) -> GptsTools:
        with get_sync_db_session() as session:
            result = session.exec(cls._tool_by_key_statement(tool_key))
            return cls._resolve_tool_key(tool_key, result)

    @staticmethod
    def _resolve_tool_key(tool_key, result):
        from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_TOOL_KEYS

        if tool_key not in IMAGE_TOOL_KEYS:
            return result.first()
        rows = result.all()
        if not rows:
            return None
        matches = [row for row in rows if row.tenant_id == rows[0].tenant_id]
        if len(matches) != 1 or matches[0].is_preset != ToolPresetType.PRESET.value:
            raise ValueError("图像生成工具名称冲突。请联系管理员检查配置。")
        return matches[0]

    @classmethod
    async def aget_tool_by_tool_key(cls, tool_key: str) -> GptsTools:
        statement = cls._tool_by_key_statement(tool_key)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return cls._resolve_tool_key(tool_key, result)
