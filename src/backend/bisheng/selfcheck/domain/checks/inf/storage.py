"""INF checks on the database, Redis, object storage, Milvus and Elasticsearch (F001 T014).

Connection checks open fresh connections with the configured credentials, the way
``credential_checks`` does, so a broken pool cannot hide a broken config. Driver error
text can contain URLs with passwords, so reasons only name the component and error type.
"""

# ruff: noqa: RUF001  # reasons are Chinese text for administrators

import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text

import bisheng
from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client, get_redis_client_sync
from bisheng.core.config import credential_checks
from bisheng.core.database import get_async_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.selfcheck.domain.checks.inf._text import error_text
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.selfcheck.domain.services import browser_probe
from bisheng.selfcheck.domain.services.cleanup import Cleanup, Retained, running_prefixes, stale

ALEMBIC_DIR = Path(bisheng.__file__).resolve().parent / "core" / "database" / "alembic"
MIN_MAX_CONNECTIONS = 1000
USAGE_LIMIT = 0.8
ES_DISK_LIMIT = 85
INIT_KEY = "init_default_data"
# init_default_data is set with a 3600 s lease and deleted when init ends; 10 minutes left over means stuck.
INIT_STUCK_TTL = 3000
CHECK_TEXT = "毕昇系统自检"  # Chinese text exercises the analyzer


def _is_dm() -> bool:
    return str(settings.database_url or "").startswith("dm+")


def _probe(name: str) -> None:
    credential_checks._PROBES[name](settings)


# ---- MySQL / DM8 --------------------------------------------------------------


async def _sql(statement: str) -> list[tuple]:
    async with get_async_db_session() as session:
        return [tuple(row) for row in (await session.execute(text(statement))).all()]


async def _mysql_vars() -> dict[str, str]:
    rows = []
    for statement in (
        "SHOW VARIABLES LIKE 'max_connections'",
        "SHOW STATUS LIKE 'Threads_connected'",
        "SHOW VARIABLES LIKE 'character_set_server'",
    ):
        rows += await _sql(statement)
    return {str(name).lower(): str(value) for name, value in rows}


@check("INF-004", "probe")
async def mysql_ready(ctx):
    try:
        await asyncio.to_thread(_probe, "mysql")
    except Exception as e:
        return Outcome("fail", f"用配置文件里的数据库地址 database_url 连不上数据库（{error_text(e)}）。")
    if _is_dm():
        return None
    values = await _mysql_vars()
    max_conn = int(values.get("max_connections", 0))
    used = int(values.get("threads_connected", 0))
    problems = []
    if max_conn and used / max_conn >= USAGE_LIMIT:
        problems.append(f"数据库连接数已用 {used}/{max_conn}，超过 80%")
    charset = values.get("character_set_server", "")
    if charset != "utf8mb4":
        problems.append(f"数据库字符集 character_set_server 是 {charset or '空'}，应为 utf8mb4")
    # A low limit alone is not a fault: small deployments run fine, so only note it.
    note = (
        f"数据库最大连接数 max_connections={max_conn}，建议至少 {MIN_MAX_CONNECTIONS}，用户多、并发高时连接可能不够"
        if max_conn < MIN_MAX_CONNECTIONS
        else None
    )
    if problems:
        return Outcome("fail", "；".join(problems + ([note] if note else [])) + "。")
    if note:
        return Outcome("pass", f"注意：{note}。需要时在 MySQL 配置里调大后重启数据库。")
    return None


@check("INF-020", "probe", level="可选", group="deployment", needs=("INF-003", "INF-009"))
async def dm8_ready(ctx):
    if not _is_dm():
        return Outcome("disabled", "数据库不是达梦（database_url 不以 dm+ 开头）")
    try:
        await asyncio.to_thread(_probe, "mysql")
    except Exception as e:
        return Outcome("fail", f"用配置文件里的数据库地址 database_url 连不上达梦数据库（{error_text(e)}）。")
    return None


def _alembic_heads() -> list[str]:
    from alembic.script import ScriptDirectory

    return list(ScriptDirectory(str(ALEMBIC_DIR)).get_heads())


async def _bootstrap_state() -> str | None:
    """``installation_bootstrap`` exists only on installs that started empty; None elsewhere."""
    try:
        rows = await _sql("SELECT state FROM installation_bootstrap WHERE id = 1")
    except Exception:
        return None
    return rows[0][0] if rows else None


