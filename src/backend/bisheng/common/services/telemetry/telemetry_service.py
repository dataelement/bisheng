"""Ordinary asynchronous telemetry with a trusted identity captured before scheduling."""

import asyncio
import contextvars
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from elasticsearch import AsyncElasticsearch, Elasticsearch
from elasticsearch import exceptions as es_exceptions

from bisheng.common.constants.enums.telemetry import BaseTelemetryTypeEnum
from bisheng.common.errcode.telemetry import UsageScopeDeniedError
from bisheng.common.schemas.telemetry.base_telemetry_schema import BaseTelemetryEvent, T_EventData, UserContext
from bisheng.common.schemas.telemetry.client_usage import ClientUsageEventData
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import get_current_tenant_id, is_tenant_filter_bypassed
from bisheng.core.search.elasticsearch.manager import get_statistics_es_connection, get_statistics_es_connection_sync

logger = logging.getLogger(__name__)

INDEX_MAPPING = {
    "mappings": {  # Defining the indexed Mapping
        "properties": {
            "event_id": {"type": "keyword"},
            "event_type": {"type": "keyword"},
            "trace_id": {"type": "keyword"},
            "timestamp": {"type": "date", "format": "strict_date_optional_time||epoch_second"},
            "user_context": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "integer"},
                    "user_name": {"type": "keyword"},
                    "user_group_infos": {
                        "type": "object",
                        "properties": {"user_group_id": {"type": "integer"}, "user_group_name": {"type": "keyword"}},
                    },
                    "user_role_infos": {
                        "type": "object",
                        "properties": {
                            "role_id": {"type": "integer"},
                            "role_name": {"type": "keyword"},
                            "group_id": {"type": "integer"},
                        },
                    },
                    "user_department_infos": {
                        "type": "object",
                        "properties": {"department_id": {"type": "integer"}, "department_name": {"type": "keyword"}},
                    },
                },
            },
            "event_data": {"type": "object", "dynamic": True},
        }
    }
}


# Only additive fields are put on existing indices; old scalar types are untouched.
_USAGE_PROPERTIES = {}
for _event, _times, _ids in (
    (
        "dsh_user_submission",
        ("accepted_at_ms",),
        ("submission_id", "agent_session_id", "root_session_id", "root_resolution_reason"),
    ),
    (
        "dsh_agent_span",
        ("started_at_ms", "ended_at_ms", "observed_at_ms"),
        (
            "span_id",
            "agent_session_id",
            "root_session_id",
            "parent_session_id",
            "span_type",
            "boundary_kind",
            "related_call_id",
            "wait_scope",
            "partial_reason",
        ),
    ),
    ("dsh_client_capture", ("observed_at_ms",), ("collector_instance_id", "runtime")),
):
    for _field in _times:
        _USAGE_PROPERTIES[f"{_event}_{_field}"] = {"type": "date", "format": "epoch_millis"}
    for _field in (*_ids, "event_name"):
        _USAGE_PROPERTIES[f"{_event}_{_field}"] = {"type": "keyword"}
    for _field in ("schema_version", "capture_version", "turn", "step", "source_start_seq", "source_end_seq"):
        _USAGE_PROPERTIES[f"{_event}_{_field}"] = {"type": "long"}

_USAGE_PROPERTIES["model_invoke_request_id"] = {"type": "keyword"}
_USAGE_PROPERTIES["dsh_user_submission_query_text"] = {"type": "text", "index": False}
_USAGE_PROPERTIES["dsh_user_submission_has_attachment"] = {"type": "boolean"}

TENANT_MAPPING = {
    "properties": {
        "user_context": {"properties": {"tenant_id": {"type": "long"}}},
        "event_data": {"properties": _USAGE_PROPERTIES},
    }
}
INDEX_MAPPING["mappings"]["properties"]["user_context"]["properties"]["tenant_id"] = {"type": "long"}
INDEX_MAPPING["mappings"]["properties"]["event_data"]["properties"] = _USAGE_PROPERTIES


class TelemetryContextProvider(Protocol):
    async def load(self, tenant_id: int, user_id: int) -> UserContext: ...

    def load_sync(self, tenant_id: int, user_id: int) -> UserContext: ...


