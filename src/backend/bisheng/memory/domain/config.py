"""Deployment-level memory parameters (design decision 19).

Read from the database runtime config key ``memory``; ``aget_from_db`` returns an
empty dict for a missing key, so every default lives here in code.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from loguru import logger

# Smallest accepted value per integer field; anything below falls back to the default.
# The lock must outlive one model call (CONSOLIDATE_TIMEOUT_SECONDS = 5 min), or every
# run would lose it before committing.
_MIN = {"scan_interval_minutes": 1, "lock_ttl_minutes": 6}


@dataclass(frozen=True)
class MemoryRuntimeConfig:
    resident_max_items: int = 60
    resident_max_chars: int = 6000
    experience_max_items: int = 20
    experience_max_chars: int = 2000
    quiet_minutes: int = 480
    scan_interval_minutes: int = 5
    lock_ttl_minutes: int = 10
    default_timezone: str = "Asia/Shanghai"
    auto_consolidation_enabled: bool = True

    @classmethod
    def parse(cls, raw: dict | None) -> tuple[MemoryRuntimeConfig, list[str]]:
        """The config with invalid values replaced by defaults, and the invalid field names."""
        raw = raw if isinstance(raw, dict) else {}
        values, invalid = {}, []
        for f in fields(cls):
            if f.name not in raw or raw[f.name] is None:
                continue
            try:
                values[f.name] = _validate(f.name, _cast(f.default, raw[f.name]))
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                invalid.append(f.name)
        return cls(**values), invalid

    @classmethod
    def from_mapping(cls, raw: dict | None) -> MemoryRuntimeConfig:
        config, invalid = cls.parse(raw)
        for name in invalid:
            logger.warning("memory config {}={!r} is invalid; using default {!r}", name, raw[name], getattr(cls, name))
        return config


def _validate(name: str, value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value < _MIN.get(name, 0):
        raise ValueError(f"{name} must be at least {_MIN.get(name, 0)}")
    if name == "default_timezone":
        ZoneInfo(value)  # raises on an unknown zone
    return value


def _cast(default, value):
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, int):
        return int(value)
    return str(value)


async def aget_memory_config() -> MemoryRuntimeConfig:
    from bisheng.common.services.config_service import settings

    return MemoryRuntimeConfig.from_mapping(await settings.aget_from_db("memory"))


def get_memory_config() -> MemoryRuntimeConfig:
    from bisheng.common.services.config_service import settings

    return MemoryRuntimeConfig.from_mapping(settings.get_from_db("memory"))
