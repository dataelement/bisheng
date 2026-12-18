"""Frozen HTTP probe settings shared by both v2 executors."""

import re

import httpx
from pydantic import BaseModel, Field, field_validator

DEFAULT_REQUEST_TIMEOUT = 2


class HealthProbe(BaseModel):
    path: str = "/"
    # Mirror the app manifest bounds. The status RPC has a 15-second budget.
    timeout: int = Field(default=DEFAULT_REQUEST_TIMEOUT, strict=True, ge=1, le=10)
    startup_timeout: int | None = Field(default=None, strict=True, ge=1, le=1800)

    @field_validator("path")
    @classmethod
    def _local_path(cls, value: str) -> str:
        if not re.fullmatch(r"/(?!/)[^\s\\?#\x00-\x1f\x7f]*", value):
            raise ValueError("health_path_invalid")
        return value

    def url(self, host: str, port: int) -> str:
        address = f"[{host}]" if ":" in host else host
        return f"http://{address}:{port}{self.path}"


def http_status(url: str, *, timeout: float) -> int:
    with httpx.stream("GET", url, timeout=timeout, trust_env=False, follow_redirects=False) as response:
        return response.status_code
