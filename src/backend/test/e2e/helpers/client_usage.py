"""Feature-only isolated transport and identity boundaries for usage API E2E.

No network calls are possible: actual sync/async Elasticsearch clients terminate
in the nodes below. DSL clauses are evaluated as storage predicates; unsupported
clauses fail loudly. The real application owns tenant predicates, normalization,
bulk helpers, partition replacement, metrics and presentation.
"""

import asyncio
import json
from contextlib import asynccontextmanager, contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

import httpx
from elastic_transport import ApiResponseMeta, BaseAsyncNode, BaseNode, HttpHeaders
from elastic_transport._node._base import NodeApiResponse
from elasticsearch import AsyncElasticsearch, Elasticsearch
from fastapi import FastAPI, Request
from sqlalchemy import create_engine
from sqlmodel import Session, delete, select

from bisheng.common.errcode.dsh import DshInvalidAccessTokenError
from bisheng.common.schemas.telemetry.base_telemetry_schema import UserContext, UserDepartmentInfo
from bisheng.common.services.config_service import settings
from bisheng.common.services.telemetry.telemetry_service import BaseTelemetryService
from bisheng.core.context.tenant import bypass_tenant_filter, tenant_execution_scope
from bisheng.dsh.api.endpoints import usage_analytics, usage_telemetry
from bisheng.dsh.domain.models.model_call import DshModelCall
from bisheng.dsh.domain.services.access import DshPrincipal
from bisheng.telemetry.domain.mid_table.client_usage import USAGE_TABLE_NAMES
from bisheng.telemetry.domain.repositories.client_usage_raw import RAW_INDEX
from bisheng.telemetry.domain.services.client_usage_sync import ClientUsageSyncService
from test.e2e.helpers.api import assert_resp_200
from test.e2e.helpers.auth import auth_headers

