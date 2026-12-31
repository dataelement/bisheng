import re

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, TypeAdapter, field_validator

_http_url = TypeAdapter(AnyHttpUrl)


def validate_target(value: str) -> str:
    url = value.strip()
    if not re.match(r"^https?://[^/?#\\\s]", url, re.I) or re.search(r"[\\\x00-\x1f\x7f]", value):
        raise ValueError("Invalid website URL")
    parsed = _http_url.validate_python(url)
    if parsed.username or parsed.password:
        raise ValueError("Website URLs cannot contain credentials")
    return url


class ExternalAppInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128, pattern=r"\S")
    description: str | None = Field(default=None, max_length=1000)
    logo: str | None = Field(default=None, max_length=512)
    external_url: str

    _validate_url = field_validator("external_url")(validate_target)


class ExternalAppEdit(ExternalAppInput):
    revision: int = Field(ge=1)


class ExternalPublish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int | None = Field(default=None, ge=1)
