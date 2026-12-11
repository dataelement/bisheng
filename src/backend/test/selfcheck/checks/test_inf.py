"""INF checks: infrastructure and deployment (F001 T014; AC-23, AC-24, AC-39).

Each check is called directly with a fake context. Databases, Redis, MinIO, Milvus, ES,
Celery inspect/broadcast and HTTP are replaced at the module seams; nothing leaves the process.
"""

import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet

from bisheng.selfcheck.domain import checklist, registry
from bisheng.selfcheck.domain.checks.inf import entry, runtime, storage
from bisheng.selfcheck.domain.services import cleanup as cleanup_mod
from bisheng.worker import selfcheck as worker_selfcheck

RUN_NO = "20261210120000ab12"
SECRET = "s3cr3t-pass"


@pytest.fixture
def ctx():
    cleanups = []
    return SimpleNamespace(
        run_id=7,
        run_no=RUN_NO,
        quick=False,
        prefix=f"selfcheck_{RUN_NO}",
        bot=None,
        cleanups=cleanups,
        register_cleanup=lambda kind, ref, fn: cleanups.append((kind, ref, fn)),
    )


def _minio_conf(**kw):
    base = {
        "public_bucket": "bisheng",
        "tmp_bucket": "tmp-dir",
        "endpoint": "minio:9000",
        "sharepoint": "minio:9000",
        "secure": False,
        "cert_check": False,
    }
    return SimpleNamespace(**{**base, **kw})


def _settings(**kw):
    base = {
        "database_url": "mysql+pymysql://root:" + SECRET + "@mysql:3306/bisheng",
        "celery_redis_url": "redis://redis:6379/2",
        "telemetry_elasticsearch": SimpleNamespace(elasticsearch_url=""),
        "openfga": SimpleNamespace(enabled=True),
        "knowledge_file_worker": SimpleNamespace(ocr_queue_enabled=False, ocr_queue="ocr_celery"),
        "app_runtime": SimpleNamespace(enabled=False),
        "platform_auth": SimpleNamespace(public_origin=None),
        "cookie_conf": SimpleNamespace(secure=False, domain=None, samesite=None),
        "get_minio_conf": lambda: _minio_conf(),
    }
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def settings(monkeypatch):
    fake = _settings()
    for mod in (storage, runtime, entry):
        monkeypatch.setattr(mod, "settings", fake)
    return fake


def _async(value):
    async def fn(*args, **kwargs):
        return value

    return fn


def _status(outcome):
    return "pass" if outcome is None else outcome.status


# ---- registry ------------------------------------------------------------------------


def test_every_probe_and_smoke_inf_item_is_registered_with_checklist_tier_level_group():
    registry.load_all()
    specs = {spec.id: spec for spec in registry.all_checks()}
    for item in checklist.items().values():
        if not item["id"].startswith("INF-"):
            continue
        if item["tier"] in ("probe", "smoke"):
            spec = specs[item["id"]]
            assert (spec.tier, spec.level, spec.group) == (item["tier"], item["level"], item["group"])
        elif item["tier"] in ("ops", "browser"):
            assert item["id"] not in specs, f"{item['id']} is {item['tier']} and must not register"


def test_inf_001_does_not_wait_on_the_sandbox_item():
    registry.load_all()
    needs = registry.get_check("INF-001").needs
    assert "INF-014" not in needs, "a sandbox-less deployment marks INF-014 disabled, which would disable INF-001"
    assert {"INF-004", "INF-009", "INF-011", "INF-012", "INF-013"} <= set(needs)


async def test_inf_001_passes_when_its_components_passed(ctx):
    assert await runtime.services_up(ctx) is None


# ---- credentials, MySQL, DM8, migrations, preset data -----------------------------------


async def test_inf_025_names_the_failing_component_without_driver_text(ctx, settings, monkeypatch):
    seen = []

    def probe(name):
        seen.append(name)
        if name == "milvus":
            raise RuntimeError(f"auth failed for root:{SECRET}@milvus")

    monkeypatch.setattr(storage, "_probe", probe)
    outcome = await storage.credentials_online(ctx)
    assert outcome.status == "fail" and "向量库（Milvus）" in outcome.reason and SECRET not in outcome.reason  # noqa: RUF001
    assert "telemetry_elasticsearch" not in seen

    settings.telemetry_elasticsearch.elasticsearch_url = "http://es2:9200"
    monkeypatch.setattr(storage, "_probe", lambda name: seen.append(name))
    assert await storage.credentials_online(ctx) is None
    assert "telemetry_elasticsearch" in seen