PREFIX = "e2e-client-usage-"
START = datetime(2026, 11, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
MS = int(START.timestamp()) * 1000
ALL_METRICS = ["tokens", "active_submissions", "absolute_active_seconds", "relative_active_seconds"]
USAGE_INDICES = USAGE_TABLE_NAMES
QUERY_PATH = "/api/v1/dsh/usage-analytics/query"
INGEST_PATH = "/api/v1/dsh/telemetry/events"


def capture(*, at=MS, key="collector"):
    return {
        "event_type": "dsh_client_capture",
        "collector_instance_id": PREFIX + key,
        "observed_at_ms": at,
        "runtime": "web",
    }


def submission(key, *, at=MS + 60_000, query_text="e2e-client-usage-query", has_attachment=False):
    return {
        "event_type": "dsh_user_submission",
        "submission_id": PREFIX + key,
        "agent_session_id": PREFIX + key,
        "root_session_id": PREFIX + key,
        "accepted_at_ms": at,
        "query_text": query_text,
        "has_attachment": has_attachment,
    }


def span(key, root, start, end, *, kind="driver", agent=None, parent=None):
    return {
        "event_type": "dsh_agent_span",
        "span_id": PREFIX + key,
        "agent_session_id": PREFIX + (agent or root),
        "root_session_id": PREFIX + root,
        "parent_session_id": PREFIX + parent if parent else None,
        "span_type": kind,
        "boundary_kind": "closed",
        "started_at_ms": start,
        "ended_at_ms": end,
        "observed_at_ms": end,
        "turn": 1,
    }


def _values(document, path):
    if not path:
        return document if isinstance(document, list) else [document]
    if isinstance(document, list):
        return [value for item in document for value in _values(item, path)]
    if not isinstance(document, dict):
        return []
    first, *remaining = path
    return _values(document.get(first), remaining)


def _matches(document, clause):
    """Small explicit ES boundary implementation, shared by raw and business ES."""
    if "term" in clause:
        field, expected = next(iter(clause["term"].items()))
        return any(value is not None and str(value) == str(expected) for value in _values(document, field.split(".")))
    if "terms" in clause:
        field, expected = next(iter(clause["terms"].items()))
        return any(
            value is not None and str(value) in {str(item) for item in expected}
            for value in _values(document, field.split("."))
        )
    if "exists" in clause:
        return any(value is not None for value in _values(document, clause["exists"]["field"].split(".")))
    if "range" in clause:
        field, bounds = next(iter(clause["range"].items()))
        checks = {
            "gte": lambda a, b: a >= b,
            "gt": lambda a, b: a > b,
            "lte": lambda a, b: a <= b,
            "lt": lambda a, b: a < b,
        }
        return any(
            value is not None and all(checks[operator](value, limit) for operator, limit in bounds.items())
            for value in _values(document, field.split("."))
        )
    if "nested" in clause:
        one = clause["nested"]
        assert "." not in one["path"], "The feature only stores one nested department level"
        return any(_matches({one["path"]: [item]}, one["query"]) for item in document.get(one["path"], []))
    if "bool" in clause:
        one = clause["bool"]

        def clauses(key):
            value = one.get(key, [])
            return value if isinstance(value, list) else [value]

        minimum = one.get("minimum_should_match", 0 if one.get("filter") or one.get("must") else 1)
        return (
            all(_matches(document, item) for item in clauses("filter") + clauses("must"))
            and not any(_matches(document, item) for item in clauses("must_not"))
            and (not one.get("should") or sum(_matches(document, item) for item in clauses("should")) >= minimum)
        )
    raise AssertionError(f"Unsupported ES test-boundary clause: {clause}")


def _merge(target, incoming):
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = deepcopy(value)


def _source_fields(document, fields):
    """ES includes retain parent objects for dotted leaf selections."""
    selected = {}
    for key, value in document.items():
        children = [field[len(key) + 1 :] for field in fields if field.startswith(key + ".")]
        if key in fields:
            selected[key] = deepcopy(value)
        elif children and isinstance(value, dict):
            selected[key] = _source_fields(value, children)
    return selected


class UsageWire:
    """Private, fresh test namespace; no shared storage and no external handles."""

    def __init__(self):
        self.namespace = PREFIX
        self.documents = {}
        self.mappings = {}
        self.requests = []
        self.fail_creates = self.fail_bulk = False

    def cleanup(self):
        assert self.namespace == PREFIX
        # Both setup and teardown touch only this fixture-owned memory namespace.
        self.documents.clear()
        self.mappings.clear()
        self.requests.clear()

    def request(self, config, method, target, encoded):
        path = unquote(urlsplit(target).path)
        parts = path.strip("/").split("/")
        body = json.loads(encoded) if encoded and parts[-1] != "_bulk" else None
        self.requests.append((method, path, deepcopy(body)))
        status = 200
        result = {"acknowledged": True}
        if parts == ["_bulk"]:
            if self.fail_bulk:
                status, result = (
                    503,
                    {"error": {"type": "unavailable_shards_exception", "reason": PREFIX + "injected"}, "status": 503},
                )
            else:
                lines = iter(encoded.splitlines())
                items = []
                for line in lines:
                    operation, meta = next(iter(json.loads(line).items()))
                    identity = (meta["_index"], meta["_id"])
                    if operation == "delete":
                        self.documents.pop(identity, None)
                    else:
                        assert operation == "index"
                        self.documents[identity] = json.loads(next(lines))
                    items.append({operation: {"status": 200, "_index": identity[0], "_id": identity[1]}})
                result = {"errors": False, "items": items}
        elif method == "HEAD" and len(parts) == 1:
            status = 200 if parts[0] in self.mappings else 404
        elif method == "PUT" and len(parts) == 1:
            self.mappings[parts[0]] = deepcopy((body or {}).get("mappings", {}))
        elif parts[-1] == "_mapping":
            if method == "PUT":
                _merge(self.mappings.setdefault(parts[0], {}), body)
            else:
                assert method == "GET"
                result = {parts[0]: {"mappings": deepcopy(self.mappings[parts[0]])}}
        elif parts[-1] == "_refresh":
            result = {"_shards": {"failed": 0}}
        elif len(parts) == 3 and parts[1] in {"_create", "_doc"}:
            identity = parts[0], parts[2]
            if self.fail_creates:
                status, result = (
                    503,
                    {"error": {"type": "unavailable_shards_exception", "reason": PREFIX + "injected"}, "status": 503},
                )
            elif parts[1] == "_create" and identity in self.documents:
                status, result = (
                    409,
                    {
                        "error": {"type": "version_conflict_engine_exception", "reason": PREFIX + "duplicate"},
                        "status": 409,
                    },
                )
            else:
                self.documents[identity] = deepcopy(body)
                result = {"_id": parts[2], "result": "created"}
        elif parts[-1] == "_search":
            rows = []
            for (index, key), document in self.documents.items():
                if index == parts[0] and _matches(document, body["query"]):
                    sort = []
                    for order in body["sort"]:
                        field, direction = next(iter(order.items()))
                        assert direction == "asc"
                        sort.append(_values(document, field.split("."))[0])
                    rows.append({"_id": key, "_source": deepcopy(document), "sort": sort})
            rows.sort(key=lambda item: item["sort"])
            total = len(rows)
            after = body.get("search_after")
            rows = [item for item in rows if after is None or item["sort"] > after]
            selected = rows[: body["size"]]
            source = body.get("_source")
            for item in selected:
                if isinstance(source, list):
                    item["_source"] = _source_fields(item["_source"], source)
                elif isinstance(source, dict):
                    for key in source.get("excludes", []):
                        item["_source"].pop(key, None)
            result = {
                "timed_out": False,
                "_shards": {"total": 1, "successful": 1, "skipped": 0, "failed": 0},
                "hits": {"hits": selected},
            }
            if body.get("track_total_hits") is True:
                result["hits"]["total"] = {"value": total, "relation": "eq"}
        else:
            raise AssertionError(f"Unsupported isolated ES request: {method} {path}")
        headers = HttpHeaders({"content-type": "application/json", "x-elastic-product": "Elasticsearch"})
        return NodeApiResponse(ApiResponseMeta(status, "1.1", headers, 0.0, config), json.dumps(result).encode())


def _clients(wire):
    class SyncNode(BaseNode):
        def perform_request(self, method, target, body=None, headers=None, request_timeout=None):
            return wire.request(self.config, method, target, body)

        def close(self):
            return None

    class AsyncNode(BaseAsyncNode):
        async def perform_request(self, method, target, body=None, headers=None, request_timeout=None):
            return wire.request(self.config, method, target, body)

        async def close(self):
            return None

    address = "http://e2e-client-usage.invalid:9200"
    return (
        Elasticsearch(address, node_class=SyncNode, max_retries=0),
        AsyncElasticsearch(address, node_class=AsyncNode, max_retries=0),
    )


class UsageRedis:
    def __init__(self):
        self.values = {}

    def set(self, key, value, *, expiration):
        assert key.startswith("telemetry:client_usage:sync:") and expiration == 400 * 86_400
        self.values[key] = deepcopy(value)

    async def amget(self, keys):
        return [deepcopy(self.values[key]) for key in keys if key in self.values]


class UsageDirectory:
    def read(self, tenant_id):
        assert tenant_id in {1, 6}
        people = [(9, [])] if tenant_id == 1 else [(42, [11]), (43, [10]), (44, [10])]
        return {
            "members": [
                {
                    "user_id": str(user),
                    "user_name": PREFIX + str(user),
                    "department_ids": [str(department) for department in departments],
                }
                for user, departments in people
            ],
            "departments": [
                {"department_id": "10", "parent_id": None, "department_name": PREFIX + "parent"},
                {"department_id": "11", "parent_id": "10", "department_name": PREFIX + "child"},
            ],
        }

    async def aread(self, tenant_id):
        return self.read(tenant_id)

    def load_sync(self, tenant_id, user_id):
        member = next(item for item in self.read(tenant_id)["members"] if item["user_id"] == str(user_id))
        return UserContext(
            tenant_id=tenant_id,
            user_id=user_id,
            user_name=member["user_name"],
            user_department_infos=[
                UserDepartmentInfo(department_id=int(identifier), department_name=PREFIX + identifier)
                for identifier in member["department_ids"]
            ],
        )

    async def load(self, tenant_id, user_id):
        return self.load_sync(tenant_id, user_id)


class ClientUsageHarness:
    ingest_path = INGEST_PATH

    def __init__(self, engine, writer, raw_wire, business_wire, raw, business):
        self.engine, self.writer = engine, writer
        self.raw_wire, self.business_wire = raw_wire, business_wire
        self.raw, self.business = raw, business
        self.identities = {}
        self.client = None

    def token(self, *, tenant=6, user=None, role="admin"):
        user = user if user is not None else (9 if tenant == 1 else 42)
        token = f"{PREFIX}{tenant}-{user}-{role}"
        assert tenant in {1, 6} and user in {9, 42, 43, 44}
        assert role in {"admin", "tenant-admin", "member", "narrow-admin"}
        self.identities[token] = SimpleNamespace(
            tenant_id=tenant, user_id=user, role=role, is_admin=lambda: role in {"admin", "narrow-admin"}
        )
        return token

    def identity(self, request):
        # Explicit external identity boundary. These fixture cookies are not JWTs.
        token = request.cookies.get("access_token_cookie")
        if token not in self.identities:
            raise DshInvalidAccessTokenError()
        return self.identities[token]

    async def drain(self):
        while self.writer._pending_tasks:
            await asyncio.gather(*tuple(self.writer._pending_tasks))

    async def post_events(self, events, *, tenant=6, user=42):
        return await self.client.post(
            INGEST_PATH,
            json={"version": 1, "events": events},
            headers=auth_headers(self.token(tenant=tenant, user=user)),
        )

    async def ingest(self, events, **identity):
        response = await self.post_events(events, **identity)
        assert assert_resp_200(response) == {"accepted_count": len(events), "ingest_status": "queued"}
        assert response.headers["cache-control"] == "no-store"
        await self.drain()

    def query_body(self, **changes):
        return {
            "start_at": START.isoformat(),
            "end_at": (START + timedelta(days=1)).isoformat(),
            "metrics": ALL_METRICS,
            **changes,
        }

    async def query(self, *, tenant=6, user=None, **changes):
        response = await self.client.post(
            QUERY_PATH,
            json=self.query_body(**changes),
            headers=auth_headers(self.token(tenant=tenant, user=user)),
        )
        result = assert_resp_200(response)
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["status_message"] == "SUCCESS"
        return result

    def documents(self, index):
        wire = self.raw_wire if index == RAW_INDEX else self.business_wire
        return [deepcopy(document) for (stored_index, key), document in wire.documents.items() if index == stored_index]

    def document_ids(self, index):
        return {key for (stored_index, key) in self.business_wire.documents if index == stored_index}

    def add_call(
        self,
        *,
        key="call",
        tenant=6,
        user=42,
        at=MS + 60_000,
        incoming=1000,
        outgoing=200,
        read=600,
        write=100,
        status="FAILED",
    ):
        with bypass_tenant_filter(), Session(self.engine) as session:
            session.add(
                DshModelCall(
                    request_id=PREFIX + key,
                    tenant_id=tenant,
                    user_id=user,
                    model_id=8,
                    session_id=PREFIX + "login",  # Must never become a root conversation.
                    usage_month="2026-11",
                    policy_version=1,
                    event_version=1,
                    quota_epoch=1,
                    started_at=datetime.fromtimestamp(at / 1000, UTC).replace(tzinfo=None),
                    status=status,
                    usage_source="PROVIDER" if incoming is not None else None,
                    input_tokens=incoming,
                    output_tokens=outgoing,
                    total_tokens=incoming + outgoing if incoming is not None else None,
                    cache_read_tokens=read,
                    cache_creation_tokens=write,
                    billed_tokens=1777,
                )
            )
            session.commit()

    def billing_snapshot(self):
        with bypass_tenant_filter(), Session(self.engine) as session:
            return [
                (row.request_id, row.status, row.input_tokens, row.output_tokens, row.total_tokens, row.billed_tokens)
                for row in session.exec(select(DshModelCall)).all()
            ]

    def sync(self, *, tenant=6, start_date="2026-11-30", end_date="2026-12-01"):
        with tenant_execution_scope(tenant):
            service = ClientUsageSyncService()
            for method in (service.sync_model_calls, service.sync_client_activity, service.sync_active_intervals):
                method(tenant, start_date, end_date)

    def sync_model_calls(self):
        with tenant_execution_scope(6):
            ClientUsageSyncService().sync_model_calls(6, "2026-11-30", "2026-12-01")


@asynccontextmanager
async def isolated_usage(monkeypatch, tmp_path):
    from bisheng.dsh.domain.repositories import usage_export
    from bisheng.telemetry.application import ingest_client_usage
    from bisheng.telemetry.domain.mid_table import base as mid_base
    from bisheng.telemetry.domain.repositories import client_usage_raw, sync_results
    from bisheng.telemetry.domain.services import client_usage_sync
    from bisheng.telemetry_search.application import usage_analytics as query_application
    from bisheng.telemetry_search.domain.repositories import usage_analytics as query_repository

    raw_wire, business_wire = UsageWire(), UsageWire()
    raw_wire.cleanup()
    business_wire.cleanup()
    raw, async_raw = _clients(raw_wire)
    business, async_business = _clients(business_wire)
    sqlite_path = tmp_path / (PREFIX + "source.sqlite")
    engine = create_engine(f"sqlite:///{sqlite_path}")
    DshModelCall.__table__.create(engine)
    directory, redis = UsageDirectory(), UsageRedis()
    writer = BaseTelemetryService()
    writer._es_client = async_raw
    harness = ClientUsageHarness(engine, writer, raw_wire, business_wire, raw, business)

    @contextmanager
    def sessions():
        with Session(engine) as session:
            yield session

    async def business_connection():
        return async_business

    async def redis_connection():
        return redis

    async def desktop_identity(request: Request):
        user = harness.identity(request)
        return DshPrincipal(tenant_id=str(user.tenant_id), user_id=str(user.user_id), session_id=PREFIX + "login")

    async def scoped_auth(request: Request):
        user = harness.identity(request)
        with tenant_execution_scope(user.tenant_id):
            yield user

    async def login_identity(cls, auth):
        return auth

    async def permission_identity(user):
        return SimpleNamespace(
            subject_type="user",
            data_scope="personal" if user.role == "narrow-admin" else usage_analytics.DATA_SCOPE_ALL,
        )

    monkeypatch.setattr(BaseTelemetryService, "_context_provider", directory)
    monkeypatch.setattr(BaseTelemetryService, "_user_context_cache", {})
    monkeypatch.setattr(ingest_client_usage, "telemetry_service", writer)
    monkeypatch.setattr(settings.client_usage_telemetry, "enabled", True)
    monkeypatch.setattr(settings.client_usage_telemetry, "start_date", START.date())
    monkeypatch.setattr(mid_base, "get_es_connection_sync", lambda: business)
    monkeypatch.setattr(client_usage_raw, "get_statistics_es_connection_sync", lambda: raw)
    monkeypatch.setattr(usage_export, "get_sync_db_session", sessions)
    monkeypatch.setattr(client_usage_sync, "statistics_directory_sync", directory.read)
    monkeypatch.setattr(query_application, "statistics_directory", directory.aread)
    monkeypatch.setattr(query_repository, "get_es_connection", business_connection)
    monkeypatch.setattr(sync_results, "get_redis_client_sync", lambda: redis)
    monkeypatch.setattr(sync_results, "get_redis_client", redis_connection)
    monkeypatch.setattr(usage_analytics.UserPayload, "get_login_user", classmethod(login_identity))
    monkeypatch.setattr(usage_analytics, "resolve_permission_actor", permission_identity)
    app = FastAPI()
    app.include_router(usage_telemetry.router, prefix="/api/v1")
    app.include_router(usage_analytics.router, prefix="/api/v1")
    app.dependency_overrides[usage_telemetry.desktop_principal] = desktop_identity
    app.dependency_overrides[usage_analytics.AuthJwt] = scoped_auth
    try:
        with bypass_tenant_filter(), Session(engine) as session:
            session.exec(delete(DshModelCall).where(DshModelCall.request_id.startswith(PREFIX)))
            session.commit()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://e2e-client-usage.invalid"
        ) as client:
            harness.client = client
            yield harness
    finally:
        await harness.drain()
        writer.thread_pool.shutdown(wait=True)
        await async_raw.close()
        await async_business.close()
        raw.close()
        business.close()
        raw_wire.cleanup()
        business_wire.cleanup()
        redis.values.clear()  # Fixture-private namespace, not an external flush.
        with bypass_tenant_filter(), Session(engine) as session:
            session.exec(delete(DshModelCall).where(DshModelCall.request_id.startswith(PREFIX)))
            session.commit()
        engine.dispose()
        assert sqlite_path.name.startswith(PREFIX)
        sqlite_path.unlink()
