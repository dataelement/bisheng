"""Optional group detection for the scope page (F001 T021, design decision 13, AC-16, AC-48).

Each group is driven through an "on" and an "off" configuration. Settings are a fake object and
the database / Celery readers are patched, so the tests pin the decision rules and the basis text.
"""

from types import SimpleNamespace as NS

import pytest

from bisheng.selfcheck.domain import checklist, groups

STATES = {groups.ON, groups.OFF, groups.JUDGE}


class FakeSettings:
    def __init__(self):
        self.multi_tenant = NS(enabled=False)
        self.database_url = "mysql+pymysql://root:x@mysql:3306/bisheng"
        self.knowledge_file_worker = NS(ocr_queue_enabled=False, fair_scheduler_enabled=False)
        self.telemetry_elasticsearch = NS(elasticsearch_url=None)
        self.open_api = NS(pat_enabled=True)
        self.app_runtime = NS(enabled=False)
        self.credit_billing = NS(enabled=False)
        self.db = {"env": {"office_url": "http://IP:8701"}, "linsight_invitation_code": False}
        self.password = NS(password_valid_period=0, login_error_time_window=0, max_error_times=0)
        self.info = NS(base_url="")
        self.knowledge = NS(version_management=NS(enabled=False))

    async def aget_all_config(self):
        return self.db

    async def aget_from_db(self, key):
        return self.db.get(key, {})

    async def get_password_conf(self):
        return self.password

    async def aget_intelligence_center_conf(self):
        return self.info

    async def async_get_knowledge(self):
        return self.knowledge


def _models(**slots):
    workbench = NS(image_read_model=None, asr_model=None, tts_model=None, chat_title_llm=None, memory_llm=None)
    knowledge = NS(asr_model_id=None, extract_title_model_id=None, abstract_enabled=True, auto_tag_enabled=True)
    assistant = NS(auto_llm=None)
    for name, value in slots.items():
        for target in (workbench, knowledge, assistant):
            if hasattr(target, name):
                setattr(target, name, value)
    return workbench, knowledge, assistant


@pytest.fixture
def env(monkeypatch):
    """Everything off: open-source edition, MySQL, one server, no optional configuration."""
    fake = FakeSettings()
    readers = NS(
        celery_hosts={"host-a"},
        pat_tenants=0,
        oauth2_clients=0,
        org_sync=0,
        web_search=[],
        image=[],
        mcp=0,
        finetune=0,
        rerank=0,
        menu_access=0,
        storage_quota=0,
        models=_models(),
    )

    async def preset_extras(tool_keys):
        return readers.web_search if "web_search" in tool_keys else readers.image

    def reader(name):
        async def read(*_args):
            return getattr(readers, name)

        return read

    monkeypatch.delenv("BISHENG_PRO", raising=False)
    monkeypatch.setattr(groups, "settings", fake)
    monkeypatch.setattr(groups, "_celery_hosts", reader("celery_hosts"))
    monkeypatch.setattr(groups, "_pat_tenant_count", reader("pat_tenants"))
    monkeypatch.setattr(groups, "_oauth2_client_count", reader("oauth2_clients"))
    monkeypatch.setattr(groups, "_org_sync_count", reader("org_sync"))
    monkeypatch.setattr(groups, "_preset_tool_extras", preset_extras)
    monkeypatch.setattr(groups, "_mcp_count", reader("mcp"))
    monkeypatch.setattr(groups, "_finetune_count", reader("finetune"))
    monkeypatch.setattr(groups, "_rerank_count", reader("rerank"))
    monkeypatch.setattr(groups, "_menu_access_count", reader("menu_access"))
    monkeypatch.setattr(groups, "_storage_quota_count", reader("storage_quota"))
    monkeypatch.setattr(groups, "_model_defaults", reader("models"))
    return NS(settings=fake, readers=readers)


async def _detect(key, origin="http://192.168.1.10:3001"):
    result = await groups.detect(key, origin)
    assert result["state"] in STATES
    assert result["basis"] and "探针" not in result["basis"] and "冒烟" not in result["basis"]
    return result


async def test_every_group_in_the_checklist_has_a_detector(env):
    keys = [group["key"] for group in checklist.groups()]
    assert set(keys) == set(groups.DETECTORS)
    result = await groups.detect_all("http://192.168.1.10:3001")
    assert set(result) == set(keys)


async def test_default_deployment_is_off_except_desktop(env):
    result = await groups.detect_all("http://192.168.1.10:3001")
    assert {key for key, value in result.items() if value["state"] == groups.ON} == set()
    assert result["desktop"]["state"] == groups.JUDGE


async def test_pro(env, monkeypatch):
    assert (await _detect("pro"))["state"] == groups.OFF
    monkeypatch.setenv("BISHENG_PRO", "true")
    result = await _detect("pro")
    assert result["state"] == groups.ON and "BISHENG_PRO" in result["basis"]


