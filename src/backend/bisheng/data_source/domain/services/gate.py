"""What a query needs from the platform: the permission check, the person, the connection."""

from __future__ import annotations

from ast import literal_eval
from collections.abc import Iterator
from urllib.parse import urlsplit

from bisheng.core.config.secret_crypto import decrypt_token
from bisheng.data_source.domain.models.data_source import DataSource
from bisheng.data_source.domain.services.identity import PersonFacts, QueryIdentity, load_person
from bisheng.data_source.domain.services.permission import RESOURCE_TYPE, USE_ACTION
from bisheng.data_source.infrastructure.connectors import ConnectionInfo, Connector, QueryResult

_DEFAULT_PORTS = {"mysql": 3306, "dm": 5236, "redis": 6379, "rediss": 6379, "http": 80, "https": 443}


def _endpoints(value) -> Iterator[tuple[str, int]]:
    """Every host and port inside a setting, whatever its shape (URL, cluster list, host/port pair)."""
    if isinstance(value, dict):
        if value.get("host") and value.get("port"):
            yield str(value["host"]), int(value["port"])
        for item in value.values():
            yield from _endpoints(item)
    elif isinstance(value, (list, tuple)):
        if len(value) == 2 and isinstance(value[0], str) and str(value[1]).isdigit():
            yield value[0], int(value[1])
        for item in value:
            yield from _endpoints(item)
    elif isinstance(value, str) and value.startswith("("):
        yield from _endpoints(literal_eval(value))  # A sentinel host written as "('10.0.0.1', 26379)".
    elif isinstance(value, str) and "://" in value:
        for part in value.split(","):
            url = urlsplit(part if "://" in part else f"{value.partition('://')[0]}://{part}")
            port = url.port or _DEFAULT_PORTS.get(url.scheme.partition("+")[0])
            if url.hostname and port:
                yield url.hostname, port


def platform_addresses() -> list[tuple[str, int]]:
    """The platform's own stores. A data source must not reach them (design §6.3)."""
    from bisheng.common.services.config_service import settings

    minio = settings.object_storage.minio
    return list(
        dict.fromkeys(
            _endpoints(
                [
                    settings.database_url,
                    settings.redis_url,
                    settings.celery_redis_url,
                    settings.vector_stores.milvus.connection_args,
                    settings.vector_stores.elasticsearch.elasticsearch_url,
                    settings.openfga.api_url,
                    f"http://{minio.endpoint}" if minio.endpoint else None,
                ]
            )
        )
    )


def connector_for(source: DataSource, password: str | None = None) -> Connector:
    return Connector(
        ConnectionInfo(
            source.db_type,
            source.host,
            source.port,
            source.database_name,
            source.username,
            decrypt_token(source.password_encrypted) if password is None else password,
            source.schema_name or "",
        ),
        blocked=platform_addresses(),
        timeout=source.timeout_seconds or 30,
    )


class PlatformGate:
    def __init__(self, row_limit: int | None = None):
        self.row_limit = row_limit

    async def can_use(self, user_id: int, source: DataSource, identity: QueryIdentity) -> bool:
        from bisheng.knowledge.domain.services.space_flow_retrieval import (
            abuild_scoped_login_user,
            knowledge_permission_scope,
        )
        from bisheng.permission.application.business_authorization import check_business_action

        # As the creator, the caller's own (possibly narrowed) permissions must not take part.
        with knowledge_permission_scope("shared" if identity == "creator" else "personal"):
            login_user = await abuild_scoped_login_user(user_id, source.tenant_id)
            return login_user is not None and await check_business_action(
                login_user, resource_type=RESOURCE_TYPE, resource_id=source.id, action=USE_ACTION
            )

    async def load_person(self, user_id: int) -> PersonFacts | None:
        return await load_person(user_id)

    def run(self, source: DataSource, sql: str) -> QueryResult:
        return connector_for(source).run(sql, min(source.max_rows, self.row_limit or source.max_rows))
