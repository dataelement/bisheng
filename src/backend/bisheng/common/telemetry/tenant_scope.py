"""One immutable statistics scope, including the permanent legacy-tenant rule."""

from dataclasses import dataclass

from bisheng.common.errcode.telemetry import UsageScopeDeniedError
from bisheng.core.context.tenant import get_current_tenant_id


@dataclass(frozen=True)
class TelemetryReadScope:
    tenant_id: int

    def __post_init__(self):
        if type(self.tenant_id) is not int or self.tenant_id <= 0:
            raise UsageScopeDeniedError()

    @classmethod
    def from_current(cls) -> "TelemetryReadScope":
        return cls(get_current_tenant_id())

    def es_filter(self, *, raw: bool = False) -> dict:
        field = "user_context.tenant_id" if raw else "tenant_id"
        value = self.tenant_id if raw else str(self.tenant_id)
        explicit = {"term": {field: value}}
        if self.tenant_id != 1:
            return explicit
        return {
            "bool": {
                "should": [explicit, {"bool": {"must_not": [{"exists": {"field": field}}]}}],
                "minimum_should_match": 1,
            }
        }
