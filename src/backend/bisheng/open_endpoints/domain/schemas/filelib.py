from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class APIAddQAParam(BaseModel):
    question: str
    answer: list[str]
    extra: dict | None = {}


class APIAppendQAParam(BaseModel):
    relative_questions: list[str] = []
    id: str = None


class QueryQAParam(BaseModel):
    timeRange: list[str]


class KnowledgeBaseFilter(BaseModel):
    """Per-knowledge-base filter applied when retrieving chunks."""

    knowledge_base_id: int = Field(..., description="Must appear in knowledge_base_ids")
    tags: list[str] = Field(
        default_factory=list,
        description="Tag names defined under this knowledge base used to narrow files",
    )
    tag_match_mode: Literal["ANY", "ALL"] = Field(
        default="ANY",
        description="ANY = file matches any tag; ALL is reserved for future use",
    )


class RetrieveFilters(BaseModel):
    knowledge_base_filters: list[KnowledgeBaseFilter] = Field(default_factory=list)


class RetrieveReq(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, description="User question")
    knowledge_base_ids: list[int] = Field(
        ..., min_length=1, description="Knowledge base ids to search across"
    )
    filters: RetrieveFilters | None = None
    top_k: int = Field(default=10, ge=1, le=200, description="Max chunks to return")
    max_content: int = Field(
        default=15000,
        ge=1,
        description="Per-knowledge-base content length cap during merge",
    )


class RetrieveChunk(BaseModel):
    content: str
    knowledge_id: int
    document_id: int
    document_name: str
    chunk_index: int
    document_update_time: str = Field(
        default="",
        description="Latest update time of the source document (YYYY-MM-DD HH:mm:ss)",
    )


class RetrieveResp(BaseModel):
    chunks: list[RetrieveChunk]
    total: int


class OpenSpaceFolderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    parent_id: int | None = Field(default=None, gt=0)

    @field_validator("name")
    @classmethod
    def validate_folder_name(cls, value: str) -> str:
        # 与 MCP 的 folder_create 保持一致：不允许路径分隔符和 . / ..
        if value in {".", ".."}:
            raise ValueError("folder name must not be '.' or '..'")
        if "/" in value or "\\" in value:
            raise ValueError("folder name must not contain path separators (slash or backslash)")
        return value


class OpenUploadTokenRequest(BaseModel):
    """Binding of a one-time upload credential: one space, one folder, one size cap."""

    model_config = ConfigDict(extra="forbid")

    knowledge_id: int = Field(gt=0, description="Target knowledge space id.")
    parent_id: int | None = Field(default=None, gt=0, description="Target folder id; null = space root.")
    file_size: int = Field(ge=1, le=1024 * 1024 * 1024, description="File size in bytes (1 byte to 1024 MB); the upload itself is checked against the web limits (50 MB documents, 1024 MB audio/video).")


class OpenSpaceTagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tag_name: str = Field(min_length=1, max_length=100)


class OpenSpaceFileTags(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_id: int = Field(gt=0)
    file_id: int = Field(gt=0)
    tag_ids: list[int] = Field(max_length=100)
    expected_tag_ids: list[int] | None = Field(default=None, max_length=500)


class OpenMoveItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(gt=0)
    type: Literal["file", "folder"]


class OpenFileMove(BaseModel):
    """Move files or folders inside a knowledge space, or to another space (suite use)."""

    model_config = ConfigDict(extra="forbid")

    knowledge_id: int = Field(gt=0, description="Source knowledge space ID")
    items: list[OpenMoveItem] = Field(min_length=1, max_length=50, description="Files or folders to move, at most 50")
    target_space_id: int | None = Field(default=None, gt=0, description="Destination space; defaults to the source space")
    target_folder_id: int | None = Field(default=None, gt=0, description="Destination folder; omit for the space root")
