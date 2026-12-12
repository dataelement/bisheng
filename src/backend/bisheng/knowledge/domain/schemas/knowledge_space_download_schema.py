from typing import Literal

from pydantic import BaseModel, Field

from bisheng.knowledge.domain.schemas.knowledge_space_schema import BatchDownloadReq

DOWNLOAD_PAGE_SIZE = 100


class DownloadManifestRequest(BatchDownloadReq):
    cursor: str | None = Field(default=None, max_length=512)


class DownloadManifestEntry(BaseModel):
    path: list[str]
    file_id: int | None = None
    revision: str | None = None


class DownloadManifestPage(BaseModel):
    entries: list[DownloadManifestEntry] = Field(default_factory=list)
    next_cursor: str | None = None
    skipped: int = 0
    failed: int = 0
    empty_reason: Literal["no_downloadable_items"] | None = None


class DownloadArchiveResult(BaseModel):
    url: str = ""
    file_count: int = 0
    folder_count: int = 0
    skipped: int = 0
    failed: int = 0
