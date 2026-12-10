# ruff: noqa: RUF001  # the sample copies the full-width punctuation of the real initdb_config comments
"""F001 AC-13/AC-14: the setup guide writes system settings key by key.

The system config is one YAML text row (``initdb_config``) whose Chinese
comments are the documentation administrators read on the system-config page.
The guide may change only whitelisted leaf keys, addressed by dotted path, and
every other byte of the row must survive the write (design decision 9).

Interface fixed here for T007:
``bisheng.onboarding.domain.services.settings_merge.merge_settings(updates, operator)``
- ``updates``: ``{"password_conf.max_error_times": 5, ...}``, dotted leaf paths;
- reads and writes the row through ``ConfigDao.get_config`` / ``ConfigDao.insert_config``;
- deletes the Redis cache ``config:initdb_config`` through the module-level
  ``get_redis_client_sync``;
- records one audit row with the ``/settings/save`` event type;
- raises ``OnboardingSettingKeyNotAllowedError`` (28205) for any key outside the
  whitelist, before anything is written.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml

from bisheng.api.services.audit_log import AuditLogService
from bisheng.common.errcode.selfcheck import OnboardingSettingKeyNotAllowedError
from bisheng.common.models.config import ConfigDao, ConfigKeyEnum
from bisheng.onboarding.domain.services import settings_merge

OPERATOR = SimpleNamespace(user_id=1, user_name="admin")

SAMPLE = """\
knowledges: # 知识库相关配置
  loader_provider: "etl4lm" # 文档解析模型提供商，默认为etl4lm
  etl4lm:
    # 文档解析模型服务配置，包括OCR、版式分析、表格识别、公式识别等
    url: ""  # http://192.168.106.12:8180/v1/etl4llm/predict
    timeout: 600
    request_kwargs: {}

# 新建部门业务 ID 的前缀，默认生成 BS@<随机串>。
dept_id_prefix: "BS"

# 密码安全相关配置
password_conf:
  # 密码超过X天必须进行修改, 登录提示重新修改密码。大于0策略才生效
  password_valid_period: 200
  # 最大错误次数，超过后会封禁用户，大于0时生效
  max_error_times: 0

# 登陆页面是否需要输入验证码，可设置为True或False
use_captcha: True

# 会话窗口底部提示文案
dialog_tips:
  "内容由AI生成，仅供参考！"

env:
  office_url: http://IP:8701 # onlyoffice 组件地址，需要浏览器能直接访问
  # 是否开启注册
  enable_registration: true
  # 前端上传文件的最大限制，单位MB
  uploaded_files_maximum_size: 50
"""

UPDATES = {
    "use_captcha": False,
    "env.enable_registration": False,
    "password_conf.max_error_times": 5,
    "knowledges.etl4lm.url": "http://etl4lm:8180/v1/etl4llm/predict",
}


@pytest.fixture
def store(monkeypatch):
    row = SimpleNamespace(key=ConfigKeyEnum.INIT_DB.value, value=SAMPLE)
    saved, audits = [], []
    redis = MagicMock()

    def get_config(key):
        assert key == ConfigKeyEnum.INIT_DB
        return row

    monkeypatch.setattr(ConfigDao, "get_config", get_config)
    monkeypatch.setattr(ConfigDao, "insert_config", lambda cfg: saved.append(cfg.value) or cfg)
    monkeypatch.setattr(AuditLogService, "record", lambda **kw: audits.append(kw))
    monkeypatch.setattr(settings_merge, "get_redis_client_sync", lambda: redis)
    return SimpleNamespace(row=row, saved=saved, audits=audits, redis=redis)


def _line_of(text: str, needle: str) -> int:
    hits = [i for i, line in enumerate(text.splitlines()) if needle in line]
    assert len(hits) == 1, needle
    return hits[0]


def test_merge_changes_only_the_target_lines(store):
    settings_merge.merge_settings(dict(UPDATES), OPERATOR)

    assert len(store.saved) == 1
    new = store.saved[0]
    old_lines, new_lines = SAMPLE.splitlines(), new.splitlines()

    # Comments, blank lines, key order and every untouched key stay byte-for-byte.
    assert len(new_lines) == len(old_lines)
    changed = {i for i, (a, b) in enumerate(zip(old_lines, new_lines, strict=True)) if a != b}
    expected = {
        _line_of(SAMPLE, "use_captcha:"),
        _line_of(SAMPLE, "enable_registration:"),
        _line_of(SAMPLE, "max_error_times:"),
        _line_of(SAMPLE, "    url:"),
    }
    assert changed == expected

    # An inline comment on a changed key is kept.
    assert "# http://192.168.106.12:8180/v1/etl4llm/predict" in new_lines[_line_of(SAMPLE, "    url:")]

    want = yaml.safe_load(SAMPLE)
    want["use_captcha"] = False
    want["env"]["enable_registration"] = False
    want["password_conf"]["max_error_times"] = 5
    want["knowledges"]["etl4lm"]["url"] = "http://etl4lm:8180/v1/etl4llm/predict"
    assert yaml.safe_load(new) == want


def test_merge_clears_cache_and_writes_one_audit_row(store):
    settings_merge.merge_settings({"use_captcha": False}, OPERATOR)

    store.redis.delete.assert_called_once_with("config:initdb_config")
    assert len(store.audits) == 1
    audit = store.audits[0]
    assert (audit["event_type"], audit["operator_id"], audit["operator_name"]) == ("update_system_settings", 1, "admin")


@pytest.mark.parametrize("bad_key", ["dept_id_prefix", "password_conf", "not_a_setting"])
def test_key_outside_whitelist_is_rejected_before_writing(store, bad_key):
    with pytest.raises(OnboardingSettingKeyNotAllowedError) as exc:
        settings_merge.merge_settings({"use_captcha": False, bad_key: "x"}, OPERATOR)

    assert exc.value.code == 28205
    assert store.saved == []
    assert store.audits == []
    store.redis.delete.assert_not_called()
    assert store.row.value == SAMPLE


def test_empty_value_and_missing_key_are_written(store):
    store.row.value = "env:\n  office_url:\n  show: True # keep\n"
    settings_merge.merge_settings({"env.office_url": "http://oo:8701", "office_jwt_secret": "s"}, OPERATOR)

    new = store.saved[0]
    assert yaml.safe_load(new) == {"env": {"office_url": "http://oo:8701", "show": True}, "office_jwt_secret": "s"}
    assert "# keep" in new


@pytest.mark.parametrize("value", [1.5, {"a": 1}, [1]])
def test_non_scalar_or_float_value_is_rejected(store, value):
    with pytest.raises(OnboardingSettingKeyNotAllowedError):
        settings_merge.merge_settings({"password_conf.max_error_times": value}, OPERATOR)
    assert store.saved == []


def test_read_returns_stored_values_and_hides_secrets(store):
    values = settings_merge.read_settings()
    assert set(values) == settings_merge.ALLOWED_KEYS - settings_merge.SECRET_KEYS
    assert values["knowledges.loader_provider"] == "etl4lm"
    assert values["use_captcha"] is True
    assert values["password_conf.max_error_times"] == 0
    assert values["env.enable_registration"] is True
    assert values["knowledges.mineru.url"] is None
