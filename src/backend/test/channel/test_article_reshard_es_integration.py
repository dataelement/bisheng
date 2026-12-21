"""Opt-in destructive tests, restricted to this task's disposable ES cluster."""

import os
import re

import pytest
from elasticsearch import AsyncElasticsearch

from scripts.article_reshard_plan import LOGICAL_INDEX, MigrationError
from scripts.article_reshard_runtime import run_migration

pytestmark = pytest.mark.skipif(
    not os.getenv("ARTICLE_RESHARD_TEST_ES_URL"), reason="requires the dedicated disposable two-node ES cluster"
)


@pytest.fixture
async def real_es():
    async with AsyncElasticsearch(os.environ["ARTICLE_RESHARD_TEST_ES_URL"], request_timeout=30) as es:
        info = await es.info()
        assert info["cluster_name"] == "codex-article-staged-20261211", "refuse non-test cluster"
        assert info["version"]["number"] == "8.12.0"
        indices = await es.indices.get(index="*")
        for name in indices:
            assert name in {LOGICAL_INDEX, "articles-old"} or re.fullmatch(
                r"channel_articles__(?:lock|backup|reshard)_[a-f0-9]{32}", name
            ), "refuse to delete an unrelated index"
        for name in indices:
            await es.indices.delete(index=name)
        yield es


async def seed(es, *, alias=False):
    name = "articles-old" if alias else LOGICAL_INDEX
    await es.indices.create(
        index=name,
        settings={
            "number_of_shards": 1,
            "number_of_replicas": 1,
            "refresh_interval": "-1",
            "analysis": {
                "analyzer": {"article_grams": {"tokenizer": "article_grams"}},
                "tokenizer": {"article_grams": {"type": "ngram", "min_gram": 2, "max_gram": 3}},
            },
        },
        mappings={
            "properties": {
                "title": {"type": "text", "analyzer": "article_grams"},
                "body": {"type": "text", "index": False},
            }
        },
        aliases={LOGICAL_INDEX: {}} if alias else {},
    )
    health = await es.cluster.health(index=name, wait_for_status="green", timeout="30s")
    assert health["status"] == "green" and not health["timed_out"]
    operations = []
    for number in range(25):
        operations.extend(
            [
                {"index": {"_index": name, "_id": str(number), "routing": f"route-{number % 4}"}},
                {"title": f"article-{number}", "body": f"body-{number}-" * 100},
            ]
        )
    assert not (await es.bulk(operations=operations, refresh=True))["errors"]
    await es.index(index=name, id="late", document={"title": "late article", "body": "not refreshed"})
    return name


