"""Retired keys leave the stored system config on boot; everything else stays byte-identical."""

from __future__ import annotations

import yaml

from bisheng.common.services.config_service import RETIRED_CONFIG_KEYS, ConfigService

# Shape of a pre-F087 install's stored config, as shown in the system-config page.
DB_CONFIG = """\
# 灵思模块相关配置
linsight:
  # 历史记录中工具消息的最大token，超过后需要总结下历史记录
  tool_buffer: 50000
  # 单个任务最大执行步骤数，防止死循环
  max_steps: 200
  # 生成SOP时，prompt里放的用户上传文件信息的数量
  max_file_num: 1
  # 默认模型请求的温度
  default_temperature: 1
  # react模式请求失败时，重试时的温度
  retry_temperature: 1
  max_knowledge_num: 1

  waiting_list_url: https://example.com/form
  # 拆分二级任务时读取文件内容的字符数，超过后会截断
  file_content_length: 5000
  max_file_content_num: 3

other:
  # same name in another section is not ours to remove
  tool_buffer: 7
"""


def test_retired_linsight_keys_and_their_comments_are_removed():
    merged, removed = ConfigService.remove_retired_config(DB_CONFIG)
    cfg = yaml.safe_load(merged)

    assert sorted(removed) == sorted(f"linsight.{k}" for k in RETIRED_CONFIG_KEYS["linsight"])
    assert set(cfg["linsight"]) == {"max_steps", "default_temperature", "waiting_list_url"}
    assert "历史记录中工具消息" not in merged
    assert "react模式请求失败" not in merged
    assert "拆分二级任务" not in merged


def test_live_values_and_other_sections_are_untouched():
    merged, _ = ConfigService.remove_retired_config(DB_CONFIG)
    cfg = yaml.safe_load(merged)

    # Stale-but-live operator values are not ours to change.
    assert cfg["linsight"]["max_steps"] == 200
    assert cfg["linsight"]["default_temperature"] == 1
    assert cfg["other"]["tool_buffer"] == 7
    assert "  # 单个任务最大执行步骤数，防止死循环\n  max_steps: 200\n" in merged


def test_clean_config_is_returned_unchanged():
    merged, _ = ConfigService.remove_retired_config(DB_CONFIG)
    again, removed = ConfigService.remove_retired_config(merged)

    assert removed == []
    assert again == merged


LEGACY_CONFIG = """\
# 默认模型
default_llm:
  model: gpt-4

llm_request:
  # 控制技能 LLM 组件模型访问的超时配置
  request_timeout: 600
  stream: false

system_login_method:
    allow_multi_login: true
    # sso
    gateway_login: false
    admin_username: admin

use_captcha: True
"""


def test_retired_sections_go_whole_and_legacy_indent_is_handled():
    merged, removed = ConfigService.remove_retired_config(LEGACY_CONFIG)
    cfg = yaml.safe_load(merged)

    assert set(removed) == {
        "default_llm",
        "llm_request",
        "system_login_method.gateway_login",
        "system_login_method.admin_username",
    }
    assert cfg == {"system_login_method": {"allow_multi_login": True}, "use_captcha": True}
    assert "# 默认模型" not in merged and "# sso" not in merged
    assert "\n\n\n" not in merged


def test_shipped_template_carries_no_retired_key():
    """Otherwise every boot would add the key back and remove it again."""
    from pathlib import Path

    shipped = (Path(__file__).parents[2] / "bisheng" / "initdb_config.yaml").read_text(encoding="utf-8")
    assert ConfigService.remove_retired_config(shipped)[1] == []