@check("INF-003", "probe", needs=("INF-004",))
async def migrations_at_head(ctx):
    heads = await asyncio.to_thread(_alembic_heads)
    versions = sorted(str(row[0]) for row in await _sql("SELECT version_num FROM alembic_version"))
    if len(heads) != 1:
        return Outcome(
            "fail", f"镜像里的数据库升级脚本有 {len(heads)} 个最终版本 {heads}，应当只有 1 个，镜像可能不完整。"
        )
    if versions != heads:
        current = "、".join(versions) or "空"
        return Outcome("fail", f"数据库结构的版本是 {current}，当前程序需要 {heads[0]}，数据库还没有升级。")
    if await _bootstrap_state() == "pending":
        return Outcome("fail", "首次安装的初始化没有完成，初始化状态仍是 pending。")
    return None


async def _preset_counts() -> dict[str, int]:
    from sqlalchemy import func, select

    from bisheng.common.models.config import Config, ConfigKeyEnum
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.database.models.role import Role
    from bisheng.database.models.template import Template
    from bisheng.database.models.tenant import Tenant
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType

    statements = {
        "角色": select(func.count()).select_from(Role).where(Role.id.in_((1, 2))),
        "租户": select(func.count()).select_from(Tenant),
        "应用模板": select(func.count()).select_from(Template),
        "预置工具": select(func.count()).select_from(GptsTools),
        "预置工具分类": select(func.count()).select_from(GptsToolsType),
        "系统配置": select(func.count())
        .select_from(Config)
        .where(Config.key == ConfigKeyEnum.INIT_DB.value, Config.value.is_not(None)),
    }
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            return {label: int((await session.execute(stmt)).scalar_one()) for label, stmt in statements.items()}


@check("INF-023", "probe", needs=("INF-004", "INF-005"))
async def preset_data(ctx):
    counts = await _preset_counts()
    missing = [label for label, count in counts.items() if count == 0]
    if counts["角色"] < 2:
        missing.append("角色（缺少系统管理员或普通用户）")
    redis = await get_redis_client()
    ttl = await redis.attl(INIT_KEY)
    if 0 <= ttl < INIT_STUCK_TTL:
        missing.append(f"初始化已经进行了 {3600 - ttl} 秒还没结束，可能卡住了（Redis 里的标记 {INIT_KEY} 没有清除）")
    if await _bootstrap_state() == "pending":
        missing.append("首次安装的初始化没有完成")
    if missing:
        return Outcome("fail", "预置数据不完整：" + "、".join(dict.fromkeys(missing)) + "。")
    return None


@check("INF-002", "probe")
async def api_serves_config(ctx):
    try:
        config = await settings.aget_all_config()
    except Exception as e:
        return Outcome("fail", f"从数据库读不出系统配置（{error_text(e)}）。")
    if not config:
        return Outcome("fail", "数据库里的系统配置是空的。")
    if not bisheng.__version__:
        return Outcome("fail", "程序版本号为空，镜像可能不完整。")
    return None


_COMPONENTS = {
    "mysql": "数据库",
    "redis": "缓存（Redis）",
    "minio": "文件存储（MinIO）",
    "elasticsearch": "全文检索库（Elasticsearch）",
    "milvus": "向量库（Milvus）",
    "telemetry_elasticsearch": "统计用的 Elasticsearch",
}


@check("INF-025", "probe", timeout=60)
async def credentials_online(ctx):
    names = ["mysql", "redis", "minio", "elasticsearch", "milvus"]
    if settings.telemetry_elasticsearch.elasticsearch_url:
        names.append("telemetry_elasticsearch")
    results = await asyncio.gather(*(asyncio.to_thread(_probe, name) for name in names), return_exceptions=True)
    failed = [
        _COMPONENTS[name] for name, result in zip(names, results, strict=True) if isinstance(result, BaseException)
    ]
    if failed:
        return Outcome("fail", f"用配置里的账号口令连不上: {'、'.join(failed)}。")
    return None


@check("INF-026", "probe", needs=("INF-025", "INF-010"))
async def keyring_mounted(ctx):
    from bisheng.core.config.secret_crypto import load_keyring

    path = os.environ.get("BS_SECRET_KEYS_FILE")
    if not path:
        return Outcome("fail", "没有设置环境变量 BS_SECRET_KEYS_FILE，平台还在用旧版内置的密钥加密配置。")
    try:
        await asyncio.to_thread(load_keyring, path)
    except Exception as e:
        return Outcome("fail", f"密钥文件 {path} 不能用（{e}）。")
    return None


# ---- Redis -----------------------------------------------------------------------


def _redis_infos() -> list[tuple[str, dict]]:
    from bisheng.worker.main import bisheng_celery

    infos = [("redis_url", get_redis_client_sync().connection.info())]
    if settings.celery_redis_url:
        with bisheng_celery.connection_for_read() as conn:
            infos.append(("celery_redis_url", conn.default_channel.client.info()))
    return infos