async def test_multi_tenant(env):
    assert (await _detect("multi_tenant"))["state"] == groups.OFF
    env.settings.multi_tenant.enabled = True
    result = await _detect("multi_tenant")
    assert result["state"] == groups.ON and "multi_tenant.enabled" in result["basis"]


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda e: setattr(e.settings, "database_url", "dm+dmPython://SYSDBA:x@dm:5236"), "达梦"),
        (lambda e: setattr(e.readers, "celery_hosts", {"host-a", "host-b"}), "2 台服务器"),
        (lambda e: setattr(e.settings.knowledge_file_worker, "ocr_queue_enabled", True), "OCR"),
        (lambda e: setattr(e.settings.telemetry_elasticsearch, "elasticsearch_url", "http://es2:9200"), "统计"),
    ],
    ids=["dm8", "multi_node", "ocr_queue", "telemetry_es"],
)
async def test_deployment_on(env, change, words):
    assert (await _detect("deployment"))["state"] == groups.OFF
    change(env)
    result = await _detect("deployment")
    assert result["state"] == groups.ON and words in result["basis"]


async def test_deployment_without_celery_answer_needs_judgement(env):
    env.readers.celery_hosts = None
    assert (await _detect("deployment"))["state"] == groups.JUDGE
    env.settings.knowledge_file_worker.ocr_queue_enabled = True
    assert (await _detect("deployment"))["state"] == groups.ON


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda e: setattr(e.readers, "pat_tenants", 2), "个人令牌"),
        (lambda e: setattr(e.readers, "oauth2_clients", 1), "OAuth2"),
        (lambda e: setattr(e.settings.app_runtime, "enabled", True), "app_runtime.enabled"),
        (lambda e: setattr(e.readers, "org_sync", 1), "组织同步"),
    ],
    ids=["pat", "oauth2", "app_runtime", "org_sync"],
)
async def test_integration_on(env, change, words):
    assert (await _detect("integration"))["state"] == groups.OFF
    change(env)
    result = await _detect("integration")
    assert result["state"] == groups.ON and words in result["basis"]


async def test_integration_pat_needs_the_deployment_switch(env):
    env.readers.pat_tenants = 3
    env.settings.open_api.pat_enabled = False
    assert (await _detect("integration"))["state"] == groups.OFF


async def test_desktop_always_needs_judgement(env):
    result = await _detect("desktop")
    assert result["state"] == groups.JUDGE


@pytest.mark.parametrize(
    "origin, state, words",
    [
        ("https://10.0.0.5", groups.ON, "HTTPS"),
        ("http://ai.example.com", groups.ON, "ai.example.com"),
        ("https://ai.example.com:8443", groups.ON, "HTTPS"),
        ("http://192.168.1.10:3001", groups.OFF, "192.168.1.10:3001"),
        ("http://localhost:3001", groups.OFF, "localhost:3001"),
        ("http://[::1]:3001", groups.OFF, "[::1]:3001"),
        ("", groups.JUDGE, "没有"),
    ],
)
async def test_network_entry_reads_the_browser_address(env, origin, state, words):
    result = await _detect("network_entry", origin)
    assert result["state"] == state and words in result["basis"]


@pytest.mark.parametrize(
    "change, words",
    [
        (
            lambda e: setattr(e.readers, "web_search", [{"type": "bing", "config": {"bing": {"api_key": "k"}}}]),
            "联网搜索",
        ),
        (
            lambda e: setattr(
                e.readers, "web_search", [{"type": "searXNG", "config": {"searXNG": {"server_url": "http://s"}}}]
            ),
            "联网搜索",
        ),
        (
            # No stored type: the search engine defaults to DeepSeek.
            lambda e: setattr(e.readers, "web_search", [{"config": {"deepseek": {"api_key": "k"}}}]),
            "联网搜索",
        ),
        (lambda e: setattr(e.readers, "image", [{"openai_api_key": "k", "model": "dall-e-3"}]), "图像生成"),
        (lambda e: setattr(e.readers, "mcp", 2), "MCP"),
    ],
    ids=["web_search_key", "web_search_searxng", "web_search_default_deepseek", "image", "mcp"],
)
async def test_external_services_on(env, change, words):
    assert (await _detect("external_services"))["state"] == groups.OFF
    change(env)
    result = await _detect("external_services")
    assert result["state"] == groups.ON and words in result["basis"]


async def test_external_services_ignores_blank_or_disabled_search(env):
    env.readers.web_search = [
        {"type": "bing", "config": {"bing": {"api_key": ""}}},
        {"enabled": False, "type": "bing", "config": {"bing": {"api_key": "k"}}},
    ]
    env.readers.image = [{"openai_api_key": "", "model": "dall-e-3"}]
    assert (await _detect("external_services"))["state"] == groups.OFF


