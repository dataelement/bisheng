"""Account availability is enforced alongside resource visibility permission.

F006: a tool or skill is *opened* for a user when its usage mode is auto, or the
user switched it on, or the user never switched it and the mode is default.
"""

from typing import Literal

from bisheng.tool.domain.repositories.user_availability import UserToolAvailabilityRepository

UsageMode = Literal["optional", "default", "auto"]

# Tenants whose upgrade backfill is done. ``done`` is terminal, so caching it is multi-node safe.
_MIGRATED_TENANTS: set[int] = set()


def usage_mode_of(row) -> UsageMode:
    """Both flags set reads as auto (writers keep them exclusive)."""
    if getattr(row, "auto_enabled", 0):
        return "auto"
    if getattr(row, "default_checked", 0):
        return "default"
    return "optional"


def is_opened(mode: UsageMode, explicit: bool | None, migrated: bool = True) -> bool:
    if mode == "auto":
        return True
    if not migrated:
        # Before this tenant's backfill finishes, keep the old meaning: no record is on (C8).
        return explicit is not False
    if explicit is not None:
        return explicit
    return mode == "default"


async def _aread_marker(tenant_id: int) -> str | None:
    """The tenant's backfill phase; S1's reader owns the marker format."""
    from bisheng.workstation.domain.services.capability_usage_mode_backfill import read_marker_phase

    return await read_marker_phase(tenant_id)


def _read_marker_sync(tenant_id: int) -> str | None:
    from bisheng.workstation.domain.services.capability_usage_mode_backfill import read_marker_phase_sync

    return read_marker_phase_sync(tenant_id)


async def ausage_modes_migrated(tenant_id: int | None) -> bool:
    """Whether ``tenant_id``'s upgrade backfill is done; before that, readers keep the old meaning."""
    if not tenant_id:
        return False
    if tenant_id not in _MIGRATED_TENANTS and await _aread_marker(tenant_id) == "done":
        _MIGRATED_TENANTS.add(tenant_id)
    return tenant_id in _MIGRATED_TENANTS


async def ausage_modes_writable(tenant_id: int | None) -> bool:
    """Phase A has committed; before that an admin's change would be overwritten by it (AC-14)."""
    if not tenant_id:
        return False
    return tenant_id in _MIGRATED_TENANTS or await _aread_marker(tenant_id) in ("modes", "cleaned", "done")


def usage_modes_migrated_sync(tenant_id: int | None) -> bool:
    if not tenant_id:
        return False
    if tenant_id not in _MIGRATED_TENANTS and _read_marker_sync(tenant_id) == "done":
        _MIGRATED_TENANTS.add(tenant_id)
    return tenant_id in _MIGRATED_TENANTS


def manages_availability(tool) -> bool:
    return getattr(tool, "is_preset", None) in (0, 1, 2) and bool(getattr(tool, "id", None))


def uses_account_availability(app_type) -> bool:
    """Personal Chat and Work preferences are separate from published applications."""
    return app_type in ("daily_chat", "linsight", "dsh_desktop")


def _current_tenant_id():
    from bisheng.core.context.tenant import get_current_tenant_id

    return get_current_tenant_id()


class UserToolAvailabilityService:
    """A user's personal on/off switch for a tool, read together with the group's usage mode."""

    def __init__(self, user_id: int, repository=None):
        self.user_id = user_id
        self.repository = repository or UserToolAvailabilityRepository()

    async def explicit_states(self) -> dict[int, bool]:
        return await self.repository.explicit_states(self.user_id)

    def explicit_states_sync(self) -> dict[int, bool]:
        return self.repository.explicit_states_sync(self.user_id)

    async def opened_ids(self, tools, groups) -> set[int]:
        """``groups`` maps group id to its row; one query for the switches, one for the marker."""
        managed = [tool for tool in tools if manages_availability(tool)]
        if not managed:
            return set()
        explicit = await self.explicit_states()
        migrated = await ausage_modes_migrated(_current_tenant_id())
        return {
            tool.id
            for tool in managed
            if (group := groups.get(tool.type)) is not None
            and is_opened(usage_mode_of(group), explicit.get(tool.id), migrated)
        }

    async def ensure_opened(self, tool_id: int, group):
        mode = usage_mode_of(group)
        if mode == "auto":
            return
        explicit = (await self.explicit_states()).get(tool_id)
        if not is_opened(mode, explicit, await ausage_modes_migrated(_current_tenant_id())):
            raise PermissionError("Tool is turned off for this account")

    def is_opened_sync(self, tool_id: int, group, explicit: dict[int, bool] | None = None, migrated=None) -> bool:
        """Batch callers pass ``explicit`` and ``migrated`` read once for all tools."""
        mode = usage_mode_of(group)
        if mode == "auto":
            return True
        if explicit is None:
            explicit = self.explicit_states_sync()
        if migrated is None:
            migrated = usage_modes_migrated_sync(_current_tenant_id())
        return is_opened(mode, explicit.get(tool_id), migrated)

    def ensure_opened_sync(self, tool_id: int, group):
        if not self.is_opened_sync(tool_id, group):
            raise PermissionError("Tool is turned off for this account")

    async def save(self, tool_id: int, enabled: bool):
        await self.repository.save(self.user_id, tool_id, enabled)
