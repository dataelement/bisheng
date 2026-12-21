"""Read-only article maintenance planning and optional bounded content fingerprints."""

import fnmatch
import hashlib
import json
from copy import deepcopy
from dataclasses import asdict, dataclass

from elasticsearch import NotFoundError
from loguru import logger

LOGICAL_INDEX = "channel_articles"
RUN_META_KEY = "bisheng_article_reshard"
DEFAULT_BATCH_SIZE = 100


class MigrationError(RuntimeError):
    def __init__(self, message, code=2, *, details=None):
        super().__init__(message)
        self.code = code
        self.details = details


def validate_batch_size(value):
    if type(value) is not int or value < 1:
        raise MigrationError("batch-size must be a positive integer")


def safe_index_name(kind, identity):
    return f"{LOGICAL_INDEX}__{kind}_{hashlib.sha256(identity.encode()).hexdigest()[:32]}"


def enabled(value):
    return value is True or str(value).lower() == "true"


def copy_settings(source, shards, *, copying=True):
    settings = deepcopy(source)
    for key in (
        "uuid",
        "creation_date",
        "creation_date_string",
        "provided_name",
        "version",
        "history_uuid",
        "resize",
        "verified_before_close",
        "blocks",
        "number_of_routing_shards",
    ):
        settings.pop(key, None)
    routing = settings.get("routing", {})
    if isinstance(routing, dict):
        routing.get("allocation", {}).pop("initial_recovery", None)
    if int(settings.get("routing_partition_size", 1)) >= shards and int(settings.get("routing_partition_size", 1)) > 1:
        raise MigrationError("routing_partition_size is incompatible with requested shards")
    settings["number_of_shards"] = shards
    settings.setdefault("auto_expand_replicas", "false")
    settings.setdefault("routing_partition_size", 1)
    for key in ("default_pipeline", "final_pipeline"):
        settings[key] = "_none" if copying else source.get(key, "_none")
    return settings


def business_mapping(mapping):
    result = deepcopy(mapping)
    meta = result.get("_meta", {})
    previous = meta.pop(RUN_META_KEY, None)
    if previous and previous.get("schema_version") != 1:
        raise MigrationError("unrecognized migration metadata namespace")
    if not meta:
        result.pop("_meta", None)
    return result


def normalized_policy(value):
    if isinstance(value, dict):
        return {key: normalized_policy(val) for key, val in value.items() if val != {}}
    if isinstance(value, list):
        return [normalized_policy(val) for val in value]
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def document_fingerprint(hits):
    count, total, xor = 0, 0, 0
    for hit in hits:
        if "_source" not in hit:
            raise MigrationError("source content is unavailable for full verification", 4)
        routing = hit.get("_routing", hit.get("fields", {}).get("_routing", [None])[0])
        number = int(hashlib.sha256(canonical([hit["_id"], routing, hit["_source"]]).encode()).hexdigest(), 16)
        count += 1
        total = (total + number) % (1 << 256)
        xor ^= number
    return {"count": count, "sum": f"{total:064x}", "xor": f"{xor:064x}"}


def check_shards(response):
    if response.get("_shards", {}).get("failed", 0):
        raise MigrationError("a read or refresh returned failed shards", 4)


async def fingerprint_index(es, index, *, batch_size=DEFAULT_BATCH_SIZE):
    validate_batch_size(batch_size)
    count, total, xor = 0, 0, 0
    scroll_id = None
    try:
        response = await es.search(
            index=index,
            query={"match_all": {}},
            sort=["_doc"],
            size=batch_size,
            scroll="2m",
            stored_fields=["_routing"],
            source=True,
            allow_partial_search_results=False,
        )
        while True:
            scroll_id = response.get("_scroll_id", scroll_id)
            check_shards(response)
            hits = response["hits"]["hits"]
            if not hits:
                break
            part = document_fingerprint(hits)
            count += part["count"]
            total = (total + int(part["sum"], 16)) % (1 << 256)
            xor ^= int(part["xor"], 16)
            if not scroll_id:
                raise MigrationError("full verification requires a scroll cursor", 4)
            response = await es.scroll(scroll_id=scroll_id, scroll="2m")
        return {"count": count, "sum": f"{total:064x}", "xor": f"{xor:064x}"}
    finally:
        if scroll_id:
            try:
                await es.clear_scroll(scroll_id=scroll_id)
            except Exception as exc:
                # Scroll cleanup does not change verified document content.
                logger.warning("scroll cleanup failed error_type={}", type(exc).__name__)


