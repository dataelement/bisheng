"""Work deliverables. A local path is never part of the wire contract."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: Key


class Source(Command):
    desktop_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{32,128}$")]
    session_id: Key
    source_id: Key
    source_version: Key
    expected_version: Key | None
    confirmed: Literal[True]
    kind: Literal["work"]


class Upload(Source):
    filename: str = Field(min_length=1, max_length=240)
    size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    grant: Key | None = None

    @field_validator("filename")
    @classmethod
    def work_filename(cls, name):
        if (
            any(ch in "/\\:" or not ch.isprintable() for ch in name)
            or name.strip() != name
            or not name.strip(". ")
            or len(name.encode()) > 255
        ):
            raise ValueError("Invalid Work filename")
        return name


class Version(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version_id: Key


class Copy(Version, Command):
    space_id: int = Field(gt=0)
    parent_id: int | None = Field(default=None, gt=0)
