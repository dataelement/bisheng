"""F001 T016: model and system configuration checks (checklist domain MDL).

Every collaborator is a fake held by ``World``: model defaults, the repair diagnostics,
the model rows, the provider call and the workbench/system config readers. The tests pin
pass, fail and disabled for each check, that each model is called once per run, and that
no check writes config (pitfalls 1-3 in design §5).
"""

import json
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from bisheng.selfcheck.domain import registry
from bisheng.selfcheck.domain.checks import mdl
from test.selfcheck import CHECKLIST_DIR

RUN_ID = 31
PREFIX = "selfcheck_20261210000000ab01"


class World:
    def __init__(self):
        self.models = {
            1: SimpleNamespace(id=1, model_name="chat", model_type="llm", online=True, server_id=9),
            2: SimpleNamespace(id=2, model_name="bge", model_type="embedding", online=True, server_id=9),
            3: SimpleNamespace(id=3, model_name="rerank", model_type="rerank", online=True, server_id=9),
            4: SimpleNamespace(id=4, model_name="asr", model_type="asr", online=True, server_id=9),
            5: SimpleNamespace(id=5, model_name="tts", model_type="tts", online=True, server_id=9),
            6: SimpleNamespace(id=6, model_name="vision", model_type="llm", online=True, server_id=9),
        }
        self.configs = {
            "knowledge_llm": {"embedding_model_id": 2, "extract_title_model_id": 1, "qa_similar_model_id": 1},
            "assistant_llm": {"llm_list": [{"model_id": 1, "default": True}], "auto_llm": {"model_id": 1}},
            "evaluation_llm": {"model_id": 1},
            "workflow_llm": {"model_id": 1},
            "linsight_llm": {
                "models": [{"id": "1"}],
                "chat_default_model_id": "1",
                "linsight_default_model_id": "1",
                "asr_model": {"id": "4"},
                "tts_model": {"id": "5"},
                "image_read_model": {"id": "6"},
            },
        }
        self.status: dict[int, str] = {}  # model id -> diagnose status other than available
        self.fallback_blocked: set[str] = set()
        self.broken: dict[int, Exception] = {}
        self.calls: list[int] = []
        self.env = {
            "uns_support": ["pdf", "png", "jpg", "jpeg", "bmp"],
            "enable_etl4lm": True,
            "pro": True,
            "version": "3.2.0",
            "workflow": {"code_node_enabled": False},
            "enable_media_upload": True,
        }
        self.knowledge = SimpleNamespace(
            loader_provider="etl4lm",
            etl4lm=SimpleNamespace(url="http://etl", model_dump=lambda: {"url": "http://etl", "ocr_sdk_url": ""}),
            mineru_v4=SimpleNamespace(api_url="", api_key="", api_key_env=""),
            image_parser_enabled=True,
        )
        self.daily_fallback = False
        self.linsight_entry = True
        self.user_models = [SimpleNamespace(id="1")]
        self.children: list[int] = []
        self.diagnosed_tenants: list[int | None] = []
        self.tenant: int | None = None

    def references(self, key):
        config = self.configs[key]
        refs = []

        def add(slot, value):
            if value in (None, ""):
                return
            model = self.models.get(int(value))
            refs.append(
                {
                    "slot_key": slot,
                    "model_id": int(value),
                    "model_name": model.model_name if model else None,
                    "status": self.status.get(int(value), "available" if model else "missing"),
                }
            )

        if key == "knowledge_llm":
            for name in ("embedding_model_id", "extract_title_model_id", "qa_similar_model_id", "asr_model_id"):
                add(name, config.get(name))
        elif key == "assistant_llm":
            for item in config.get("llm_list") or []:
                add(f"llm_list.{item['model_id']}.model_id", item["model_id"])
            add("auto_llm.model_id", (config.get("auto_llm") or {}).get("model_id"))
        elif key in ("evaluation_llm", "workflow_llm"):
            add("model_id", config.get("model_id"))
        else:
            for item in config.get("models") or []:
                add(f"models.{item['id']}.id", item["id"])
            for name in ("linsight_default_model_id", "chat_default_model_id"):
                add(name, config.get(name))
            for name in ("asr_model", "tts_model", "chat_title_llm", "memory_llm", "image_read_model"):
                add(f"{name}.id", (config.get(name) or {}).get("id"))
        return refs


