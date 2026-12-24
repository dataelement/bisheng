"""Default model for new conversations: employee setting, tenant default and the effective pick."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from bisheng.dsh.domain.schemas.contracts import DshContract

PersonalMode = Literal["model", "last"]


class PersonalDefault(BaseModel):
    # None = follow the tenant default: no stored row, or a row whose mode was cleared
    # (choosing "follow" keeps the row so its version keeps counting).
    mode: PersonalMode | None = None
    model_id: int | None = None
    # Model display name, kept even when the model is hidden; None once it is deleted.
    display_name: str | None = None
    # mode=model whose model is no longer visible to this employee.
    unavailable: bool = False
    # Version of the stored setting (0 when never saved); send it back with PUT.
    version: int = 0


class TenantDefault(BaseModel):
    model_id: int | None = None
    display_name: str | None = None
    visible: bool = False


class EffectiveDefault(BaseModel):
    # "last": the caller resolves its own last pick, then the remaining fallbacks.
    source: Literal["personal", "tenant", "last"]
    model_id: int | None = None


class DefaultModelState(BaseModel):
    personal: PersonalDefault
    tenant: TenantDefault
    effective: EffectiveDefault


class DefaultModelUpdate(DshContract):
    mode: PersonalMode | None
    model_id: int | None = Field(default=None, ge=1, le=9223372036854775807)
    # Optional optimistic check: the ``personal.version`` the caller read. Older callers omit it.
    version: int | None = Field(default=None, ge=0, le=9223372036854775807)

    @model_validator(mode="after")
    def check_model(self):
        if (self.mode == "model") != (self.model_id is not None):
            raise ValueError("model_id is required exactly when mode is model")
        return self