@dataclass
class MigrationPlan:
    source: str
    source_uuid: str
    target: str
    backup: str
    target_shards: int
    source_shards: int
    settings: dict
    mappings: dict
    aliases: dict
    documents: int
    run_id: str
    batch_size: int = DEFAULT_BATCH_SIZE
    strategy: str = "split"
    verification: str = "native"

    @property
    def lock(self):
        return safe_index_name("lock", self.source_uuid)

    @property
    def replica_policy(self):
        return {
            "backup": {"number_of_replicas": 0, "auto_expand_replicas": "false"},
            "target_initial": {"number_of_replicas": 0, "auto_expand_replicas": "false"},
            "target_final": {
                "number_of_replicas": int(self.settings.get("number_of_replicas", 1)),
                "auto_expand_replicas": self.settings.get("auto_expand_replicas", "false"),
            },
        }

    def report(self):
        return {key: value for key, value in asdict(self).items() if key not in {"mappings", "settings"}} | {
            "lock": self.lock,
            **({"replica_policy": self.replica_policy} if self.strategy == "split" else {}),
        }

    def metadata(self, phase):
        return asdict(self) | {
            "schema_version": 1,
            "logical_index": LOGICAL_INDEX,
            "phase": phase,
            "lock": self.lock,
            **({"replica_policy": self.replica_policy} if self.strategy == "split" else {}),
        }


async def source_state(es):
    try:
        values = await es.indices.get(index=LOGICAL_INDEX)
    except NotFoundError as exc:
        raise MigrationError("channel article source does not exist") from exc
    if len(values) != 1:
        raise MigrationError("channel article name must resolve to exactly one concrete index")
    name, state = next(iter(values.items()))
    if state.get("data_stream"):
        raise MigrationError("data stream migration is not supported")
    return name, state


async def make_plan(es, shards, run_id, *, batch_size=DEFAULT_BATCH_SIZE, strategy="split", verification="native"):
    validate_batch_size(batch_size)
    if type(shards) is not int or shards < 1:
        raise MigrationError("requested primary shards must be a positive integer")
    source, state = await source_state(es)
    settings = deepcopy(state["settings"]["index"])
    mappings = business_mapping(state.get("mappings", {}))
    if mappings.get("_source", {}).get("enabled") is False:
        raise MigrationError("source _source is disabled")
    response = await es.count(index=source)
    check_shards(response)
    return MigrationPlan(
        source,
        settings["uuid"],
        safe_index_name("reshard", run_id),
        safe_index_name("backup", settings["uuid"]),
        shards,
        int(settings["number_of_shards"]),
        settings,
        mappings,
        deepcopy(state.get("aliases", {})),
        int(response["count"]),
        run_id,
        batch_size=batch_size,
        strategy=strategy,
        verification=verification,
    )


async def check_split_eligibility(es, plan):
    if plan.target_shards <= plan.source_shards or plan.target_shards % plan.source_shards:
        raise MigrationError(
            "split requires a larger primary-shard count that is a multiple of the source; use explicit --strategy reindex if required"
        )
    # ES permits a single primary to split into any count > 1, even with the
    # default routing-shard count (e.g. 1024 -> three primary shards).
    if plan.source_shards > 1:
        # get_settings(include_defaults=True) returns the setting default, not
        # necessarily the routing hash space calculated at index creation.
        state = await es.cluster.state(
            metric="metadata", index=plan.source, filter_path="metadata.indices.*.routing_num_shards"
        )
        routing_shards = state.get("metadata", {}).get("indices", {}).get(plan.source, {}).get("routing_num_shards")
        if not routing_shards:
            raise MigrationError("cannot determine source routing_num_shards from cluster metadata")
        if int(routing_shards) % plan.target_shards:
            raise MigrationError(
                "target shards do not divide source number_of_routing_shards; use explicit --strategy reindex if required"
            )