@pytest.fixture
def world(monkeypatch):
    w = World()
    mdl._runs.clear()

    async def aget_default(key, **kwargs):
        return SimpleNamespace(payload_json=json.dumps(w.configs[key]), fallback_blocked=key in w.fallback_blocked)

    async def diagnose(login_user=None):
        w.diagnosed_tenants.append(w.tenant)
        return {
            "tenant_id": w.tenant or 1,
            "sections": [
                {"key": key, "fallback_blocked": key in w.fallback_blocked, "references": w.references(key)}
                for key in w.configs
            ],
        }

    async def invoke_probe(model, params):
        w.calls.append(model.id)
        if model.id in w.broken:
            raise w.broken[model.id]

    async def model_by_id(model_id, **kwargs):
        return w.models.get(model_id)

    async def models_by_server(server_ids):
        return list(w.models.values())

    async def visible_servers(leaf_id, **kwargs):
        return [SimpleNamespace(id=9)]

    class Llm:
        def __init__(self, model_id):
            self.model_id = model_id

        async def ainvoke(self, messages):
            w.calls.append(("vision", self.model_id))
            if self.model_id in w.broken:
                raise w.broken[self.model_id]
            return SimpleNamespace(content="红色")

    async def get_bisheng_llm(model_id, **kwargs):
        return Llm(model_id)

    async def daily_meta():
        return SimpleNamespace(model_dump=lambda **kw: {}), False, 1, True, w.daily_fallback

    async def linsight_meta():
        return SimpleNamespace(linsight_entry=w.linsight_entry), False, 1, True

    async def other_meta():
        return None, False, 1, False

    async def get_knowledge():
        return w.knowledge

    @contextmanager
    def tenant_scope(tenant_id):
        w.tenant = tenant_id
        try:
            yield
        finally:
            w.tenant = None

    async def children():
        return w.children

    async def user_models(user_id):
        return w.user_models

    monkeypatch.setattr(mdl, "get_model_default_read_runtime", lambda: SimpleNamespace(aget_default=aget_default))
    monkeypatch.setattr(mdl, "diagnose_system_model_settings", diagnose)
    monkeypatch.setattr(
        mdl,
        "LLMService",
        SimpleNamespace(
            _invoke_model_probe=invoke_probe, acollect_visible_servers=visible_servers, get_bisheng_llm=get_bisheng_llm
        ),
    )
    monkeypatch.setattr(
        mdl, "LLMDao", SimpleNamespace(aget_model_by_id=model_by_id, aget_model_by_server_ids=models_by_server)
    )
    monkeypatch.setattr(mdl, "get_env", lambda: SimpleNamespace(data=w.env))
    monkeypatch.setattr(
        mdl,
        "WorkStationService",
        SimpleNamespace(
            get_daily_chat_config_with_meta=daily_meta,
            get_linsight_config_with_meta=linsight_meta,
            get_subscription_config_with_meta=other_meta,
            get_knowledge_space_config_with_meta=other_meta,
        ),
    )
    monkeypatch.setattr(
        mdl,
        "bisheng_settings",
        SimpleNamespace(
            async_get_knowledge=get_knowledge,
            multi_tenant=SimpleNamespace(enabled=False),
        ),
    )
    monkeypatch.setattr(mdl, "tenant_execution_scope", tenant_scope)
    monkeypatch.setattr(mdl, "TenantDao", SimpleNamespace(aget_children_ids_active=children))
    monkeypatch.setattr("bisheng.dsh.domain.services.model_catalog.user_workbench_models", user_models)
    monkeypatch.setattr("bisheng.dsh.domain.services.model_catalog.visible_workbench_models", user_models)
    return w


_run_ids = iter(range(RUN_ID, RUN_ID + 10_000))


def ctx(bot=True):
    """A fresh run per call, so cached model calls never leak between steps of one test."""
    cleanups = []
    return SimpleNamespace(
        run_id=next(_run_ids),
        prefix=PREFIX,
        bot=SimpleNamespace(user_id=7) if bot else None,
        cleanups=cleanups,
        register_cleanup=lambda kind, ref, fn: cleanups.append((kind, ref, fn)),
    )


async def run(check_id, context=None):
    outcome = await registry.get_check(check_id).fn(context or ctx())
    return outcome or registry.Outcome()