_REDIS_LABELS = {"redis_url": "主 Redis（redis_url）", "celery_redis_url": "后台任务用的 Redis（celery_redis_url）"}


def _old_versions(infos) -> list[str]:
    return [
        f"{_REDIS_LABELS.get(key, key)} 的版本是 {info.get('redis_version')}"
        for key, info in infos
        if int(str(info.get("redis_version", "0")).split(".")[0]) < 7
    ]


@check("INF-005", "probe")
async def redis_ready(ctx):
    try:
        await asyncio.to_thread(_probe, "redis")
    except Exception as e:
        return Outcome("fail", f"用配置文件里的 redis_url、celery_redis_url 连不上 Redis（{error_text(e)}）。")
    infos = await asyncio.to_thread(_redis_infos)
    problems = _old_versions(infos)
    for key, info in infos:
        limit = int(info.get("maxmemory") or 0)
        if limit and int(info.get("used_memory", 0)) / limit >= USAGE_LIMIT:
            problems.append(f"{_REDIS_LABELS.get(key, key)} 的内存已用 80% 以上（上限 maxmemory={limit} 字节）")
    if problems:
        return Outcome("fail", "；".join(problems) + "。")
    return None


@check("INF-031", "probe", level="可选", group="deployment", needs=("INF-005",))
async def redis_version(ctx):
    problems = _old_versions(await asyncio.to_thread(_redis_infos))
    if problems:
        return Outcome("fail", "；".join(problems) + "，低于 7.0。")
    return None


# ---- MinIO -----------------------------------------------------------------------


def _minio_state() -> dict:
    from bisheng.core.storage.minio.minio_storage import tmp_lifecycle_matches

    conf = settings.get_minio_conf()
    client = credential_checks.minio_client(settings)
    try:
        names = {bucket.name for bucket in client.list_buckets()}
        policy = client.get_bucket_policy(conf.public_bucket) if conf.public_bucket in names else "{}"
        lifecycle = client.get_bucket_lifecycle(conf.tmp_bucket) if conf.tmp_bucket in names else None
    finally:
        client._http.clear()
    return {
        "missing": [b for b in (conf.public_bucket, conf.tmp_bucket) if b not in names],
        "policy_ok": _anonymous_images(json.loads(policy or "{}"), conf.public_bucket),
        "lifecycle_ok": tmp_lifecycle_matches(lifecycle),
    }


def _anonymous_images(policy: dict, bucket: str) -> bool:
    resource = f"arn:aws:s3:::{bucket}/knowledge/images/*"
    for statement in policy.get("Statement", []):
        actions = statement.get("Action", [])
        resources = statement.get("Resource", [])
        principal = statement.get("Principal", {})
        anyone = principal == "*" or "*" in (principal.get("AWS", []) if isinstance(principal, dict) else [])
        if (
            statement.get("Effect") == "Allow"
            and anyone
            and "s3:GetObject" in ([actions] if isinstance(actions, str) else actions)
            and resource in ([resources] if isinstance(resources, str) else resources)
        ):
            return True
    return False


@check("INF-006", "probe")
async def minio_buckets(ctx):
    try:
        state = await asyncio.to_thread(_minio_state)
    except Exception as e:
        if "NoSuchBucketPolicy" in str(e):
            state = {"missing": [], "policy_ok": False, "lifecycle_ok": True}
        else:
            return Outcome("fail", f"连不上文件存储 MinIO（{error_text(e)}）。")
    conf = settings.get_minio_conf()
    problems = []
    if state["missing"]:
        problems.append(f"存储桶不存在: {'、'.join(state['missing'])}")
    if not state["policy_ok"]:
        problems.append(
            f"存储桶 {conf.public_bucket} 没有允许浏览器直接读取 knowledge/images/*，知识库里的图片会打不开"
        )
    if not state["lifecycle_ok"]:
        problems.append(f"存储桶 {conf.tmp_bucket} 缺少 7 天自动过期规则，临时文件不会自动清理")
    if problems:
        return Outcome("fail", "；".join(problems) + "。")
    return None


async def _bucket_status(bucket: str) -> int:
    from starlette.requests import Request

    from bisheng.api.v1.storage import browser_bucket

    request = Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [(b"x-object-bucket", bucket.encode())]}
    )
    return (await browser_bucket(request)).status_code