async def check_templates(es, index):
    try:
        response = await es.indices.simulate_index_template(name=index)
    except NotFoundError:
        response = None
    if response is not None:
        if response.get("template", {}).get("aliases"):
            raise MigrationError("template would attach aliases before cutover")
        return
    templates = await es.indices.get_template()
    for template in templates.values():
        if any(fnmatch.fnmatchcase(index, pattern) for pattern in template.get("index_patterns", [])):
            if template.get("aliases"):
                raise MigrationError("legacy template would attach aliases before cutover")


def watermark_bytes(value, total):
    text = str(value).lower()
    if text.endswith("%"):
        return total * (1 - float(text[:-1]) / 100)
    if text.replace(".", "", 1).isdigit() and float(text) <= 1:
        return total * (1 - float(text))
    for unit, multiplier in (("tb", 1024**4), ("gb", 1024**3), ("mb", 1024**2), ("kb", 1024), ("b", 1)):
        if text.endswith(unit):
            return float(text[: -len(unit)]) * multiplier
    raise MigrationError("cannot interpret cluster disk watermark")


async def check_capacity(es, plan):
    health = await es.cluster.health()
    if health.get("status") == "red":
        raise MigrationError("cluster is red; maintenance refused")
    if plan.strategy == "split":
        source_health = await es.cluster.health(index=plan.source)
        if source_health.get("status") != "green" or source_health.get("timed_out"):
            raise MigrationError("clone/split requires a green source index with all replicas active")
    config = await es.cluster.get_settings(include_defaults=True, flat_settings=True)
    config = config.get("defaults", {}) | config.get("persistent", {}) | config.get("transient", {})
    stats = await es.nodes.stats(metric="fs")
    if stats.get("_nodes", {}).get("failed", 0):
        raise MigrationError("node filesystem statistics are incomplete; retry preflight")
    nodes = {
        key: node
        for key, node in stats["nodes"].items()
        if any(role.startswith("data") for role in node.get("roles", []))
    }
    if not nodes:
        raise MigrationError("cannot determine data-node disk capacity")
    storage = await es.indices.stats(index=plan.source, metric="store", level="shards")
    check_shards(storage)
    size = storage["_all"]["total"]["store"]["size_in_bytes"]
    primary_size = storage["_all"]["primaries"]["store"]["size_in_bytes"]
    # ResizeAllocationDecider in ES 8.12 requires the active source primary's
    # node for initial clone/split recovery. Replica and unrelated data nodes
    # must not become global preflight vetoes.
    primary_nodes = {}
    primary_sizes = {}
    shards = storage.get("indices", {}).get(plan.source, {}).get("shards", {})
    for shard, copies in shards.items():
        active = [
            copy
            for copy in copies
            if copy.get("routing", {}).get("primary") and copy["routing"].get("state") in {"STARTED", "RELOCATING"}
        ]
        if len(active) != 1 or not active[0]["routing"].get("node"):
            raise MigrationError("cannot determine active source primary placement; retry preflight")
        node_id = active[0]["routing"]["node"]
        primary_nodes[str(shard)] = node_id
        primary_sizes[node_id] = primary_sizes.get(node_id, 0) + int(active[0]["store"]["size_in_bytes"])
    if len(primary_nodes) != plan.source_shards or set(primary_sizes) - nodes.keys():
        raise MigrationError("source primary placement or filesystem statistics are incomplete; retry preflight")
    # This upper estimate does not account for hardlinks, merges or relocation.
    # It is advisory, never a reason to freeze or reject a migration by itself.
    factor = plan.target_shards // plan.source_shards if plan.strategy == "split" else 1
    replicas = int(plan.settings.get("number_of_replicas", 1))
    extra = primary_size * (1 + factor * (1 + replicas)) if plan.strategy == "split" else (1 + factor) * size
    free = 0
    level = "low" if plan.strategy == "split" else "high"
    capacity = {
        "source_store_bytes": size,
        "source_primary_store_bytes": primary_size,
        "estimated_extra_store_bytes": extra,
        "estimate_is_hard_limit": False,
        "source_primary_nodes": primary_nodes,
        "nodes": [],
        "warnings": [],
    }
    blocked = []
    for node_id, node in nodes.items():
        paths = node["fs"].get("data") or [node["fs"]["total"]]
        # ES checks the least-available data path. Do not add free space across
        # separate filesystems and pretend it is available on one data path.
        space = min(paths, key=lambda item: item["available_in_bytes"])
        key = f"cluster.routing.allocation.disk.watermark.{level}"
        watermark = str(config.get(key, "85%" if level == "low" else "90%")).lower()
        reserve = watermark_bytes(watermark, space["total_in_bytes"])
        ratio = watermark.endswith("%") or (watermark.replace(".", "", 1).isdigit() and float(watermark) <= 1)
        headroom_cap = str(config.get(key + ".max_headroom", "-1"))
        if ratio and headroom_cap != "-1":
            reserve = min(reserve, watermark_bytes(headroom_cap, space["total_in_bytes"]))
        reserve = int(reserve)
        headroom = space["available_in_bytes"] - reserve
        required = plan.strategy != "split" or node_id in primary_sizes
        estimate = (1 + factor) * primary_sizes.get(node_id, 0)
        detail = {
            "node_id": node_id,
            "node_name": node.get("name", node_id),
            "disk_path": space.get("path"),
            "total_bytes": space["total_in_bytes"],
            "available_bytes": space["available_in_bytes"],
            "watermark_level": level,
            "watermark": watermark,
            "watermark_reserve_bytes": reserve,
            "headroom_bytes": headroom,
            "source_primary_store_bytes": primary_sizes.get(node_id, 0),
            "estimated_extra_store_bytes": estimate,
            "watermark_is_required": required,
        }
        capacity["nodes"].append(detail)
        if headroom <= 0:
            if required:
                blocked.append(detail)
            else:
                capacity["warnings"].append(
                    {
                        "code": "OTHER_NODE_WATERMARK",
                        "node_id": node_id,
                        "message": "non-source-primary node is above the disk watermark; ES may refuse replica allocation or relocation",
                    }
                )
        elif estimate and headroom <= estimate:
            capacity["warnings"].append(
                {
                    "code": "NODE_SPACE_ESTIMATE",
                    "node_id": node_id,
                    "message": "headroom is below the conservative local-primary space estimate; advisory only; monitor disk and recovery",
                }
            )
        free += max(headroom, 0)
    if blocked:
        labels = ", ".join(node["node_name"] for node in blocked)
        raise MigrationError(
            f"required data node(s) at or above the {level} disk watermark: {labels}", details=capacity
        )
    if free <= extra:
        capacity["warnings"].append(
            {
                "code": "CLUSTER_SPACE_ESTIMATE",
                "message": "cluster headroom is below the conservative copy estimate; advisory only; actual disk usage depends on hardlinks and recovery placement",
            }
        )
    added = (plan.source_shards + plan.target_shards) * (1 + replicas)
    if plan.strategy == "split":
        initial = plan.source_shards + plan.target_shards + 1
        added = plan.source_shards + plan.target_shards * (1 + replicas) + 1
        capacity["additional_shard_copies_initial"] = initial
        capacity["replica_policy"] = plan.replica_policy
    current = sum(health.get(key, 0) for key in ("active_shards", "unassigned_shards", "initializing_shards"))
    if current + added > int(config.get("cluster.max_shards_per_node", 1000)) * len(nodes):
        raise MigrationError("requested migration would exceed cluster shard capacity")
    capacity["additional_shard_copies"] = added
    return capacity
