from collections.abc import Mapping
from typing import Any

from elasticsearch import AsyncElasticsearch, Elasticsearch, helpers
from elasticsearch import exceptions as es_exceptions
from loguru import logger
from pydantic import BaseModel, Field

from bisheng.common.schemas.telemetry.base_telemetry_schema import UserContext
from bisheng.common.services import telemetry_service
from bisheng.core.search.elasticsearch.manager import (
    get_es_connection,
    get_es_connection_sync,
    get_statistics_es_connection_sync,
)

common_properties = {
    "tenant_id": {"type": "keyword"},
    "user_id": {"type": "keyword", "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}}},
    "user_name": {"type": "keyword", "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}}},
    "user_group_infos": {
        "type": "nested",
        "properties": {
            "user_group_id": {
                "type": "keyword",
                "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}},
            },
            "user_group_name": {
                "type": "keyword",
                "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}},
            },
        },
    },
    "user_role_infos": {
        "type": "nested",
        "properties": {
            "role_id": {"type": "keyword", "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}}},
            "role_name": {"type": "keyword", "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}}},
            "group_id": {"type": "keyword", "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}}},
        },
    },
    "user_department_infos": {
        "type": "nested",
        "properties": {
            "department_id": {
                "type": "keyword",
                "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}},
            },
            "department_name": {
                "type": "keyword",
                "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}},
            },
        },
    },
    "timestamp": {"type": "date", "format": "strict_date_optional_time||epoch_second"},
}
common_settings = {
    "analysis": {
        "tokenizer": {
            "single_char_tokenizer": {
                "type": "ngram",
                "min_gram": 1,
                "max_gram": 1,
                "token_chars": ["letter", "digit", "punctuation", "symbol"],
            }
        },
        "analyzer": {"single_char_analyzer": {"type": "custom", "tokenizer": "single_char_tokenizer"}},
    }
}


def tenant_mapping_updates(response) -> list[str]:
    """Validate existing indexed tenants without changing safe legacy types."""
    response = getattr(response, "body", response)
    if not isinstance(response, Mapping) or not response:
        raise ValueError("Cannot verify middle-table tenant mapping")
    missing = []
    for index, document in response.items():
        mapping = document.get("mappings", {})
        if mapping.get("enabled") is False:
            raise ValueError("Middle-table mapping is disabled")
        field = mapping.get("properties", {}).get("tenant_id")
        if field is None:
            if mapping.get("dynamic") in (False, "false"):
                raise ValueError("Unmapped tenant may be present in non-indexed legacy source")
            missing.append(index)
        elif (
            field.get("type") not in {"keyword", "long", "integer"}
            or field.get("index") is False
            or "null_value" in field
        ):
            raise ValueError("Middle-table tenant mapping is not safe for isolation")
    return missing


class BaseRecord(UserContext):
    timestamp: int
    es_id: str | None = Field(default=None)


class BaseMidTable(BaseModel):
    _index_name: str = ""
    _mappings: dict[str, Any] = {}
    _es_client: AsyncElasticsearch = None
    _es_client_sync: Elasticsearch = None
    _raw_es_client_sync: Elasticsearch = None

    @property
    def index_name(self) -> str:
        return self._index_name

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        self.ensure_index_exists_sync()

    async def ensure_index_exists(self) -> None:
        if not self._index_name:
            return None
        if not self._es_client:
            self._es_client = await get_es_connection()
        mappings = self._mappings | common_properties
        try:
            exists = await self._es_client.indices.exists(index=self._index_name)
            if not exists:
                # Incoming body Applications Mapping
                await self._es_client.indices.create(
                    index=self._index_name, body={"settings": common_settings, "mappings": {"properties": mappings}}
                )
        except es_exceptions.RequestError as e:
            # Ignore on concurrency creation "resource_already_exists_exception"
            if "resource_already_exists_exception" not in str(e):
                logger.error(f"Failed to create ES index: {e}")
                raise e
        missing = tenant_mapping_updates(await self._es_client.indices.get_mapping(index=self._index_name))
        for index in missing:
            await self._es_client.indices.put_mapping(
                index=index, body={"properties": {"tenant_id": common_properties["tenant_id"]}}
            )
        if missing and tenant_mapping_updates(await self._es_client.indices.get_mapping(index=self._index_name)):
            raise ValueError("Middle-table tenant mapping was not installed")
        return None

    def ensure_index_exists_sync(self) -> None:
        if not self._index_name:
            return None
        if not self._es_client_sync:
            self._es_client_sync = get_es_connection_sync()
        mappings = self._mappings | common_properties
        try:
            exists = self._es_client_sync.indices.exists(index=self._index_name)
            if not exists:
                # Incoming body Applications Mapping
                self._es_client_sync.indices.create(
                    index=self._index_name, body={"settings": common_settings, "mappings": {"properties": mappings}}
                )
        except es_exceptions.RequestError as e:
            # Ignore on concurrency creation "resource_already_exists_exception"
            if "resource_already_exists_exception" not in str(e):
                logger.error(f"Failed to create ES index: {e}")
                raise e
        missing = tenant_mapping_updates(self._es_client_sync.indices.get_mapping(index=self._index_name))
        for index in missing:
            self._es_client_sync.indices.put_mapping(
                index=index, body={"properties": {"tenant_id": common_properties["tenant_id"]}}
            )
        if missing and tenant_mapping_updates(self._es_client_sync.indices.get_mapping(index=self._index_name)):
            raise ValueError("Middle-table tenant mapping was not installed")
        return None

    def get_latest_record_time_sync(self) -> int | None:
        """Time to fetch the last record"""
        query = {"size": 1, "sort": [{"timestamp": {"order": "desc"}}], "_source": ["timestamp"]}
        response = self._es_client_sync.search(index=self._index_name, body=query)
        hits = response.get("hits", {}).get("hits", [])
        if hits:
            latest_time = hits[0]["_source"]["timestamp"]
            return latest_time
        return None

    def insert_records_sync(self, records: list[BaseRecord]) -> None:
        """Batch Insert Record"""
        actions = []
        for rec in records:
            if type(rec.tenant_id) is not int or rec.tenant_id <= 0:
                raise ValueError("New middle-table records require an explicit source tenant")
            action = {
                "_index": self._index_name,
                "_source": rec.model_dump(exclude={"es_id"}),
            }
            if rec.es_id is not None:
                action["_id"] = rec.es_id
            actions.append(action)
        helpers.bulk(self._es_client_sync, actions)

    def search_from_base_sync(self, **kwargs) -> list[dict[str, Any]]:
        """Synchronize search methods"""
        if self._raw_es_client_sync is None:
            self._raw_es_client_sync = get_statistics_es_connection_sync()
        response = self._raw_es_client_sync.search(index=telemetry_service.index_name, **kwargs)
        return response.get("hits", {}).get("hits", [])