@check("INF-044", "probe")
async def object_bucket_gate(ctx):
    conf = settings.get_minio_conf()
    expected = {conf.public_bucket: 204, conf.tmp_bucket: 204, "selfcheck-not-a-bucket": 403}
    wrong = [
        f"{bucket} 返回 {code}（应为 {want}）"
        for bucket, want in expected.items()
        if (code := await _bucket_status(bucket)) != want
    ]
    if wrong:
        return Outcome("fail", f"平台判断浏览器能否读取存储桶时结果不对: {'、'.join(wrong)}。")
    return None


async def _put_temp_object(ctx, suffix: str, data: bytes) -> str:
    storage = await get_minio_storage()
    name = f"{ctx.prefix}/{suffix}"
    ctx.register_cleanup(browser_probe.KIND, name, lambda: browser_probe.remove(name))
    await storage.put_object(object_name=name, file=data, content_type="text/plain")
    return name


@check("INF-040", "smoke", needs=("INF-006", "INF-044"))
async def object_roundtrip(ctx):
    storage = await get_minio_storage()
    data = f"{ctx.prefix} INF-040".encode()
    step = "上传"
    try:
        name = await _put_temp_object(ctx, "inf040.txt", data)
        step = "读回"
        if await storage.get_object(object_name=name) != data:
            return Outcome("fail", "从文件存储读回的测试文件和上传的内容不一致。", failed_step=step)
        step = "生成下载链接"
        link = await storage.get_share_link(name, expire_days=1)
        if not link.startswith("/object/"):
            return Outcome("fail", f"生成的下载链接不是以 /object/ 开头: {link[:60]}", failed_step=step)
        step = "删除"
        await storage.remove_object(object_name=name)
    except Exception as e:
        return Outcome("fail", f"测试文件{step}失败（{error_text(e)}）。", failed_step=step)
    return None


def _fetch_as_sharepoint(storage, name: str) -> httpx.Response:
    """Fetch a sharepoint-signed link the way the entrance does: to MinIO, Host set to sharepoint."""
    conf = settings.get_minio_conf()
    signed = urlsplit(storage.share_minio_client.presigned_get_object(conf.public_bucket, name, timedelta(hours=1)))
    url = f"{'https' if conf.secure else 'http'}://{conf.endpoint}{signed.path}?{signed.query}"
    return httpx.get(url, headers={"Host": conf.sharepoint}, timeout=10, verify=bool(conf.cert_check))


@check("INF-024", "smoke", needs=("INF-040",))
async def sharepoint_signature(ctx):
    conf = settings.get_minio_conf()
    storage = await get_minio_storage()
    name = await _put_temp_object(ctx, "inf024.txt", b"INF-024")
    response = await asyncio.to_thread(_fetch_as_sharepoint, storage, name)
    await storage.remove_object(object_name=name)
    if response.status_code != 200:
        return Outcome(
            "fail",
            f"按 BS_MINIO_SHAREPOINT={conf.sharepoint} 生成的下载链接被文件存储拒绝（HTTP {response.status_code}）。",
        )
    if conf.sharepoint != conf.endpoint:
        return Outcome(
            "pass",
            f"注意：入口 nginx 的 /object/ 必须设置 proxy_set_header Host {conf.sharepoint}，"
            "否则浏览器下载文件会报签名错误。浏览器实际能否下载，看自检页面里的文件下载检查。",
        )
    return None


# ---- Milvus ------------------------------------------------------------------------

MILVUS_KIND = "milvus_collection"


def _milvus_drop(name: str) -> None:
    client = credential_checks.milvus_client(settings)
    try:
        if client.has_collection(name):
            client.drop_collection(name)
    finally:
        client.close()


def _milvus_smoke(name: str) -> Outcome | None:
    vector = [0.1 * i for i in range(8)]
    client = credential_checks.milvus_client(settings)
    step = "建集合"
    try:
        client.create_collection(name, dimension=8, consistency_level="Strong")
        step = "写入"
        client.insert(name, [{"id": 1, "vector": vector}])
        step = "加载"
        client.load_collection(name)
        step = "检索"
        hits = client.search(name, data=[vector], limit=1)
        if not hits or len(hits[0]) != 1:
            return Outcome("fail", "向量库写入 1 条测试数据后，检索不到这条数据。", failed_step=step)
        step = "删除"
        client.drop_collection(name)
    except Exception as e:
        return Outcome("fail", f"向量库{step}失败（{error_text(e)}）。", failed_step=step)
    finally:
        client.close()
    return None


@check("INF-007", "smoke", timeout=60)
async def milvus_roundtrip(ctx):
    try:
        await asyncio.to_thread(_probe, "milvus")
    except Exception as e:
        return Outcome("fail", f"连不上向量库 Milvus（{error_text(e)}）。")
    name = ctx.prefix
    ctx.register_cleanup(MILVUS_KIND, name, lambda: asyncio.to_thread(_milvus_drop, name))
    return await asyncio.to_thread(_milvus_smoke, name)