def test_registered_items_match_the_checklist_tier_level_and_group():
    registry.load_all()
    items = {i["id"]: i for i in json.loads((CHECKLIST_DIR / "checks.json").read_text(encoding="utf-8"))["items"]}
    mine = {s.id: s for s in registry.all_checks() if s.id.startswith("MDL-")}
    for check_id, spec in mine.items():
        item = items[check_id]
        assert (spec.tier, spec.level, spec.group, set(spec.needs)) == (
            item["tier"],
            item["level"],
            item["group"],
            set(item["needs"]),
        ), check_id
    required = {i for i, item in items.items() if i.startswith("MDL-") and item["level"] == "必备"}
    required -= {i for i in required if items[i]["tier"] not in registry.TIERS}
    assert required <= set(mine)


# ---- probes over model lists ------------------------------------------------


async def test_online_llm_passes_when_one_model_answers_and_lists_the_failures(world):
    world.models[7] = SimpleNamespace(id=7, model_name="dead", model_type="llm", online=True, server_id=9)
    world.broken[7] = RuntimeError("401")
    outcome = await run("MDL-003")
    assert outcome.status == "pass" and "2/3" in outcome.reason and "dead" in outcome.reason


async def test_online_llm_fails_when_every_model_fails_or_none_is_online(world):
    world.broken = {1: RuntimeError("401"), 6: RuntimeError("refused")}
    assert (await run("MDL-003")).status == "fail"
    for model in world.models.values():
        model.online = False
    outcome = await run("MDL-003")
    assert outcome.status == "fail" and "没有已上线" in outcome.reason


async def test_embedding_probe_and_rerank_disabled_without_models(world):
    assert (await run("MDL-004")).status == "pass"
    del world.models[3]
    assert (await run("MDL-022")).status == "disabled"


async def test_each_model_is_called_once_per_run_across_checks(world):
    context = ctx()
    for check_id in ("MDL-003", "MDL-008", "MDL-010", "MDL-011", "MDL-019", "MDL-024"):
        await run(check_id, context)
    assert world.calls.count(1) == 1


# ---- system model settings ----------------------------------------------------


async def test_system_model_settings_pass_and_report_invalid_or_empty_slots(world):
    assert (await run("MDL-005")).status == "pass"
    world.status[1] = "offline"
    world.configs["knowledge_llm"]["embedding_model_id"] = None
    outcome = await run("MDL-005")
    assert (
        outcome.status == "fail"
        and "已下线" in outcome.reason
        and "「知识库模型 → 默认 embedding 模型」没有选择模型" in outcome.reason
    )


async def test_system_model_settings_reads_every_active_child_when_multi_tenant(world, monkeypatch):
    monkeypatch.setattr(mdl.bisheng_settings, "multi_tenant", SimpleNamespace(enabled=True))
    world.children = [5, 6]
    assert (await run("MDL-005")).status == "pass"
    assert world.diagnosed_tenants == [None, 5, 6]


async def test_knowledge_embedding_required_and_probed(world):
    assert (await run("MDL-006")).status == "pass"
    world.broken[2] = RuntimeError("timeout")
    assert "调用失败" in (await run("MDL-006")).reason
    world.configs["knowledge_llm"]["embedding_model_id"] = None
    assert (await run("MDL-006")).status == "fail"


async def test_workbench_models_need_a_listed_default_and_user_visibility(world):
    assert (await run("MDL-008")).status == "pass"
    world.user_models = []
    assert "普通用户" in (await run("MDL-008")).reason
    world.configs["linsight_llm"]["chat_default_model_id"] = "2"
    assert "不在" in (await run("MDL-008")).reason
    world.configs["linsight_llm"]["models"] = []
    assert (await run("MDL-008")).status == "fail"


async def test_linsight_model_is_only_a_note_when_the_entry_is_off(world):
    assert (await run("MDL-009")).status == "pass"
    world.configs["linsight_llm"]["linsight_default_model_id"] = None
    assert (await run("MDL-009")).status == "fail"
    world.linsight_entry = False
    outcome = await run("MDL-009")
    assert outcome.status == "pass" and "入口已关闭" in outcome.reason


async def test_assistant_models_follow_visible_catalog_and_ignore_retired_list(world):
    assert (await run("MDL-010")).status == "pass"
    world.configs["assistant_llm"]["llm_list"] = []
    assert (await run("MDL-010")).status == "pass"
    world.user_models = []
    assert (await run("MDL-010")).status == "fail"


@pytest.mark.parametrize(
    ("check_id", "key", "field"),
    [
        ("MDL-011", "workflow_llm", "model_id"),
        ("MDL-019", "evaluation_llm", "model_id"),
        ("MDL-024", "knowledge_llm", "qa_similar_model_id"),
    ],
)
async def test_required_single_slots(world, check_id, key, field):
    assert (await run(check_id)).status == "pass"
    world.status[1] = "not_shared"
    assert "没有共享" in (await run(check_id)).reason
    world.configs[key][field] = None
    assert (await run(check_id)).status == "fail"


