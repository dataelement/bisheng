from typing import Self

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope

from ..models import LLMDao, LLMModel, LLMServer
from ..share_fallback import (
    aget_model_by_id_with_share_fallback,
    aget_server_by_id_with_share_fallback,
    get_model_by_id_with_share_fallback,
    get_server_by_id_with_share_fallback,
)


class BishengBase(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, validate_by_name=True, validate_by_alias=True)

    model_id: int = Field(description="Saved by backend servicemodelUniqueness quantificationID")
    model_name: str = Field(default="", description="model name in mysql")

    # field for telemetry logging
    app_id: str = Field(..., description="application id")
    app_type: ApplicationTypeEnum = Field(..., description="application type")
    app_name: str = Field(..., description="application name")
    user_id: int = Field(..., description="invoke user id")
    # F016: a model administrators chose for an internal step (answer traceability, image view).
    # It is billed to the invoking user without checking the user's selectable models.
    admin_selected: bool = Field(default=False, description="administrator-chosen helper model")

    # bishengStrongly related business parameters
    model_info: LLMModel | None = Field(default=None, description="Model Configuration Information")
    server_info: LLMServer | None = Field(default=None, description="Service Provider Information")

    @classmethod
    async def get_class_instance(cls, **kwargs: dict) -> Self:
        model_id: int | None = kwargs.pop("model_id", None)
        model_info, server_info = await cls.get_model_server_info(model_id)
        instance = cls(
            model_id=model_id,
            model_name=model_info.model_name,
            model_info=model_info,
            server_info=server_info,
            **kwargs,
        )
        return instance

    @classmethod
    def get_class_instance_from_snapshot(cls, *, model_info: LLMModel, server_info: LLMServer, **kwargs) -> Self:
        """Build from an already authorized snapshot without another cached read."""
        if "model_id" in kwargs or "model_name" in kwargs:
            raise ValueError("Snapshot identity cannot be overridden")
        if model_info is None or server_info is None or model_info.server_id != server_info.id:
            raise ValueError("Model and provider snapshots must match")
        return cls(
            model_id=model_info.id,
            model_name=model_info.model_name,
            model_info=model_info,
            server_info=server_info,
            **kwargs,
        )

    @classmethod
    async def get_model_server_info(cls, model_id: int | None) -> tuple[LLMModel | None, LLMServer | None]:
        # Root-share fallback handles the system-default case where the
        # model_id resolved via tenant_system_model_config points to a
        # Root-owned row that the child's tenant filter would otherwise hide.
        if not model_id:
            return None, None
        model_info = await aget_model_by_id_with_share_fallback(model_id, cache=True)
        if not model_info:
            return None, None
        server_info = await aget_server_by_id_with_share_fallback(
            model_info.server_id,
            cache=True,
        )
        return model_info, server_info

    @classmethod
    def get_model_server_info_sync(cls, model_id: int | None) -> tuple[LLMModel | None, LLMServer | None]:
        if not model_id:
            return None, None
        model_info = get_model_by_id_with_share_fallback(model_id, cache=True)
        if not model_info:
            return None, None
        server_info = get_server_by_id_with_share_fallback(
            model_info.server_id,
            cache=True,
        )
        return model_info, server_info

    async def update_model_status(self, status: int, remark: str = ""):
        """Record runtime health in the model owner's scope without changing the call result."""
        caller_tenant = get_current_tenant_id()
        try:
            if self.model_info is None or self.model_info.status == status:
                return
            with tenant_execution_scope(self.model_info.tenant_id):
                updated = await LLMDao.aupdate_model_status(
                    self.model_id,
                    status,
                    remark[-500:],
                    tenant_id=self.model_info.tenant_id,
                    server_id=self.model_info.server_id,
                )
            if updated:
                self.model_info.status = status
        except Exception:
            # Health observations are best-effort and must not replace the model call's result or error.
            logger.exception(
                "Model health writeback failed: model_id={} caller_tenant={} owner_tenant={}",
                self.model_id,
                caller_tenant,
                getattr(self.model_info, "tenant_id", None),
            )

    def sync_update_model_status(self, status: int, remark: str = ""):
        """Record runtime health in the model owner's scope without changing the call result."""
        caller_tenant = get_current_tenant_id()
        try:
            if self.model_info is None or self.model_info.status == status:
                return
            with tenant_execution_scope(self.model_info.tenant_id):
                updated = LLMDao.update_model_status(
                    self.model_id,
                    status,
                    remark[-500:],
                    tenant_id=self.model_info.tenant_id,
                    server_id=self.model_info.server_id,
                )
            if updated:
                self.model_info.status = status
        except Exception:
            # Health observations are best-effort and must not replace the model call's result or error.
            logger.exception(
                "Model health writeback failed: model_id={} caller_tenant={} owner_tenant={}",
                self.model_id,
                caller_tenant,
                getattr(self.model_info, "tenant_id", None),
            )

    def get_server_info_config(self):
        if self.server_info and self.server_info.config:
            return self.server_info.config
        return {}

    def get_model_info_config(self):
        if self.model_info and self.model_info.config:
            return self.model_info.config
        return {}