@pytest.mark.parametrize("alias,verification", [(False, "native"), (True, "native"), (False, "full")])
async def test_real_split_stages_zero_replicas_then_recovers_one_per_primary(real_es, alias, verification):
    es = real_es
    source = await seed(es, alias=alias)
    original_clone, original_split = es.indices.clone, es.indices.split
    original_settings, original_aliases = es.indices.put_settings, es.indices.update_aliases
    observed = []

    async def clone(**kwargs):
        assert kwargs["settings"]["index.number_of_replicas"] == 0
        assert kwargs["settings"]["index.auto_expand_replicas"] == "false"
        observed.append("clone_zero")
        return await original_clone(**kwargs)

    async def split(**kwargs):
        assert kwargs["settings"]["index.number_of_replicas"] == 0
        observed.append("split_zero")
        return await original_split(**kwargs)

    async def settings(**kwargs):
        if "number_of_replicas" in kwargs["body"]["index"]:
            name = kwargs["index"]
            current = (await es.indices.get(index=name))[name]
            assert current["settings"]["index"]["number_of_replicas"] == "0"
            assert current["mappings"]["_meta"]["bisheng_article_reshard"]["phase"] == "TARGET_VERIFIED"
            assert (await es.count(index=name))["count"] == 26
            assert kwargs["body"]["index"]["number_of_replicas"] == 1
            observed.append("restore_one")
        return await original_settings(**kwargs)

    async def cutover(**kwargs):
        target = next(action["add"]["index"] for action in kwargs["actions"] if "add" in action)
        health = await es.cluster.health(index=target)
        assert health["status"] == "green" and health["active_primary_shards"] == 3 and health["active_shards"] == 6
        assert not health["initializing_shards"] and not health["relocating_shards"]
        observed.append("cutover_green")
        return await original_aliases(**kwargs)

    async def forbid_scan(**kwargs):
        raise AssertionError("native verification cannot scan bodies or reindex")

    es.indices.clone, es.indices.split = clone, split
    es.indices.put_settings, es.indices.update_aliases = settings, cutover
    es.reindex = forbid_scan
    if verification == "native":
        es.search = forbid_scan
    result = await run_migration(
        es,
        3,
        apply=True,
        writers_paused=True,
        run_id=f"real-{alias}-{verification}".lower(),
        verification=verification,
        poll_seconds=0.1,
        timeout_seconds=30,
    )
    assert result["mode"] == "complete" and result["documents"] == 26
    assert observed == ["clone_zero", "split_zero", "restore_one", "cutover_green"]
    backup = (await es.indices.get(index=result["backup"]))[result["backup"]]["settings"]["index"]
    assert backup["number_of_replicas"] == "0" and backup["blocks"]["write"] == "true"
    assert (await es.count(index=result["backup"]))["count"] == 26
    assert (source in await es.indices.get(index=source)) == alias
    await es.index(index=LOGICAL_INDEX, id="crud", document={"title": "created"}, refresh=True)
    await es.update(index=LOGICAL_INDEX, id="crud", doc={"title": "updated"}, refresh=True)
    assert (await es.get(index=LOGICAL_INDEX, id="crud"))["_source"]["title"] == "updated"
    await es.delete(index=LOGICAL_INDEX, id="crud", refresh=True)
    assert (await es.count(index=LOGICAL_INDEX))["count"] == 26
    assert (await run_migration(es, 3, status=True, run_id=result["run_id"]))["phase"] == "COMPLETE"
    assert (await run_migration(es, 3, run_id="next"))["mode"] == "noop"


async def test_real_replica_allocation_failure_never_removes_source(real_es):
    es = real_es
    source = await seed(es)
    original_settings = es.indices.put_settings

    async def settings(**kwargs):
        if "number_of_replicas" in kwargs["body"]["index"]:
            await original_settings(
                index=kwargs["index"], body={"index.routing.allocation.require._name": "codex-no-such-node"}
            )
        return await original_settings(**kwargs)

    es.indices.put_settings = settings
    with pytest.raises(MigrationError, match="recovery observation timed out"):
        await run_migration(
            es, 3, apply=True, writers_paused=True, run_id="real-replica-fail", poll_seconds=0.1, timeout_seconds=2
        )
    status = await run_migration(es, 3, status=True, run_id="real-replica-fail")
    assert status["phase"] == "REPLICA_RESTORING" and status["write_block"]
    assert list(await es.indices.get(index=LOGICAL_INDEX)) == [source]
    assert (await es.count(index=status["backup"]))["count"] == 26
    assert (await es.cluster.health(index=status["target"]))["status"] == "yellow"
    for name in (source, status["backup"], status["target"]):
        assert (await es.indices.get(index=name))[name]["settings"]["index"]["blocks"]["write"] == "true"


async def test_real_dry_run_does_not_create_artifacts_or_block_source(real_es):
    es = real_es
    source = await seed(es)
    before = (await es.indices.get(index=source))[source]
    result = await run_migration(es, 3, run_id="real-read-only")
    assert result["mode"] == "dry_run"
    assert result["capacity"]["additional_shard_copies_initial"] == 5
    assert result["capacity"]["additional_shard_copies"] == 8
    assert (await es.indices.get(index=source))[source] == before
    assert set(await es.indices.get(index="*")) == {source}