@pytest.mark.parametrize(
    ("check_id", "key", "field", "model_id"),
    [
        ("MDL-015", "knowledge_llm", "asr_model_id", 4),
        ("MDL-018", "assistant_llm", "auto_llm", {"model_id": 1}),
        ("MDL-026", "linsight_llm", "asr_model", {"id": "4"}),
        ("MDL-028", "linsight_llm", "tts_model", {"id": "5"}),
    ],
)
async def test_optional_slots_are_disabled_when_empty(world, check_id, key, field, model_id):
    world.configs[key][field] = model_id
    assert (await run(check_id)).status == "pass"
    target = 1 if field == "auto_llm" else 4 if "asr" in field else 5
    world.broken[target] = RuntimeError("bad key")
    assert (await run(check_id)).status == "fail"
    world.configs[key][field] = None
    assert (await run(check_id)).status == "disabled"


async def test_knowledge_asr_disabled_when_media_upload_is_off(world):
    world.env["enable_media_upload"] = False
    assert (await run("MDL-015")).status == "disabled"


async def test_abstract_model_disabled_when_both_switches_are_off(world):
    assert (await run("MDL-014")).status == "pass"
    world.configs["knowledge_llm"]["extract_title_model_id"] = None
    assert (await run("MDL-014")).status == "fail"
    world.configs["knowledge_llm"].update(abstract_enabled=False, auto_tag_enabled=False)
    assert (await run("MDL-014")).status == "disabled"


async def test_image_read_model_sends_an_image(world):
    assert (await run("MDL-016")).status == "pass"
    assert world.calls == [("vision", 6)]
    world.broken[6] = ValueError("image input not supported")
    assert "不接受图片" in (await run("MDL-016")).reason
    world.status[6] = "offline"
    assert (await run("MDL-016")).status == "fail"
    world.configs["linsight_llm"]["image_read_model"] = None
    assert (await run("MDL-016")).status == "disabled"


async def test_memory_model_falls_back_to_the_first_chat_model(world, monkeypatch):
    async def memory_config(enabled=True):
        return SimpleNamespace(auto_consolidation_enabled=enabled)

    monkeypatch.setattr(mdl, "aget_memory_config", memory_config)
    outcome = await run("MDL-017")
    assert outcome.status == "pass" and "第一个对话模型" in outcome.reason
    world.configs["linsight_llm"]["models"] = []
    assert (await run("MDL-017")).status == "fail"

    async def memory_off():
        return SimpleNamespace(auto_consolidation_enabled=False)

    monkeypatch.setattr(mdl, "aget_memory_config", memory_off)
    assert (await run("MDL-017")).status == "disabled"


async def test_chat_title_model_unset_is_a_note(world):
    outcome = await run("MDL-025")
    assert outcome.status == "pass" and "默认对话模型" in outcome.reason
    world.configs["linsight_llm"]["chat_title_llm"] = {"id": "6"}
    world.broken[6] = RuntimeError("down")
    assert (await run("MDL-025")).status == "fail"


async def test_realtime_asr_only_for_asr_rt_models(world):
    assert (await run("MDL-027")).status == "disabled"
    world.models[4].model_type = "asr_rt"
    outcome = await run("MDL-027")
    assert outcome.status == "pass" and "websocket_url" in outcome.reason


# ---- deployment and system config ---------------------------------------------


async def test_env_endpoint_reports_version_and_missing_fields(world):
    outcome = await run("MDL-001")
    assert outcome.status == "pass" and "3.2.0" in outcome.reason
    del world.env["workflow"]
    outcome = await run("MDL-001")
    assert outcome.status == "fail" and "workflow.code_node_enabled" in outcome.reason


async def test_document_parser(world):
    assert (await run("MDL-007")).status == "pass"
    world.env["uns_support"] = ["pdf"]
    assert (await run("MDL-007")).status == "fail"
    world.knowledge.image_parser_enabled = False
    world.env["enable_etl4lm"] = False
    outcome = await run("MDL-007")
    assert outcome.status == "pass" and "内置的文档解析" in outcome.reason