async def test_channel(env):
    assert (await _detect("channel"))["state"] == groups.OFF
    env.settings.info.base_url = "http://info.example.com"
    result = await _detect("channel")
    assert result["state"] == groups.ON and "information_conf.base_url" in result["basis"]


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda e: setattr(e.readers, "finetune", 1), "微调"),
        (lambda e: e.settings.db["env"].update(office_url="http://10.0.0.8:8701"), "OnlyOffice"),
        (lambda e: e.settings.db.update(env={}, office_url="http://10.0.0.8:8701"), "OnlyOffice"),
    ],
    ids=["finetune", "office_in_env", "office_top_level"],
)
async def test_extra_components_on(env, change, words):
    assert (await _detect("extra_components"))["state"] == groups.OFF  # http://IP:8701 is the template value
    change(env)
    result = await _detect("extra_components")
    assert result["state"] == groups.ON and words in result["basis"]


@pytest.mark.parametrize(
    "slots, words",
    [
        ({"image_read_model": NS(id="5")}, "读图"),
        ({"tts_model": NS(id="6")}, "朗读"),
        ({"asr_model_id": 7}, "转写"),
        ({"auto_llm": NS(model_id=8)}, "助手画像"),
    ],
    ids=["image_read", "tts", "knowledge_asr", "assistant_auto"],
)
async def test_optional_models_on(env, slots, words):
    assert (await _detect("optional_models"))["state"] == groups.OFF
    env.readers.models = _models(**slots)
    result = await _detect("optional_models")
    assert result["state"] == groups.ON and words in result["basis"]


async def test_optional_models_rerank_and_empty_slot(env):
    env.readers.models = _models(chat_title_llm=NS(id=None), auto_llm=NS(model_id=None))
    assert (await _detect("optional_models"))["state"] == groups.OFF
    env.readers.rerank = 1
    result = await _detect("optional_models")
    assert result["state"] == groups.ON and "Rerank" in result["basis"]


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda e: setattr(e.settings.password, "password_valid_period", 90), "密码"),
        (lambda e: setattr(e.settings.password, "max_error_times", 5), "密码"),
        (lambda e: setattr(e.readers, "menu_access", 1), "菜单权限申请"),
        (lambda e: setattr(e.readers, "models", _models(extract_title_model_id=3)), "摘要"),
        (lambda e: setattr(e.settings.knowledge.version_management, "enabled", True), "版本管理"),
        (lambda e: e.settings.db.update(linsight_invitation_code=True), "邀请码"),
        (lambda e: setattr(e.settings.knowledge_file_worker, "fair_scheduler_enabled", True), "公平调度"),
    ],
    ids=["password_period", "password_lockout", "menu_access", "abstract", "version", "invite", "fair"],
)
async def test_default_off_switches_on(env, change, words):
    assert (await _detect("default_off"))["state"] == groups.OFF
    change(env)
    result = await _detect("default_off")
    assert result["state"] == groups.ON and words in result["basis"]


async def test_default_off_summary_switch_without_model_stays_off(env):
    env.readers.models = _models(abstract_enabled=True, auto_tag_enabled=True, extract_title_model_id=None)
    assert (await _detect("default_off"))["state"] == groups.OFF
    env.readers.models = _models(abstract_enabled=False, auto_tag_enabled=False, extract_title_model_id=3)
    assert (await _detect("default_off"))["state"] == groups.OFF


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda e: setattr(e.settings.credit_billing, "enabled", True), "credit_billing.enabled"),
        (lambda e: setattr(e.readers, "storage_quota", 2), "存储额度"),
    ],
    ids=["credits", "storage"],
)
async def test_credits_quota_on(env, change, words):
    assert (await _detect("credits_quota"))["state"] == groups.OFF
    change(env)
    result = await _detect("credits_quota")
    assert result["state"] == groups.ON and words in result["basis"]


async def test_a_failing_reader_turns_only_its_group_into_needs_judgement(env, monkeypatch):
    async def broken(*_args):
        raise RuntimeError("db down")

    monkeypatch.setattr(groups, "_mcp_count", broken)
    result = await groups.detect_all("http://192.168.1.10:3001")
    assert result["external_services"]["state"] == groups.JUDGE
    assert "db down" not in result["external_services"]["basis"]
    assert result["multi_tenant"]["state"] == groups.OFF


def test_page_origin_prefers_origin_then_referer():
    from starlette.requests import Request

    from bisheng.selfcheck.api.endpoints.runs import _page_origin

    def request(headers):
        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        return Request({"type": "http", "headers": raw, "method": "GET", "path": "/"})

    assert _page_origin(request({"Origin": "https://ai.example.com"})) == "https://ai.example.com"
    referer = {"Referer": "https://ai.example.com/admin/selfcheck?x=1"}
    assert _page_origin(request(referer)) == "https://ai.example.com"
    assert _page_origin(request({"Origin": "null", **referer})) == "https://ai.example.com"
    assert _page_origin(request({})) == ""
    assert _page_origin(request({"Referer": "javascript:alert(1)"})) == ""