async def _sweep_milvus() -> list[Retained]:
    keep = await running_prefixes()

    def _sweep():
        client = credential_checks.milvus_client(settings)
        try:
            for name in client.list_collections():
                if stale(name, keep):
                    client.drop_collection(name)
        finally:
            client.close()
        return []

    return await asyncio.to_thread(_sweep)


# ---- Elasticsearch -----------------------------------------------------------------

ES_KIND = "es_index"


def _es_client(conf=None):
    client = credential_checks.es_client(conf or settings.vector_stores.elasticsearch)
    return client.options(request_timeout=10)


def _es_health(client) -> list[str]:
    problems = []
    status = client.cluster.health()["status"]
    if status not in ("green", "yellow"):
        problems.append(f"集群状态是 {status}（应为 green 或 yellow）")
    blocked = [
        index
        for index, body in dict(client.indices.get_settings(index="_all", name="index.blocks*")).items()
        if str(body.get("settings", {}).get("index", {}).get("blocks", {}).get("read_only_allow_delete")) == "true"
    ]
    if blocked:
        problems.append(f"{len(blocked)} 个索引因为磁盘快满变成了只读")
    for row in client.cat.allocation(format="json"):
        percent = row.get("disk.percent")
        if percent is not None and int(percent) >= ES_DISK_LIMIT:
            problems.append(f"节点 {row.get('node')} 磁盘已用 {percent}%")
    return problems


def _es_smoke(index: str) -> Outcome | None:
    client = _es_client()
    step = "健康检查"
    try:
        problems = _es_health(client)
        if problems:
            return Outcome("fail", "全文检索库" + "；".join(problems) + "。", failed_step=step)
        step = "建索引"
        client.indices.create(index=index)
        step = "写入"
        client.index(index=index, document={"content": CHECK_TEXT}, refresh=True)
        step = "检索"
        hits = client.search(index=index, query={"match": {"content": "自检"}})["hits"]["hits"]
        if not hits:
            return Outcome("fail", "全文检索库写入 1 条中文测试文档后，检索不到这条文档。", failed_step=step)
        step = "删除"
        client.indices.delete(index=index)
    except Exception as e:
        return Outcome("fail", f"全文检索库{step}失败（{error_text(e)}）。", failed_step=step)
    finally:
        client.close()
    return None


def _es_drop(index: str) -> None:
    client = _es_client()
    try:
        client.indices.delete(index=index, ignore_unavailable=True)
    finally:
        client.close()


@check("INF-008", "smoke", timeout=60)
async def es_roundtrip(ctx):
    try:
        await asyncio.to_thread(_probe, "elasticsearch")
    except Exception as e:
        return Outcome("fail", f"连不上全文检索库 Elasticsearch（{error_text(e)}）。")
    index = ctx.prefix
    ctx.register_cleanup(ES_KIND, index, lambda: asyncio.to_thread(_es_drop, index))
    return await asyncio.to_thread(_es_smoke, index)


async def _sweep_es() -> list[Retained]:
    keep = await running_prefixes()

    def _sweep():
        client = _es_client()
        try:
            names = client.indices.get(index="selfcheck_*", allow_no_indices=True, ignore_unavailable=True)
            for name in names:
                if stale(name, keep):
                    client.indices.delete(index=name, ignore_unavailable=True)
        finally:
            client.close()
        return []

    return await asyncio.to_thread(_sweep)


@check("INF-032", "probe", level="可选", group="deployment")
async def telemetry_es(ctx):
    conf = settings.telemetry_elasticsearch
    if not conf.elasticsearch_url:
        return Outcome("disabled", "没有单独配置统计用的 Elasticsearch（telemetry_elasticsearch）")

    def _health() -> str:
        client = _es_client(conf)
        try:
            return client.cluster.health()["status"]
        finally:
            client.close()

    try:
        await asyncio.to_thread(_probe, "telemetry_elasticsearch")
        status = await asyncio.to_thread(_health)
    except Exception as e:
        return Outcome("fail", f"连不上统计用的 Elasticsearch（{error_text(e)}）。")
    if status not in ("green", "yellow"):
        return Outcome("fail", f"统计用的 Elasticsearch 集群状态是 {status}（应为 green 或 yellow）。")
    return None


Cleanup.add_sweeper(MILVUS_KIND, _sweep_milvus)
Cleanup.add_sweeper(ES_KIND, _sweep_es)
