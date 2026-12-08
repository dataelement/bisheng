"""Legacy deployment schedules must not keep running retired preference cleanup."""

from bisheng.core.config.settings import CeleryConf


def test_legacy_admin_scope_cleanup_is_removed_from_schedule():
    value = CeleryConf(beat_schedule={"admin_scope_cleanup": {"task": "retired", "schedule": 600}})
    assert "admin_scope_cleanup" not in value.beat_schedule