async def test_inf_004_passes_on_a_healthy_mysql(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(
        storage,
        "_mysql_vars",
        _async({"max_connections": "1000", "threads_connected": "40", "character_set_server": "utf8mb4"}),
    )
    assert await storage.mysql_ready(ctx) is None


async def test_inf_004_fails_on_low_limits_busy_pool_or_wrong_charset(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(
        storage,
        "_mysql_vars",
        _async({"max_connections": "500", "threads_connected": "450", "character_set_server": "latin1"}),
    )
    outcome = await storage.mysql_ready(ctx)
    assert outcome.status == "fail"
    assert "max_connections=500" in outcome.reason and "80%" in outcome.reason and "utf8mb4" in outcome.reason


async def test_inf_004_only_notes_a_low_connection_limit(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(
        storage,
        "_mysql_vars",
        _async({"max_connections": "500", "threads_connected": "40", "character_set_server": "utf8mb4"}),
    )
    outcome = await storage.mysql_ready(ctx)
    assert outcome.status == "pass"
    assert outcome.reason.startswith("注意：")  # noqa: RUF001 - admin-facing full-width colon
    assert "max_connections=500" in outcome.reason and "1000" in outcome.reason


async def test_inf_004_fails_when_the_database_is_unreachable(ctx, settings, monkeypatch):
    def probe(name):
        raise ConnectionError(f"mysql://root:{SECRET}@mysql refused")

    monkeypatch.setattr(storage, "_probe", probe)
    outcome = await storage.mysql_ready(ctx)
    assert outcome.status == "fail" and "database_url" in outcome.reason and SECRET not in outcome.reason


async def test_inf_004_on_dm8_only_connects(ctx, settings, monkeypatch):
    settings.database_url = "dm+dmPython://SYSDBA:x@dm:5236"
    monkeypatch.setattr(storage, "_probe", lambda name: None)

    async def no_mysql_vars():
        raise AssertionError("SHOW VARIABLES is MySQL only")

    monkeypatch.setattr(storage, "_mysql_vars", no_mysql_vars)
    assert await storage.mysql_ready(ctx) is None


async def test_inf_020_is_disabled_without_dm8_and_connects_with_it(ctx, settings, monkeypatch):
    assert (await storage.dm8_ready(ctx)).status == "disabled"
    settings.database_url = "dm+dmPython://SYSDBA:x@dm:5236"
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    assert await storage.dm8_ready(ctx) is None

    def probe(name):
        raise ConnectionError("down")

    monkeypatch.setattr(storage, "_probe", probe)
    assert (await storage.dm8_ready(ctx)).status == "fail"


def _migrations(monkeypatch, heads, versions, bootstrap="completed"):
    monkeypatch.setattr(storage, "_alembic_heads", lambda: heads)
    monkeypatch.setattr(storage, "_sql", _async([(v,) for v in versions]))
    monkeypatch.setattr(storage, "_bootstrap_state", _async(bootstrap))


async def test_inf_003_passes_when_the_database_is_at_the_single_head(ctx, settings, monkeypatch):
    _migrations(monkeypatch, ["abc123"], ["abc123"])
    assert await storage.migrations_at_head(ctx) is None
    _migrations(monkeypatch, ["abc123"], ["abc123"], bootstrap=None)  # upgraded installs have no bootstrap row
    assert await storage.migrations_at_head(ctx) is None


async def test_inf_003_fails_behind_head_on_split_heads_or_unfinished_install(ctx, settings, monkeypatch):
    _migrations(monkeypatch, ["abc123"], ["old999"])
    outcome = await storage.migrations_at_head(ctx)
    assert outcome.status == "fail" and "old999" in outcome.reason and "abc123" in outcome.reason
    _migrations(monkeypatch, ["a", "b"], ["a"])
    assert (await storage.migrations_at_head(ctx)).status == "fail"
    _migrations(monkeypatch, ["abc123"], ["abc123"], bootstrap="pending")
    assert "pending" in (await storage.migrations_at_head(ctx)).reason


def test_inf_003_reads_the_shipped_migration_scripts():
    heads = storage._alembic_heads()
    assert len(heads) == 1, f"the image must ship one alembic head, got {heads}"


class FakeRedis:
    def __init__(self, ttl=-2):
        self.ttl = ttl
        self.store = {}

    async def attl(self, key):
        return self.ttl

    async def aset(self, key, value, expiration=None):
        self.store[key] = value

    async def adelete(self, key):
        self.store.pop(key, None)


PRESET = {"角色": 2, "租户": 1, "应用模板": 5, "预置工具": 30, "预置工具分类": 18, "系统配置": 1}


async def test_inf_023_passes_with_complete_preset_data(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_preset_counts", _async(dict(PRESET)))
    monkeypatch.setattr(storage, "get_redis_client", _async(FakeRedis()))
    monkeypatch.setattr(storage, "_bootstrap_state", _async("completed"))
    assert await storage.preset_data(ctx) is None


async def test_inf_023_fails_on_missing_rows_or_a_stuck_init_lock(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_preset_counts", _async({**PRESET, "应用模板": 0, "角色": 1}))
    monkeypatch.setattr(storage, "get_redis_client", _async(FakeRedis(ttl=100)))
    monkeypatch.setattr(storage, "_bootstrap_state", _async(None))
    outcome = await storage.preset_data(ctx)
    assert outcome.status == "fail"
    assert "应用模板" in outcome.reason and "角色" in outcome.reason and "init_default_data" in outcome.reason


async def test_inf_002_reads_the_system_config(ctx, settings):
    settings.aget_all_config = _async({"knowledges": {}})
    assert await storage.api_serves_config(ctx) is None

    async def broken():
        raise RuntimeError("initdb_config not found")

    settings.aget_all_config = broken
    assert (await storage.api_serves_config(ctx)).status == "fail"


def _keyring(tmp_path, mode):
    path = tmp_path / "keyring.json"
    path.write_text(json.dumps({"version": 1, "keys": [Fernet.generate_key().decode()]}))
    path.chmod(mode)
    return str(path)


async def test_inf_026_passes_with_a_private_keyring(ctx, tmp_path, monkeypatch):
    monkeypatch.setenv("BS_SECRET_KEYS_FILE", _keyring(tmp_path, 0o600))
    assert await storage.keyring_mounted(ctx) is None


async def test_inf_026_fails_without_keyring_or_with_open_permissions(ctx, tmp_path, monkeypatch):
    monkeypatch.delenv("BS_SECRET_KEYS_FILE", raising=False)
    assert "BS_SECRET_KEYS_FILE" in (await storage.keyring_mounted(ctx)).reason
    monkeypatch.setenv("BS_SECRET_KEYS_FILE", _keyring(tmp_path, 0o644))
    assert (await storage.keyring_mounted(ctx)).status == "fail"


# ---- Redis ---------------------------------------------------------------------------


def _redis_info(version="7.2.4", used=100, maxmemory=0):
    return {"redis_version": version, "used_memory": used, "maxmemory": maxmemory}


async def test_inf_005_passes_on_redis_7_with_memory_headroom(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    infos = [("redis_url", _redis_info()), ("celery_redis_url", _redis_info(used=10, maxmemory=100))]
    monkeypatch.setattr(storage, "_redis_infos", lambda: infos)
    assert await storage.redis_ready(ctx) is None


async def test_inf_005_fails_on_old_version_full_memory_or_bad_password(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    infos = [("redis_url", _redis_info(version="6.2.6")), ("celery_redis_url", _redis_info(used=90, maxmemory=100))]
    monkeypatch.setattr(storage, "_redis_infos", lambda: infos)
    outcome = await storage.redis_ready(ctx)
    assert outcome.status == "fail" and "6.2.6" in outcome.reason and "celery_redis_url" in outcome.reason

    def probe(name):
        raise ConnectionError("NOAUTH")

    monkeypatch.setattr(storage, "_probe", probe)
    assert "redis_url" in (await storage.redis_ready(ctx)).reason


async def test_inf_031_checks_only_the_version(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_redis_infos", lambda: [("redis_url", _redis_info(maxmemory=1, used=5))])
    assert await storage.redis_version(ctx) is None
    monkeypatch.setattr(storage, "_redis_infos", lambda: [("celery_redis_url", _redis_info(version="6.0.9"))])
    assert (await storage.redis_version(ctx)).status == "fail"


# ---- MinIO ---------------------------------------------------------------------------


async def test_inf_006_passes_when_buckets_policy_and_lifecycle_are_in_place(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "_minio_state", lambda: {"missing": [], "policy_ok": True, "lifecycle_ok": True})
    assert await storage.minio_buckets(ctx) is None


async def test_inf_006_fails_on_missing_bucket_policy_or_lifecycle(ctx, settings, monkeypatch):
    state = {"missing": ["tmp-dir"], "policy_ok": False, "lifecycle_ok": False}
    monkeypatch.setattr(storage, "_minio_state", lambda: state)
    outcome = await storage.minio_buckets(ctx)
    assert outcome.status == "fail"
    assert "tmp-dir" in outcome.reason and "knowledge/images" in outcome.reason and "7 天" in outcome.reason


def test_inf_006_recognizes_the_policy_the_backend_installs():
    policy = {
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"AWS": ["*"]},
                "Action": ["s3:GetObject"],
                "Resource": ["arn:aws:s3:::bisheng/knowledge/images/*", "arn:aws:s3:::bisheng/tmp/images/*"],
            }
        ]
    }
    assert storage._anonymous_images(policy, "bisheng")
    assert not storage._anonymous_images(policy, "other")
    assert not storage._anonymous_images({"Statement": []}, "bisheng")


async def test_inf_044_asks_the_real_bucket_gate(ctx, settings, monkeypatch):
    from bisheng.api.v1 import storage as storage_api

    monkeypatch.setattr(storage_api, "settings", settings)
    assert await storage.object_bucket_gate(ctx) is None
    monkeypatch.setattr(storage_api, "settings", _settings(get_minio_conf=lambda: _minio_conf(tmp_bucket="tmp")))
    outcome = await storage.object_bucket_gate(ctx)
    assert outcome.status == "fail" and "tmp-dir" in outcome.reason


class FakeStorage:
    def __init__(self, link="/object/bisheng/x?X-Amz-Signature=1"):
        self.objects = {}
        self.link = link
        self.share_minio_client = None

    async def put_object(self, *, object_name, file, content_type="", bucket_name=None):
        self.objects[object_name] = file

    async def get_object(self, bucket_name=None, object_name=None):
        return self.objects.get(object_name)

    async def get_share_link(self, object_name, bucket=None, clear_host=True, expire_days=7):
        return self.link

    async def remove_object(self, bucket_name=None, object_name=None):
        self.objects.pop(object_name, None)

    async def object_exists(self, bucket_name=None, object_name=None):
        return object_name in self.objects


async def test_inf_040_uploads_reads_links_and_deletes_under_the_run_prefix(ctx, settings, monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr(storage, "get_minio_storage", _async(fake))
    monkeypatch.setattr(storage.browser_probe, "get_minio_storage", _async(fake))
    assert await storage.object_roundtrip(ctx) is None
    assert fake.objects == {}
    ((kind, ref, fn),) = ctx.cleanups
    assert kind == "minio_object" and ref.startswith(f"{ctx.prefix}/")
    assert await fn() is None, "the cleanup is safe to run after the check already deleted the object"


async def test_inf_040_fails_with_the_step_when_the_link_is_not_an_object_path(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "get_minio_storage", _async(FakeStorage(link="http://minio:9000/bisheng/x")))
    outcome = await storage.object_roundtrip(ctx)
    assert outcome.status == "fail" and outcome.failed_step == "生成下载链接"
    assert len(ctx.cleanups) == 1, "the object left behind is still cleaned up"


async def test_inf_024_passes_and_names_the_host_header_when_sharepoint_differs(ctx, settings, monkeypatch):
    settings.get_minio_conf = lambda: _minio_conf(sharepoint="10.0.0.5:9000")
    monkeypatch.setattr(storage, "get_minio_storage", _async(FakeStorage()))
    monkeypatch.setattr(storage, "_fetch_as_sharepoint", lambda s, name: httpx.Response(200))
    outcome = await storage.sharepoint_signature(ctx)
    assert outcome.status == "pass" and "proxy_set_header Host 10.0.0.5:9000" in outcome.reason


async def test_inf_024_fails_when_the_signed_link_is_rejected(ctx, settings, monkeypatch):
    monkeypatch.setattr(storage, "get_minio_storage", _async(FakeStorage()))
    monkeypatch.setattr(storage, "_fetch_as_sharepoint", lambda s, name: httpx.Response(403))
    outcome = await storage.sharepoint_signature(ctx)
    assert outcome.status == "fail" and "403" in outcome.reason


# ---- Milvus / Elasticsearch ------------------------------------------------------------------


class FakeMilvus:
    def __init__(self, hits=1, collections=()):
        self.collections = set(collections)
        self.hits = hits
        self.calls = []

    def create_collection(self, name, dimension, **kw):
        self.calls.append("create")
        self.collections.add(name)

    def insert(self, name, rows):
        self.calls.append("insert")

    def load_collection(self, name):
        self.calls.append("load")

    def search(self, name, data, limit):
        self.calls.append("search")
        return [[{"id": 1}] * self.hits]

    def has_collection(self, name):
        return name in self.collections

    def drop_collection(self, name):
        self.calls.append("drop")
        self.collections.discard(name)

    def list_collections(self):
        return sorted(self.collections)

    def close(self):
        pass


async def test_inf_007_creates_writes_searches_and_drops_a_run_collection(ctx, settings, monkeypatch):
    fake = FakeMilvus()
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(storage.credential_checks, "milvus_client", lambda s: fake)
    assert await storage.milvus_roundtrip(ctx) is None
    assert fake.calls == ["create", "insert", "load", "search", "drop"] and not fake.collections
    assert ctx.cleanups[0][:2] == ("milvus_collection", ctx.prefix)


async def test_inf_007_fails_at_the_search_step_and_cleanup_drops_the_collection(ctx, settings, monkeypatch):
    fake = FakeMilvus(hits=0)
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(storage.credential_checks, "milvus_client", lambda s: fake)
    outcome = await storage.milvus_roundtrip(ctx)
    assert outcome.status == "fail" and outcome.failed_step == "检索"
    await ctx.cleanups[0][2]()
    assert not fake.collections


async def test_milvus_sweeper_drops_only_collections_of_finished_runs(settings, monkeypatch):
    old = "selfcheck_20261201000000ab01"
    fake = FakeMilvus(collections=[old, f"selfcheck_{RUN_NO}", "knowledge_1", "selfcheck_demo"])
    monkeypatch.setattr(storage.credential_checks, "milvus_client", lambda s: fake)
    monkeypatch.setattr(storage, "running_prefixes", _async({f"selfcheck_{RUN_NO}"}))
    assert await storage._sweep_milvus() == []
    assert fake.collections == {f"selfcheck_{RUN_NO}", "knowledge_1", "selfcheck_demo"}


class FakeES:
    def __init__(self, status="green", blocked=False, disk="40", hits=1):
        self.status, self.blocked, self.disk, self.hits = status, blocked, disk, hits
        self.indices_created = []
        self.cluster = SimpleNamespace(health=lambda: {"status": self.status})
        self.cat = SimpleNamespace(allocation=lambda format: [{"node": "es01", "disk.percent": self.disk}])
        self.indices = SimpleNamespace(
            get_settings=lambda index, name: {
                "kb": {"settings": {"index": {"blocks": {"read_only_allow_delete": "true" if blocked else "false"}}}}
            },
            create=lambda index: self.indices_created.append(index),
            delete=lambda index, **kw: self.indices_created.remove(index) if index in self.indices_created else None,
        )

    def options(self, **kw):
        return self

    def index(self, index, document, refresh):
        assert refresh is True

    def search(self, index, query):
        return {"hits": {"hits": [{}] * self.hits}}

    def close(self):
        pass


async def test_inf_008_runs_the_index_roundtrip_on_a_healthy_cluster(ctx, settings, monkeypatch):
    fake = FakeES()
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(storage.credential_checks, "es_client", lambda conf: fake)
    settings.vector_stores = SimpleNamespace(elasticsearch=None)
    assert await storage.es_roundtrip(ctx) is None
    assert fake.indices_created == [] and ctx.cleanups[0][:2] == ("es_index", ctx.prefix)


@pytest.mark.parametrize(
    "es, text",
    [(FakeES(status="red"), "red"), (FakeES(blocked=True), "只读"), (FakeES(disk="91"), "91%")],
)
async def test_inf_008_fails_on_red_cluster_read_only_index_or_full_disk(ctx, settings, monkeypatch, es, text):
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(storage.credential_checks, "es_client", lambda conf: es)
    settings.vector_stores = SimpleNamespace(elasticsearch=None)
    outcome = await storage.es_roundtrip(ctx)
    assert outcome.status == "fail" and text in outcome.reason and outcome.failed_step == "健康检查"


async def test_inf_032_is_disabled_without_a_separate_telemetry_es(ctx, settings, monkeypatch):
    assert (await storage.telemetry_es(ctx)).status == "disabled"
    settings.telemetry_elasticsearch.elasticsearch_url = "http://es2:9200"
    monkeypatch.setattr(storage, "_probe", lambda name: None)
    monkeypatch.setattr(storage.credential_checks, "es_client", lambda conf: FakeES())
    assert await storage.telemetry_es(ctx) is None
    monkeypatch.setattr(storage.credential_checks, "es_client", lambda conf: FakeES(status="red"))
    assert (await storage.telemetry_es(ctx)).status == "fail"


# ---- OpenFGA -------------------------------------------------------------------------------


READY = {"ready": True, "store_id": "s1", "model_id": "m1", "migration_required": False, "error": None}


async def test_inf_009_passes_on_a_ready_runtime(ctx, settings, monkeypatch):
    monkeypatch.setattr(runtime, "_fga_state", _async((True, dict(READY))))
    assert await runtime.openfga_ready(ctx) is None


async def test_inf_009_fails_when_unhealthy_or_migration_is_required(ctx, settings, monkeypatch):
    monkeypatch.setattr(runtime, "_fga_state", _async((False, {**READY, "migration_required": True})))
    outcome = await runtime.openfga_ready(ctx)
    assert outcome.status == "fail" and "授权模型需要升级" in outcome.reason


async def test_inf_009_and_010_are_disabled_without_openfga(ctx, settings):
    settings.openfga.enabled = False
    assert (await runtime.openfga_ready(ctx)).status == "disabled"
    assert (await runtime.permission_heartbeats(ctx)).status == "disabled"


def _beat(role, instance, checksum="c1", ready=True):
    return SimpleNamespace(role=role, instance_id=instance, model_checksum=checksum, ready=ready)


async def test_inf_010_passes_with_all_three_process_kinds(ctx, settings, monkeypatch):
    from bisheng.core.openfga import runtime_heartbeat

    rows = (_beat("api", "a1"), _beat("api", "a2"), _beat("celery", "w1"), _beat("linsight", "l1"))
    monkeypatch.setattr(runtime_heartbeat, "list_runtime_heartbeats", _async(rows))
    outcome = await runtime.permission_heartbeats(ctx)
    assert outcome.status == "pass" and "a2" in outcome.reason, "multi-node: every instance is listed"


async def test_inf_010_fails_on_a_missing_kind_or_mixed_models(ctx, settings, monkeypatch):
    from bisheng.core.openfga import runtime_heartbeat

    rows = (_beat("api", "a1"), _beat("celery", "w1"), _beat("linsight", "l1", ready=False))
    monkeypatch.setattr(runtime_heartbeat, "list_runtime_heartbeats", _async(rows))
    assert "深度研究" in (await runtime.permission_heartbeats(ctx)).reason

    rows = (_beat("api", "a1"), _beat("celery", "w1", checksum="c2"), _beat("linsight", "l1"))
    monkeypatch.setattr(runtime_heartbeat, "list_runtime_heartbeats", _async(rows))
    assert "不一致" in (await runtime.permission_heartbeats(ctx)).reason


# ---- Celery workers, beat, queues -----------------------------------------------------------


QUEUES = ["knowledge_celery", "workflow_celery", "celery"]


def _active(*names, node="celery@w1"):
    return {node: [{"name": n} for n in names]}


async def test_inf_011_passes_when_every_queue_has_a_consumer(ctx, settings, monkeypatch):
    monkeypatch.setattr(runtime, "_required_queues", lambda: list(QUEUES))
    pongs = {"celery@w1": {"ok": "pong"}, "celery@w2": {"ok": "pong"}}
    queues = {**_active("celery", node="celery@w1"), **_active("knowledge_celery", "workflow_celery", node="celery@w2")}
    monkeypatch.setattr(runtime, "_inspect", lambda quick=False: (pongs, queues))
    outcome = await runtime.workers_online(ctx)
    assert outcome.status == "pass" and "通用任务(w2)" in outcome.reason and "celery@" not in outcome.reason


async def test_inf_011_fails_without_workers_or_with_an_unconsumed_queue(ctx, settings, monkeypatch):
    monkeypatch.setattr(runtime, "_required_queues", lambda: list(QUEUES))
    monkeypatch.setattr(runtime, "_inspect", lambda quick=False: ({}, {}))
    assert (await runtime.workers_online(ctx)).status == "fail"
    monkeypatch.setattr(runtime, "_inspect", lambda quick=False: ({"celery@w1": {}}, _active("celery")))
    outcome = await runtime.workers_online(ctx)
    assert outcome.status == "fail" and "knowledge_celery" in outcome.reason


async def test_inf_011_quick_mode_falls_back_to_a_full_wait_when_a_queue_is_missing(ctx, settings, monkeypatch):
    """The setup guide trusts the last node count; a node that joined since then is found by the full wait."""
    monkeypatch.setattr(runtime, "_required_queues", lambda: list(QUEUES))
    full = {**_active("celery", node="celery@w1"), **_active("knowledge_celery", "workflow_celery", node="celery@w2")}
    calls = []

    def inspect(quick=False):
        calls.append(quick)
        queues = _active("celery", node="celery@w1") if quick else full
        return {n: {"ok": "pong"} for n in queues}, queues

    monkeypatch.setattr(runtime, "_inspect", inspect)
    ctx.quick = True
    outcome = await runtime.workers_online(ctx)
    assert calls == [True, False] and outcome.status == "pass"


def test_inspect_quick_stops_after_the_known_node_count(monkeypatch):
    from bisheng.worker.main import bisheng_celery

    seen = {}

    class Inspect:
        def __init__(self, timeout, limit):
            seen["limit"] = limit

        def active_queues(self):
            return _active("celery")

    monkeypatch.setattr(bisheng_celery.control, "inspect", Inspect)
    monkeypatch.setattr(worker_selfcheck, "known_nodes", lambda: ["celery@w1"])
    monkeypatch.setattr(worker_selfcheck, "remember_nodes", lambda names: seen.setdefault("remembered", sorted(names)))
    runtime._inspect(quick=True)
    assert seen == {"limit": 1}, "a quick answer does not overwrite the full-broadcast node list"
    runtime._inspect()
    assert seen == {"limit": None, "remembered": ["celery@w1"]}


def test_inf_011_requires_routed_queues_too(monkeypatch):
    from bisheng.worker.main import bisheng_celery

    monkeypatch.setattr(bisheng_celery.conf, "task_routes", {"x.*": {"queue": "extra_q"}, "y.*": {}})
    assert runtime._required_queues() == [*QUEUES, "extra_q"]


async def test_inf_033_checks_the_ocr_queue_only_when_enabled(ctx, settings, monkeypatch):
    assert (await runtime.ocr_queue_consumer(ctx)).status == "disabled"
    settings.knowledge_file_worker.ocr_queue_enabled = True
    monkeypatch.setattr(runtime, "_inspect", lambda: ({"w": {}}, _active("celery")))
    assert (await runtime.ocr_queue_consumer(ctx)).status == "fail"
    monkeypatch.setattr(runtime, "_inspect", lambda: ({"w": {}}, _active("ocr_celery")))
    assert await runtime.ocr_queue_consumer(ctx) is None


def _beat_state(alive=True, multiple=False, age=5.0):
    hostnames = ["beat-a", "beat-b"] if multiple else ["beat-a"]
    return {"alive": alive, "age": age, "hostname": "beat-a", "multiple": multiple, "hostnames": hostnames}


async def test_inf_012_reads_the_beat_heartbeat(ctx, settings, monkeypatch):
    monkeypatch.setattr(worker_selfcheck, "read_beat_heartbeat", lambda: _beat_state())
    assert (await runtime.beat_alive(ctx)).status == "pass"
    monkeypatch.setattr(worker_selfcheck, "read_beat_heartbeat", lambda: _beat_state(alive=False, age=400))
    outcome = await runtime.beat_alive(ctx)
    assert outcome.status == "fail" and "400" in outcome.reason
    # Right after an upgrade or restart beat may not have written yet: tell the admin to wait and recheck.
    monkeypatch.setattr(worker_selfcheck, "read_beat_heartbeat", lambda: _beat_state(alive=False, age=None))
    outcome = await runtime.beat_alive(ctx)
    assert outcome.status == "fail"
    assert "还没有上报过心跳" in outcome.reason and "等 1 分钟后重新检查" in outcome.reason


async def test_inf_012_does_not_name_a_host_when_beat_did_not_report_one(ctx, settings, monkeypatch):
    state = {"alive": True, "age": 5.0, "hostname": None, "multiple": False, "hostnames": []}
    monkeypatch.setattr(worker_selfcheck, "read_beat_heartbeat", lambda: state)
    outcome = await runtime.beat_alive(ctx)
    assert outcome.status == "pass" and outcome.node is None and "None" not in outcome.reason


async def test_inf_022_fails_when_two_beats_write_the_heartbeat(ctx, settings, monkeypatch):
    monkeypatch.setattr(worker_selfcheck, "read_beat_heartbeat", lambda: _beat_state())
    assert await runtime.single_beat(ctx) is None
    monkeypatch.setattr(worker_selfcheck, "read_beat_heartbeat", lambda: _beat_state(multiple=True))
    outcome = await runtime.single_beat(ctx)
    assert outcome.status == "fail" and "beat-b" in outcome.reason and outcome.node == "beat-a,beat-b"


def _lengths(monkeypatch, *samples):
    it = iter(samples)
    monkeypatch.setattr(runtime, "_queue_lengths", lambda queues: next(it))
    monkeypatch.setattr(runtime, "_required_queues", lambda: ["celery", "knowledge_celery"])
    monkeypatch.setattr(runtime, "BACKLOG_GAP", 0)


async def test_inf_041_passes_on_drained_or_shrinking_queues(ctx, settings, monkeypatch):
    _lengths(
        monkeypatch,
        {"celery": 0, "knowledge_celery": 9},
        {"celery": 0, "knowledge_celery": 4},
        {"celery": 0, "knowledge_celery": 0},
    )
    assert await runtime.queues_drain(ctx) is None


async def test_inf_041_fails_on_a_steadily_growing_queue(ctx, settings, monkeypatch):
    _lengths(
        monkeypatch,
        {"celery": 1, "knowledge_celery": 0},
        {"celery": 5, "knowledge_celery": 0},
        {"celery": 9, "knowledge_celery": 0},
    )
    outcome = await runtime.queues_drain(ctx)
    assert outcome.status == "fail" and "通用任务（队列 celery，排队数 1 → 5 → 9）" in outcome.reason  # noqa: RUF001


# ---- Linsight ----------------------------------------------------------------------------------


def _linsight(monkeypatch, nodes, sizes):
    node_samples = iter(nodes)
    size_samples = iter(sizes)
    monkeypatch.setattr(runtime, "_linsight_nodes", lambda: _async(next(node_samples))())
    monkeypatch.setattr(runtime, "_linsight_queue_size", lambda: _async(next(size_samples))())
    monkeypatch.setattr(runtime, "LINSIGHT_SAMPLE_GAP", 0)


async def test_inf_013_passes_with_a_live_heartbeat_and_a_steady_queue(ctx, settings, monkeypatch):
    key = "linsight:node:heartbeat:node-1"
    _linsight(monkeypatch, [[key], [key]], [2, 2, 1])
    outcome = await runtime.linsight_alive(ctx)
    assert outcome.status == "pass" and outcome.node == "node-1"


async def test_inf_013_skips_sampling_when_nothing_is_queued(ctx, settings, monkeypatch):
    key = "linsight:node:heartbeat:node-1"
    _linsight(monkeypatch, [[key]], [0])
    outcome = await runtime.linsight_alive(ctx)
    assert outcome.status == "pass" and outcome.node == "node-1"


async def test_inf_013_fails_without_heartbeat_or_with_a_growing_queue(ctx, settings, monkeypatch):
    _linsight(monkeypatch, [[], []], [0, 0, 0])
    assert "深度研究后台进程没有上报心跳" in (await runtime.linsight_alive(ctx)).reason
    key = "linsight:node:heartbeat:node-1"
    _linsight(monkeypatch, [[key], [key]], [1, 3, 6])
    assert "越来越多（1 → 3 → 6）" in (await runtime.linsight_alive(ctx)).reason  # noqa: RUF001


# ---- sandbox ------------------------------------------------------------------------------------


def _sandbox(monkeypatch, endpoints, results, interpreter="local"):
    from bisheng.tool.domain.services import sandbox_conf_service

    calls = []

    async def test(urls, token):
        calls.append((urls, token))
        return {"results": results}

    monkeypatch.setattr(
        sandbox_conf_service.SandboxConfService, "get", staticmethod(lambda: {"endpoints": endpoints, "token": ""})
    )
    monkeypatch.setattr(sandbox_conf_service.SandboxConfService, "test", staticmethod(test))
    monkeypatch.setattr(runtime, "_code_interpreter_type", _async(interpreter))
    return calls


async def test_inf_014_probes_the_saved_runners(ctx, settings, monkeypatch):
    calls = _sandbox(monkeypatch, ["http://runner:8080"], [{"url": "http://runner:8080", "status": "ok"}])
    assert await runtime.sandbox_ready(ctx) is None
    assert calls == [(["http://runner:8080"], "")]


async def test_inf_014_reports_rejected_tokens_and_unreachable_runners(ctx, settings, monkeypatch):
    results = [{"url": "http://r1", "status": "token_rejected"}, {"url": "http://r2", "status": "unreachable"}]
    _sandbox(monkeypatch, [], results)
    outcome = await runtime.sandbox_ready(ctx)
    assert outcome.status == "fail" and "r1 令牌不对" in outcome.reason and "r2 连不上" in outcome.reason


async def test_inf_014_is_disabled_without_runners_unless_code_runs_in_the_sandbox(ctx, settings, monkeypatch):
    _sandbox(monkeypatch, [], [])
    assert (await runtime.sandbox_ready(ctx)).status == "disabled"
    _sandbox(monkeypatch, [], [], interpreter="container")
    assert (await runtime.sandbox_ready(ctx)).status == "fail"


# ---- per-node probes (AC-39) ----------------------------------------------------------------------


def _broadcast(nodes):
    failed = sorted(n for n, r in nodes.items() if not r["ok"])
    return {"ok": bool(nodes) and not failed, "nodes": nodes, "failed_nodes": failed, "detail": ""}


async def test_inf_030_passes_when_every_worker_node_reaches_the_services(ctx, settings, monkeypatch):
    redis = FakeRedis()
    seen = {}

    def broadcast(item_id, timeout, token, names=None):
        seen["urls"] = redis.store[worker_selfcheck.reach_urls_key(token)]
        return _broadcast({"celery@w1": {"ok": True, "detail": "2"}, "celery@w2": {"ok": True, "detail": "2"}})

    monkeypatch.setattr(
        runtime,
        "_external_urls",
        _async({"https://api.model.com": ["模型服务「m」"], "http://etl:8180": ["文档解析 etl4lm"]}),
    )
    monkeypatch.setattr(runtime, "get_redis_client", _async(redis))
    monkeypatch.setattr(worker_selfcheck, "broadcast_probe", broadcast)
    outcome = await runtime.workers_reach_services(ctx)
    assert outcome.status == "pass" and "2 个后台进程都能访问" in outcome.reason
    assert seen["urls"] == ["https://api.model.com", "http://etl:8180"]
    assert redis.store == {}, "the address list is removed after the probe"


async def test_inf_030_concurrent_calls_use_separate_address_lists(ctx, settings, monkeypatch):
    """The setup guide's step 1 and a self-check run can run INF-030 at once; neither sees the other's list."""
    redis = FakeRedis()
    tokens = []
    both_stored = asyncio.Barrier(2)

    async def aset(key, value, expiration=None):
        redis.store[key] = value
        await both_stored.wait()

    redis.aset = aset

    def broadcast(item_id, timeout, token, names=None):
        tokens.append(token)
        assert redis.store[worker_selfcheck.reach_urls_key(token)] == ["http://etl:8180"]
        return _broadcast({"celery@w1": {"ok": True, "detail": "1"}})

    monkeypatch.setattr(runtime, "_external_urls", _async({"http://etl:8180": ["文档解析 etl4lm"]}))
    monkeypatch.setattr(runtime, "get_redis_client", _async(redis))
    monkeypatch.setattr(worker_selfcheck, "broadcast_probe", broadcast)
    outcomes = await asyncio.gather(runtime.workers_reach_services(ctx), runtime.workers_reach_services(ctx))
    assert [o.status for o in outcomes] == ["pass", "pass"]
    assert len(set(tokens)) == 2 and redis.store == {}


async def test_inf_030_names_the_node_that_cannot_reach_a_service(ctx, settings, monkeypatch):
    nodes = {
        "celery@w1": {"ok": True, "detail": "2"},
        "celery@w2": {"ok": False, "detail": "ConnectionError: 访问不到: http://etl:8180 (ConnectError)"},
    }
    monkeypatch.setattr(runtime, "_external_urls", _async({"http://etl:8180": ["文档解析 etl4lm"]}))
    monkeypatch.setattr(runtime, "get_redis_client", _async(FakeRedis()))
    monkeypatch.setattr(
        worker_selfcheck, "broadcast_probe", lambda item_id, timeout, token, names=None: _broadcast(nodes)
    )
    outcome = await runtime.workers_reach_services(ctx)
    assert outcome.status == "fail" and outcome.node == "celery@w2"
    assert "http://etl:8180（文档解析 etl4lm在用）: 后台进程「通用任务(w2)」连不上" in outcome.reason  # noqa: RUF001


async def test_inf_030_groups_processes_under_the_address_and_names_the_model_service(ctx, settings, monkeypatch):
    """One host: name each process by its role; list the model services that use the address."""
    down = {"ok": False, "detail": "ConnectionError: 访问不到: https://api.openai.com (ConnectError)"}
    nodes = {"default@h": down, "knowledge@h": down, "workflow@h": down}
    urls = {
        "https://api.openai.com": ["模型服务「OpenAI」", "模型服务「OpenAI1」"],
        "http://etl:8180": ["文档解析 etl4lm"],
    }
    monkeypatch.setattr(runtime, "_external_urls", _async(urls))
    monkeypatch.setattr(runtime, "get_redis_client", _async(FakeRedis()))
    monkeypatch.setattr(
        worker_selfcheck, "broadcast_probe", lambda item_id, timeout, token, names=None: _broadcast(nodes)
    )
    outcome = await runtime.workers_reach_services(ctx)
    assert outcome.reason.startswith(
        "https://api.openai.com（模型服务「OpenAI」、模型服务「OpenAI1」在用）: 后台进程「通用任务、知识库处理、工作流」连不上。"  # noqa: RUF001
    )
    assert "etl:8180" not in outcome.reason and "ConnectError" not in outcome.reason


async def test_inf_030_keeps_a_failure_it_cannot_match_to_an_address(ctx, settings, monkeypatch):
    nodes = {"celery@h": {"ok": False, "detail": "no reply within 9s"}}
    monkeypatch.setattr(runtime, "_external_urls", _async({"http://etl:8180": ["文档解析 etl4lm"]}))
    monkeypatch.setattr(runtime, "get_redis_client", _async(FakeRedis()))
    monkeypatch.setattr(
        worker_selfcheck, "broadcast_probe", lambda item_id, timeout, token, names=None: _broadcast(nodes)
    )
    outcome = await runtime.workers_reach_services(ctx)
    assert outcome.status == "fail" and "后台进程「通用任务」9 秒内没有应答" in outcome.reason


def test_external_origins_drop_credentials_paths_and_non_http_values():
    assert runtime._origin(f"https://user:{SECRET}@api.model.com/v1?key=1") == "https://api.model.com"
    assert runtime._origin("http://10.0.0.8:8180/predict") == "http://10.0.0.8:8180"
    assert runtime._origin("gpt-4o") is None


def test_external_reach_node_probe_reads_the_stored_addresses(monkeypatch):
    store = {worker_selfcheck.reach_urls_key("t1"): ["http://ok", "http://down"]}
    monkeypatch.setattr(worker_selfcheck, "get_redis_client_sync", lambda: SimpleNamespace(get=store.get))

    def get(url, timeout):
        if url == "http://down":
            raise httpx.ConnectError("refused")
        return httpx.Response(404)

    monkeypatch.setattr(worker_selfcheck.httpx, "get", get)
    result = worker_selfcheck.run_node_probe("external_reach", "t1")
    assert result["ok"] is False and "http://down" in result["detail"] and "http://ok" not in result["detail"]
    # Without a token the probe cannot know the list; it must fail, not pass on an empty list.
    assert worker_selfcheck.run_node_probe("external_reach")["ok"] is False


async def test_inf_039_passes_when_every_node_reads_the_marker(ctx, tmp_path, monkeypatch):
    marker = tmp_path / "selfcheck_shared_marker"
    monkeypatch.setattr(worker_selfcheck, "SHARED_MARKER", str(marker))

    def broadcast(item_id, timeout):
        assert item_id == "data_dir_shared"
        return _broadcast({n: worker_selfcheck.run_node_probe(item_id) for n in ("celery@w1", "celery@w2")})

    monkeypatch.setattr(worker_selfcheck, "broadcast_probe", broadcast)
    outcome = await runtime.data_dir_shared(ctx)
    assert outcome.status == "pass" and "2 个后台进程读到的是同一份" in outcome.reason
    ((_, ref, fn),) = ctx.cleanups
    assert ref == str(marker)
    await fn()
    assert not marker.exists()


async def test_inf_039_names_the_node_with_a_different_data_dir(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(worker_selfcheck, "SHARED_MARKER", str(tmp_path / "selfcheck_shared_marker"))
    nodes = {
        "celery@w1": {"ok": True, "detail": RUN_NO},
        "celery@w2": {"ok": False, "detail": "FileNotFoundError: no such file"},
    }
    monkeypatch.setattr(worker_selfcheck, "broadcast_probe", lambda item_id, timeout: _broadcast(nodes))
    outcome = await runtime.data_dir_shared(ctx)
    assert outcome.status == "fail" and outcome.node == "celery@w2" and "读不到: 通用任务(w2)" in outcome.reason


async def test_inf_039_fails_when_the_data_dir_is_not_writable(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(worker_selfcheck, "SHARED_MARKER", str(tmp_path / "missing-dir" / "marker"))
    outcome = await runtime.data_dir_shared(ctx)
    assert outcome.status == "fail" and ctx.cleanups == []


# ---- optional services ---------------------------------------------------------------------------


async def test_inf_017_is_disabled_outside_the_commercial_edition(ctx, settings):
    settings.aget_system_login_method = _async(SimpleNamespace(bisheng_pro=False))
    assert (await runtime.gateway_license(ctx)).status == "disabled"


async def test_inf_018_checks_the_runtime_manager_only_when_enabled(ctx, settings, monkeypatch):
    from bisheng.app_runtime.domain.services import orchestrator_client as oc

    assert (await runtime.app_runtime_ready(ctx)).status == "disabled"
    settings.app_runtime.enabled = True
    status = {"backend_available": True, "preflight": [{"name": "application_network", "ok": True}]}
    monkeypatch.setattr(oc.orchestrator_client, "runtime_status", _async(status))
    assert await runtime.app_runtime_ready(ctx) is None
    status = {"backend_available": True, "preflight": [{"name": "base_images", "ok": False}]}
    monkeypatch.setattr(oc.orchestrator_client, "runtime_status", _async(status))
    assert "base_images" in (await runtime.app_runtime_ready(ctx)).reason


def _http(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(runtime.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


async def test_inf_019_probes_each_registered_finetune_server(ctx, settings, monkeypatch):
    monkeypatch.setattr(runtime, "_sft_endpoints", _async([]))
    assert (await runtime.finetune_server(ctx)).status == "disabled"
    monkeypatch.setattr(runtime, "_sft_endpoints", _async(["ft1:8000", "http://ft2:8000"]))
    _http(monkeypatch, lambda request: httpx.Response(200 if request.url.host == "ft1" else 502))
    outcome = await runtime.finetune_server(ctx)
    assert outcome.status == "fail" and "ft2" in outcome.reason and "ft1" not in outcome.reason


async def test_inf_036_onlyoffice(ctx, settings, monkeypatch):
    values = {"env": {}, "office_url": ""}
    settings.aget_from_db = lambda key: _async(values[key])()
    assert (await runtime.onlyoffice_ready(ctx)).status == "disabled"
    values["env"] = {"office_url": "http://IP:8701"}
    assert "占位" in (await runtime.onlyoffice_ready(ctx)).reason
    values["env"] = {"office_url": "http://office.example.com"}
    _http(monkeypatch, lambda request: httpx.Response(200, text="true"))
    assert await runtime.onlyoffice_ready(ctx) is None

    def unreachable(request):
        raise httpx.ConnectError("no route")

    _http(monkeypatch, unreachable)
    assert (await runtime.onlyoffice_ready(ctx)).status == "ops", "the browser may reach what the server cannot"


# ---- entry (INF-034, INF-038) ----------------------------------------------------------------------


def _entry(monkeypatch, value):
    run = SimpleNamespace(scope={"entry": value})
    monkeypatch.setattr(entry.SelfcheckRunDao, "aget", _async(run))


async def test_inf_034_passes_when_login_accepts_the_admins_origin(ctx, settings, monkeypatch):
    settings.platform_auth.public_origin = "https://ai.example.com"
    _entry(
        monkeypatch,
        {"origin": "https://ai.example.com", "public_origin": "https://ai.example.com", "origin_allowed": True},
    )
    assert await entry.login_origin_accepted(ctx) is None


async def test_inf_034_fails_when_login_would_reject_the_origin(ctx, settings, monkeypatch):
    _entry(
        monkeypatch,
        {"origin": "https://ai.example.com", "public_origin": "http://backend:7860", "origin_allowed": False},
    )
    outcome = await entry.login_origin_accepted(ctx)
    assert (
        outcome.status == "fail"
        and "https://ai.example.com" in outcome.reason
        and "http://backend:7860" in outcome.reason
    )
    _entry(monkeypatch, {})
    assert (await entry.login_origin_accepted(ctx)).status == "fail"


async def test_inf_038_matches_cookie_settings_to_the_entry(ctx, settings, monkeypatch):
    _entry(monkeypatch, {"public_origin": "https://ai.example.com"})
    settings.cookie_conf = SimpleNamespace(secure=True, domain=".example.com", samesite="none")
    assert await entry.cookie_matches_entry(ctx) is None

    _entry(monkeypatch, {"public_origin": "http://10.0.0.5:3001"})
    settings.cookie_conf = SimpleNamespace(secure=True, domain="example.com", samesite=None)
    outcome = await entry.cookie_matches_entry(ctx)
    assert outcome.status == "fail" and "secure" in outcome.reason and "domain" in outcome.reason


# ---- browser download object (WS-005) and its sweeper ----------------------------------------------


async def test_browser_probe_sweeper_keeps_objects_of_running_runs(monkeypatch):
    from bisheng.selfcheck.domain.services import browser_probe

    removed = []
    client = SimpleNamespace(
        list_objects=lambda bucket, prefix, recursive: [
            SimpleNamespace(object_name=f"selfcheck_{RUN_NO}/browser_probe.txt"),
            SimpleNamespace(object_name="selfcheck_20261201000000aaaa/inf040.txt"),
        ],
        remove_object=lambda bucket, name: removed.append(name),
    )
    monkeypatch.setattr(
        browser_probe, "get_minio_storage", _async(SimpleNamespace(minio_client_sync=client, bucket="bisheng"))
    )
    monkeypatch.setattr(browser_probe, "running_prefixes", _async({f"selfcheck_{RUN_NO}"}))
    assert await browser_probe.sweep() == []
    assert removed == ["selfcheck_20261201000000aaaa/inf040.txt"]


def test_stale_names_only_match_a_run_prefix():
    assert cleanup_mod.stale("selfcheck_20261201000000ab01_space", set())
    assert not cleanup_mod.stale("selfcheck_20261210000000ab01_x", {"selfcheck_20261210000000ab01"})
    assert not cleanup_mod.stale("knowledge_1", set())
    # A user's own data that only shares the word is never swept.
    assert not cleanup_mod.stale("selfcheck_old", set())
    assert not cleanup_mod.stale("selfcheck_测试组", set())


def test_data_dir_marker_lives_in_the_shared_data_dir():
    assert os.path.dirname(worker_selfcheck.SHARED_MARKER) == worker_selfcheck.DATA_DIR
