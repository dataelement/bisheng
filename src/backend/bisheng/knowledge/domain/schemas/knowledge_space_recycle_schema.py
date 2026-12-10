from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


RECYCLE_BATCH_LIMIT = 50
RecycleResourceId = Annotated[int, Field(gt=0, strict=True)]
RecycleSort = Literal["delete_time", "file_name", "file_type", "file_size", "name", "type", "size"]
RecycleSortOrder = Literal["asc", "desc"]


class RecycleIds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[RecycleResourceId] = Field(min_length=1, max_length=RECYCLE_BATCH_LIMIT)


class OpenRecycleIds(RecycleIds):
    knowledge_id: RecycleResourceId


class OpenRecycleItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: RecycleResourceId
    file_type: Literal[0, 1]


class OpenRecycleTrash(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_id: RecycleResourceId
    items: list[OpenRecycleItem] | None = Field(default=None, min_length=1, max_length=RECYCLE_BATCH_LIMIT)
    ids: list[RecycleResourceId] | None = Field(default=None, min_length=1, max_length=RECYCLE_BATCH_LIMIT)

    @model_validator(mode="after")
    def require_one_selection(self):
        if (self.ids is None) == (self.items is None):
            raise ValueError("Supply exactly one of ids or items")
        return self