class BaseTelemetryService:
    """Best-effort statistics; failures never change the calling business result."""

    _index_name = "base_telemetry_events"
    _index_initialized = False
    _USER_CONTEXT_TTL_SECONDS = 60.0
    _user_context_cache: dict[tuple[int, int], tuple[float, UserContext]] = {}
    _user_context_cache_lock = threading.Lock()
    _context_provider: TelemetryContextProvider | None = None

    @classmethod
    def configure_context_provider(cls, provider: TelemetryContextProvider | None) -> None:
        cls._context_provider = provider
        with cls._user_context_cache_lock:
            cls._user_context_cache.clear()

    @staticmethod
    def _resolve_tenant(tenant_id: int | None = None) -> int:
        if tenant_id is None and is_tenant_filter_bypassed():
            raise UsageScopeDeniedError()
        value = tenant_id if tenant_id is not None else get_current_tenant_id()
        if value is None:
            from bisheng.common.services.config_service import settings

            # The deployment's single-tenant mode is authoritative, unlike missing request identity.
            if settings.multi_tenant.enabled is False:
                value = 1
        return TelemetryReadScope(value).tenant_id

    @classmethod
    def _get_cached_user_context(cls, user_id: int, tenant_id: int | None = None) -> UserContext | None:
        key = (cls._resolve_tenant(tenant_id), user_id)
        with cls._user_context_cache_lock:
            entry = cls._user_context_cache.get(key)
            if entry is None:
                return None
            if entry[0] < time.monotonic():
                cls._user_context_cache.pop(key, None)
                return None
            return cls._validate_context(entry[1], key[0], user_id)

    @classmethod
    def _store_cached_user_context(cls, user_id: int, user_context: UserContext, tenant_id: int | None = None):
        tenant_id = cls._resolve_tenant(tenant_id if tenant_id is not None else user_context.tenant_id)
        cls._validate_context(user_context, tenant_id, user_id)
        with cls._user_context_cache_lock:
            cls._user_context_cache[(tenant_id, user_id)] = (
                time.monotonic() + cls._USER_CONTEXT_TTL_SECONDS,
                user_context,
            )

    @staticmethod
    def _validate_context(context: UserContext, tenant_id: int, user_id: int) -> UserContext:
        if type(user_id) is not int or user_id <= 0 or context.tenant_id != tenant_id or context.user_id != user_id:
            raise UsageScopeDeniedError()
        return context

    @classmethod
    async def _init_user_context(cls, user_id: int, tenant_id: int | None = None) -> UserContext:
        tenant_id = cls._resolve_tenant(tenant_id)
        cached = cls._get_cached_user_context(user_id, tenant_id)
        if cached is not None:
            return cached
        if cls._context_provider is None:
            raise RuntimeError("Telemetry context provider is not registered")
        context = cls._validate_context(await cls._context_provider.load(tenant_id, user_id), tenant_id, user_id)
        cls._store_cached_user_context(user_id, context, tenant_id)
        return context

    @classmethod
    def _init_user_context_sync(cls, user_id: int, tenant_id: int | None = None) -> UserContext:
        tenant_id = cls._resolve_tenant(tenant_id)
        cached = cls._get_cached_user_context(user_id, tenant_id)
        if cached is not None:
            return cached
        if cls._context_provider is None:
            raise RuntimeError("Telemetry context provider is not registered")
        context = cls._validate_context(cls._context_provider.load_sync(tenant_id, user_id), tenant_id, user_id)
        cls._store_cached_user_context(user_id, context, tenant_id)
        return context

    def __init__(self):
        self._es_client: AsyncElasticsearch | None = None
        self._es_client_sync: Elasticsearch | None = None
        self.thread_pool = ThreadPoolExecutor(max_workers=10)
        self._semaphore = asyncio.Semaphore(10)
        self._pending_tasks: set[asyncio.Task] = set()

    @property
    def index_name(self) -> str:
        return self._index_name

    @staticmethod
    def _validate_mapping(response, *, allow_missing: bool = False) -> None:
        response = getattr(response, "body", response)
        if not response:
            raise RuntimeError("Telemetry mapping is unavailable")
        for info in response.values():
            mapping = info.get("mappings", {})
            user = mapping.get("properties", {}).get("user_context", {})
            tenant = user.get("properties", {}).get("tenant_id")
            if (
                mapping.get("enabled") is False
                or user.get("type") not in (None, "object")
                or user.get("enabled") is False
            ):
                raise RuntimeError("Telemetry tenant field is not indexed")
            if tenant is None:
                dynamic = user.get("dynamic", mapping.get("dynamic", True))
                if not allow_missing or dynamic in (False, "false"):
                    raise RuntimeError("Unmapped tenant cannot be safely classified as legacy")
            elif tenant.get("type") != "long" or tenant.get("index") is False or "null_value" in tenant:
                raise RuntimeError("Telemetry tenant field is not indexed")

    async def _ensure_index(self):
        if self._es_client is None:
            self._es_client = await get_statistics_es_connection()
        if self._index_initialized:
            return
        if not await self._es_client.indices.exists(index=self.index_name):
            try:
                await self._es_client.indices.create(index=self.index_name, body=INDEX_MAPPING)
            except es_exceptions.RequestError as error:
                if "resource_already_exists_exception" not in str(error):
                    raise
        self._validate_mapping(await self._es_client.indices.get_mapping(index=self.index_name), allow_missing=True)
        await self._es_client.indices.put_mapping(index=self.index_name, body=TENANT_MAPPING)
        self._validate_mapping(await self._es_client.indices.get_mapping(index=self.index_name))
        self._index_initialized = True

    def _ensure_index_sync(self):
        if self._es_client_sync is None:
            self._es_client_sync = get_statistics_es_connection_sync()
        if self._index_initialized:
            return
        if not self._es_client_sync.indices.exists(index=self.index_name):
            try:
                self._es_client_sync.indices.create(index=self.index_name, body=INDEX_MAPPING)
            except es_exceptions.RequestError as error:
                if "resource_already_exists_exception" not in str(error):
                    raise
        self._validate_mapping(self._es_client_sync.indices.get_mapping(index=self.index_name), allow_missing=True)
        self._es_client_sync.indices.put_mapping(index=self.index_name, body=TENANT_MAPPING)
        self._validate_mapping(self._es_client_sync.indices.get_mapping(index=self.index_name))
        self._index_initialized = True

    @staticmethod
    def _event(user_context, event_type, trace_id, event_data, event_id, occurred_at_ms):
        options = {}
        if isinstance(event_data, ClientUsageEventData):
            if event_type != event_data.event_name:
                raise UsageScopeDeniedError()
            options["event_id"] = event_data.storage_id(user_context.tenant_id, user_context.user_id)
            options["timestamp"] = event_data.occurred_at_ms // 1000
        else:
            if event_id is not None:
                options["event_id"] = event_id
            if occurred_at_ms is not None:
                options["timestamp"] = occurred_at_ms // 1000
        return BaseTelemetryEvent(
            event_type=event_type, user_context=user_context, trace_id=trace_id, event_data=event_data, **options
        )

    @staticmethod
    def _duplicate(error: Exception) -> bool:
        return (
            getattr(error, "status_code", None) == 409 or getattr(getattr(error, "meta", None), "status", None) == 409
        )

    async def _record_event_task(
        self, user_id, event_type, trace_id, event_data=None, *, tenant_id=None, event_id=None, occurred_at_ms=None
    ):
        async with self._semaphore:
            try:
                context = await self._init_user_context(user_id, tenant_id)
                await self._ensure_index()
                event = self._event(context, event_type, trace_id, event_data, event_id, occurred_at_ms)
                if isinstance(event_data, ClientUsageEventData) or event_id is not None:
                    await self._es_client.create(
                        index=self.index_name, id=event.event_id, document=event.model_dump(mode="json")
                    )
                else:
                    await self._es_client.index(index=self.index_name, document=event.model_dump(mode="json"))
            except Exception as error:
                # This is optional, best-effort telemetry; no failure may block the business operation.
                if not self._duplicate(error):
                    logger.warning("Telemetry event dropped phase=async reason=%s", type(error).__name__)

    async def log_event(
        self,
        user_id: int,
        event_type: BaseTelemetryTypeEnum,
        trace_id: str | None,
        event_data: T_EventData = None,
        *,
        tenant_id=None,
        event_id=None,
        occurred_at_ms=None,
    ) -> bool:
        try:
            tenant_id = self._resolve_tenant(tenant_id)
            event_data = event_data.model_copy(deep=True) if event_data is not None else None
            task = asyncio.create_task(
                self._record_event_task(
                    user_id,
                    event_type,
                    trace_id,
                    event_data,
                    tenant_id=tenant_id,
                    event_id=event_id,
                    occurred_at_ms=occurred_at_ms,
                )
            )
            self._pending_tasks.add(task)
            task.add_done_callback(self._pending_tasks.discard)
            return True
        except Exception as error:
            # Scheduling statistics is optional and must not change the calling operation.
            logger.warning("Telemetry event dropped phase=schedule reason=%s", type(error).__name__)
            return False

    def _record_event_task_sync(
        self, user_id, event_type, trace_id, event_data=None, *, tenant_id=None, event_id=None, occurred_at_ms=None
    ):
        try:
            context = self._init_user_context_sync(user_id, tenant_id)
            self._ensure_index_sync()
            event = self._event(context, event_type, trace_id, event_data, event_id, occurred_at_ms)
            if isinstance(event_data, ClientUsageEventData) or event_id is not None:
                self._es_client_sync.create(
                    index=self.index_name, id=event.event_id, document=event.model_dump(mode="json")
                )
            else:
                self._es_client_sync.index(index=self.index_name, document=event.model_dump(mode="json"))
        except Exception as error:
            # Ordinary asynchronous telemetry is allowed to be lost; retain metadata-only diagnostics.
            if not self._duplicate(error):
                logger.warning("Telemetry event dropped phase=thread reason=%s", type(error).__name__)

    def log_event_sync(
        self,
        user_id: int,
        event_type: BaseTelemetryTypeEnum,
        trace_id: str | None,
        event_data: T_EventData = None,
        *,
        tenant_id=None,
        event_id=None,
        occurred_at_ms=None,
    ) -> bool:
        try:
            tenant_id = self._resolve_tenant(tenant_id)
            event_data = event_data.model_copy(deep=True) if event_data is not None else None
            context = contextvars.copy_context()
            self.thread_pool.submit(
                context.run,
                self._record_event_task_sync,
                user_id,
                event_type,
                trace_id,
                event_data,
                tenant_id=tenant_id,
                event_id=event_id,
                occurred_at_ms=occurred_at_ms,
            )
            return True
        except Exception as error:
            # Thread scheduling failures are diagnostics, not business failures.
            logger.warning("Telemetry event dropped phase=schedule_thread reason=%s", type(error).__name__)
            return False


telemetry_service = BaseTelemetryService()