async def test_document_parser_needs_the_mineru_v4_key(world, monkeypatch):
    world.knowledge.loader_provider = "mineru_v4"
    world.knowledge.mineru_v4 = SimpleNamespace(api_url="http://mineru", api_key="", api_key_env="SELFCHECK_TEST_KEY")
    monkeypatch.delenv("SELFCHECK_TEST_KEY", raising=False)
    assert "knowledges.mineru_v4.api_key" in (await run("MDL-007")).reason
    monkeypatch.setenv("SELFCHECK_TEST_KEY", "k")  # deprecated env fallback still counts
    assert (await run("MDL-007")).status == "pass"
    monkeypatch.delenv("SELFCHECK_TEST_KEY")
    world.knowledge.mineru_v4.api_key = "k"
    assert (await run("MDL-007")).status == "pass"


async def test_etl4lm_parse(world, monkeypatch):
    import bisheng.knowledge.rag.pipeline.loader.etl4lm as etl

    class Loader:
        text = "BiSheng selfcheck"

        def __init__(self, **kwargs):
            assert kwargs["timeout"] == 60 and kwargs["file_path"].endswith(".pdf")

        def load(self):
            return [SimpleNamespace(page_content=Loader.text)]

    monkeypatch.setattr(etl, "Etl4lmLoader", Loader)
    assert (await run("MDL-002")).status == "pass"
    Loader.text = ""
    assert (await run("MDL-002")).status == "fail"
    world.knowledge.loader_provider = "mineru"
    assert (await run("MDL-002")).status == "disabled"


async def _parsed(raw):
    import yaml

    return yaml.safe_load(raw)


async def test_system_settings_yaml(world, monkeypatch):
    raw = "knowledges: {}\nenv: {office_url: 'http://office'}\nworkflow: {}\nlinsight: {}\n"
    rows = {"value": raw}

    async def aget_config(key):
        return SimpleNamespace(value=rows["value"])

    async def cached():
        import yaml

        return yaml.safe_load(raw)

    monkeypatch.setattr(mdl, "ConfigDao", SimpleNamespace(aget_config=aget_config))
    monkeypatch.setattr(mdl.bisheng_settings, "aget_all_config", cached, raising=False)
    assert (await run("MDL-012")).status == "pass"
    # The OnlyOffice placeholder of a fresh install is not a format error (INF-036/APP-004 cover office).
    rows["value"] = raw.replace("http://office", "http://IP:8701")
    monkeypatch.setattr(mdl.bisheng_settings, "aget_all_config", lambda: _parsed(rows["value"]), raising=False)
    assert (await run("MDL-012")).status == "pass"
    monkeypatch.setattr(mdl.bisheng_settings, "aget_all_config", cached, raising=False)
    rows["value"] = "knowledges: [unclosed"
    assert "YAML" in (await run("MDL-012")).reason
    rows["value"] = raw + "extra: 1\n"
    assert "缓存" in (await run("MDL-012")).reason


async def test_daily_chat_passes_on_the_result_of_ws_011():
    from bisheng.selfcheck.domain.services.run_executor import RunExecutor

    items = {i["id"]: i for i in json.loads((CHECKLIST_DIR / "checks.json").read_text(encoding="utf-8"))["items"]}
    spec = registry.get_check("MDL-020")
    assert set(spec.needs) == {"MDL-008", "WS-011"}
    outcome = await run("MDL-020")
    assert outcome.status == "pass"
    assert f"「{items['WS-011']['title']}」" in outcome.reason
    blocked = RunExecutor._blocked(spec, {"MDL-008": ("pass", None), "WS-011": ("fail", "x")}, None)
    assert blocked.status == "skip" and "WS-011" in blocked.reason


async def test_web_config_read(world, monkeypatch):
    async def ok(key):
        return None

    async def broken(key):
        raise RuntimeError("db down")

    monkeypatch.setattr(mdl, "ConfigDao", SimpleNamespace(aget_config=ok))
    assert (await run("MDL-029")).status == "pass"
    monkeypatch.setattr(mdl, "ConfigDao", SimpleNamespace(aget_config=broken))
    with pytest.raises(RuntimeError):
        await run("MDL-029")


async def test_workbench_pages_fail_on_the_builtin_fallback(world):
    assert (await run("MDL-013")).status == "pass"
    world.daily_fallback = True
    assert (await run("MDL-013")).status == "fail"


