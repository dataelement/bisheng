from datetime import datetime
from typing import Optional, List

from sqlalchemy import Integer
from bisheng.core.database.dialect_helpers import LargeText, UPDATE_TIME_SERVER_DEFAULT
from sqlmodel import Field, select, col, Column, Text, DateTime, text, CHAR

from bisheng.core.database import get_async_db_session
from bisheng.common.models.base import SQLModelSerializable


class LinsightSOPBase(SQLModelSerializable):
    """
    Inspiration SOPModel Base Class
    """
    name: str = Field(..., description='SOPPart Name', sa_column=Column(Text, nullable=False))
    description: Optional[str] = Field(default=None, description='SOPDescription', sa_column=Column(Text))
    user_id: int = Field(..., description='UsersID', foreign_key="user.user_id", nullable=False)
    content: str = Field(..., description='SOPContents',
                         sa_column=Column(LargeText, nullable=False, comment="SOPContents"))

    rating: Optional[int] = Field(default=0, ge=0, le=5, description='SOPScore, Range0-5')
    showcase: Optional[bool] = Field(default=False, index=True, description='Whether to display it on the homepage as a featured case')
    vector_store_id: Optional[str] = Field(..., description='Vector StorageID',
                                           sa_column=Column(CHAR(36), nullable=False, comment="Vector StorageID"))

    linsight_version_id: Optional[str] = Field(default=None,
                                               description='Inspiration Conversation VersionID, used to query the running results of a featured case',
                                               sa_column=Column(CHAR(36), nullable=True))
    tenant_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text('1'),
                         index=True, comment='Tenant ID'),
    )
    create_time: datetime = Field(default_factory=datetime.now, description='Creation Time',
                                  sa_column=Column(DateTime, nullable=False, server_default=text('CURRENT_TIMESTAMP')))
    update_time: Optional[datetime] = Field(default=None, sa_column=Column(
        DateTime, nullable=True, server_default=UPDATE_TIME_SERVER_DEFAULT))


class LinsightSOP(LinsightSOPBase, table=True):
    """
    Inspiration SOPModels
    """
    __tablename__ = "linsight_sop"
    id: Optional[int] = Field(default=None, primary_key=True, description='SOPUniqueness quantificationID')


class LinsightSOPRecord(SQLModelSerializable, table=True):
    """
    InspirationSOPRun the record sheet to record the results generated during the execution of the Ideasop
    """
    __tablename__ = "linsight_sop_record"
    id: Optional[int] = Field(default=None, primary_key=True, description='SOPRecord UniqueID')
    name: str = Field(..., description='SOPPart Name', sa_column=Column(Text, nullable=False))
    description: Optional[str] = Field(default=None, description='SOPDescription', sa_column=Column(Text))
    user_id: int = Field(..., description='UsersID', foreign_key="user.user_id", nullable=False)
    content: str = Field(..., description='SOPContents',
                         sa_column=Column(LargeText, nullable=False, comment="SOPContents"))

    rating: Optional[int] = Field(default=0, ge=0, le=5, description='SOPScore, Range0-5')
    execute_feedback: Optional[str] = Field(None, description='Execution Result Feedback Information', sa_type=Text, nullable=True)
    linsight_version_id: Optional[str] = Field(default=None, description='Inspiration Conversation Versionid, sync ratings')
    tenant_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text('1'),
                         index=True, comment='Tenant ID'),
    )
    create_time: datetime = Field(default_factory=datetime.now, description='Creation Time',
                                  sa_column=Column(DateTime, nullable=False, server_default=text('CURRENT_TIMESTAMP')))
    update_time: Optional[datetime] = Field(default=None, sa_column=Column(
        DateTime, nullable=True, server_default=UPDATE_TIME_SERVER_DEFAULT))


class LinsightSOPDao(LinsightSOPBase):
    """
    Inspiration SOPData Access Objects
    """

    @classmethod
    async def get_sops_by_ids(cls, sop_ids: List[int]) -> List[LinsightSOP]:
        """
        accordingSOP IDGet listSOPObjects
        """
        async with get_async_db_session() as session:
            statement = select(LinsightSOP).where(col(LinsightSOP.id).in_(sop_ids))
            result = await session.exec(statement)
            sop_list = result.all()
            return sop_list
