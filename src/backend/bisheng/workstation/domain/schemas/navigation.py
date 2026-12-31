from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    kind: Literal["builtin", "hosted", "external"]
    group: Literal["sidebar", "more", "hidden"]
    label: str = Field(default="", max_length=10, pattern=r"^[^\x00-\x1F\x7F]*$")
    icon: Literal[
        "", "book", "bell", "apps", "tool", "compass", "globe", "box", "chart", "file", "star", "link", "folder"
    ] = ""


class Version(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=1, max_length=100)


class Draft(Version):
    entries: list[Entry]