async def test_sensitive_words(world, monkeypatch):
    service = mdl.SensitiveWordPolicyService
    monkeypatch.setattr(service, "_is_bisheng_pro", classmethod(lambda cls: True))
    monkeypatch.setattr(service, "load_builtin_words", classmethod(lambda cls: ("bad",)))
    policies = {"workbench_chat": SimpleNamespace(enabled=True)}

    async def aget_policy(tenant_id, business_type, scope_type, scope_id):
        return policies.get(business_type)

    hits = {"value": [SimpleNamespace(word="bad", count=1)]}
    monkeypatch.setattr(mdl, "SensitiveWordPolicyDao", SimpleNamespace(aget_policy=aget_policy))
    monkeypatch.setattr(service, "_resolve_words", classmethod(lambda cls, p: ["bad"] if p else []))
    monkeypatch.setattr(
        service,
        "check_text",
        classmethod(lambda cls, t, b, text: SimpleNamespace(enabled=True, hits=hits["value"])),
    )
    outcome = await run("MDL-030")
    assert outcome.status == "pass" and "工作台对话" in outcome.reason
    hits["value"] = []
    assert (await run("MDL-030")).status == "fail"
    monkeypatch.setattr(service, "load_builtin_words", classmethod(lambda cls: ()))
    assert "words.txt" in (await run("MDL-030")).reason
    monkeypatch.setattr(service, "_is_bisheng_pro", classmethod(lambda cls: False))
    assert (await run("MDL-030")).status == "disabled"


# ---- smoke --------------------------------------------------------------------


async def test_config_save_validation_never_writes(world, monkeypatch):
    class Repository:
        writes = []

        async def aget_own(self, session, key):
            return SimpleNamespace(payload_json=json.dumps(world.configs[key])) if key == "workflow_llm" else None

        async def aread_slot_models(self, session, ids):
            return {i: world.models[i] for i in ids if i in world.models}

        async def aput(self, *args):
            Repository.writes.append(args)

    @asynccontextmanager
    async def session():
        yield object()

    monkeypatch.setattr(mdl, "ModelDefaultRepository", Repository)
    monkeypatch.setattr(mdl, "get_async_db_session", session)
    assert (await run("MDL-021")).status == "pass"
    world.models[1].online = False
    outcome = await run("MDL-021")
    assert outcome.status == "fail" and "工作流模型" in outcome.reason
    assert Repository.writes == []


class FakeFlows:
    def __init__(self):
        self.flows = {}
        self.variables = {}
        self.deleted = []

    async def create_workflow(self, request, user, flow):
        flow_id = f"f{len(self.flows) + 1}"
        self.flows[flow_id] = flow.name
        return SimpleNamespace(data=SimpleNamespace(id=flow_id, version_id=11))

    async def delete_workflow(self, request, user, flow_id):
        self.deleted.append(flow_id)
        self.flows.pop(flow_id)

    async def save(self, user, data):
        row = {"id": len(self.variables) + 1, **data.model_dump()}
        self.variables[row["id"]] = row
        return row

    async def list(self, user, flow_id, version_id=None, node_id=None, variable_name=None):
        return [row for row in self.variables.values() if row["flow_id"] == flow_id]

    async def delete(self, user, variable_id):
        if variable_id not in self.variables:
            raise HTTPException(404, "Variable not found")
        self.variables.pop(variable_id)


@pytest.fixture
def flows(monkeypatch):
    fake = FakeFlows()
    leftovers = []

    async def leftover(user_id):
        return list(leftovers)

    monkeypatch.setattr(mdl, "FlowService", fake)
    monkeypatch.setattr(mdl, "VariableService", fake)
    monkeypatch.setattr(mdl, "_leftover_form_workflows", leftover)
    fake.leftovers = leftovers
    return fake


async def test_form_variables_round_trip_and_cleanup(flows):
    flows.flows["old"] = "selfcheck_20261209000000ab01_formvar"
    flows.leftovers.append("old")
    context = ctx()
    assert (await run("MDL-031", context)).status == "pass"
    assert flows.deleted == ["old"] and flows.variables == {}
    (kind, ref, cleanup), *_ = context.cleanups
    assert (kind, ref) == ("workflow", f"{PREFIX}_formvar") and flows.flows == {"f1": ref}
    assert "软删除" in await cleanup()
    assert flows.flows == {}


async def test_form_variables_fail_when_the_saved_variable_is_not_listed(flows, monkeypatch):
    async def empty(*args, **kwargs):
        return []

    monkeypatch.setattr(flows, "list", empty)
    outcome = await run("MDL-031")
    assert outcome.status == "fail" and outcome.failed_step == "查询变量"
    assert flows.variables == {}
