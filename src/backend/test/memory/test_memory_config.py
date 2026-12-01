"""Memory runtime config: invalid values fall back to defaults and are reported."""

from bisheng.memory.domain.config import MemoryRuntimeConfig


def test_valid_values_are_kept():
    config, invalid = MemoryRuntimeConfig.parse(
        {"quiet_minutes": 30, "scan_interval_minutes": 5, "lock_ttl_minutes": 10, "default_timezone": "Asia/Taipei"}
    )
    assert invalid == []
    assert (config.quiet_minutes, config.scan_interval_minutes, config.lock_ttl_minutes) == (30, 5, 10)
    assert config.default_timezone == "Asia/Taipei"


def test_invalid_values_fall_back_to_defaults():
    raw = {
        "lock_ttl_minutes": 0,
        "scan_interval_minutes": -5,
        "resident_max_items": "many",
        "default_timezone": "Mars/Olympus",
        "auto_consolidation_enabled": "off",
    }
    config, invalid = MemoryRuntimeConfig.parse(raw)
    assert sorted(invalid) == ["default_timezone", "lock_ttl_minutes", "resident_max_items", "scan_interval_minutes"]
    default = MemoryRuntimeConfig()
    assert config.lock_ttl_minutes == default.lock_ttl_minutes
    assert config.scan_interval_minutes == default.scan_interval_minutes
    assert config.default_timezone == default.default_timezone
    assert config.auto_consolidation_enabled is False
    assert MemoryRuntimeConfig.from_mapping(raw) == config


def test_lock_shorter_than_one_model_call_is_rejected():
    assert MemoryRuntimeConfig.parse({"lock_ttl_minutes": 5})[1] == ["lock_ttl_minutes"]
