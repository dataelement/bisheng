"""Beat heartbeat and per-node selfcheck broadcast (F001 T004, AC-39)."""

from bisheng.worker import selfcheck


class _FakeRedis:
    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, expiration=3600, enx=None):
        self.store[key] = value


def _use_redis(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(selfcheck, "get_redis_client_sync", lambda: fake)
    return fake


def test_beat_heartbeat_writes_timestamp_and_hostname(monkeypatch):
    fake = _use_redis(monkeypatch)
    monkeypatch.setattr(selfcheck.socket, "gethostname", lambda: "beat-a")
    selfcheck.write_beat_heartbeat.run(now=1000.0)

    value = fake.store[selfcheck.BEAT_HEARTBEAT_KEY]
    assert value["ts"] == 1000.0
    assert value["hostname"] == "beat-a"
    assert selfcheck.read_beat_heartbeat(now=1010.0) == {
        "alive": True,
        "age": 10.0,
        "hostname": "beat-a",
        "multiple": False,
        "hostnames": ["beat-a"],
    }


def test_beat_heartbeat_stale_and_missing(monkeypatch):
    _use_redis(monkeypatch)
    assert selfcheck.read_beat_heartbeat(now=1000.0)["alive"] is False

    monkeypatch.setattr(selfcheck.socket, "gethostname", lambda: "beat-a")
    selfcheck.write_beat_heartbeat.run(now=1000.0)
    state = selfcheck.read_beat_heartbeat(now=1000.0 + selfcheck.BEAT_STALE_SECONDS + 1)
    assert state["alive"] is False


def test_two_beats_writing_alternately_are_reported(monkeypatch):
    _use_redis(monkeypatch)
    for ts, host in ((1000.0, "beat-a"), (1005.0, "beat-b")):
        monkeypatch.setattr(selfcheck.socket, "gethostname", lambda h=host: h)
        selfcheck.write_beat_heartbeat.run(now=ts)
    state = selfcheck.read_beat_heartbeat(now=1010.0)
    assert state["multiple"] is True
    assert state["hostnames"] == ["beat-b", "beat-a"]


def test_restarted_beat_with_new_hostname_is_not_multiple(monkeypatch):
    _use_redis(monkeypatch)
    monkeypatch.setattr(selfcheck.socket, "gethostname", lambda: "old-container")
    selfcheck.write_beat_heartbeat.run(now=1000.0)
    monkeypatch.setattr(selfcheck.socket, "gethostname", lambda: "new-container")
    later = 1000.0 + selfcheck.BEAT_STALE_SECONDS + 60
    selfcheck.write_beat_heartbeat.run(now=later)
    assert selfcheck.read_beat_heartbeat(now=later + 1)["multiple"] is False


def test_beat_heartbeat_is_routed_to_default_queue_and_scheduled():
    from bisheng.worker import config

    task_name = "bisheng.worker.selfcheck.write_beat_heartbeat"
    assert config.task_routes["bisheng.worker.selfcheck.*"] == {"queue": "celery"}
    entry = next(e for e in config.beat_schedule.values() if e["task"] == task_name)
    assert entry["schedule"] == 30.0


def test_panel_command_runs_node_local_probe(monkeypatch):
    monkeypatch.setitem(selfcheck.NODE_PROBES, "fake", lambda: "fine")
    assert selfcheck.selfcheck_probe(None, item_id="fake") == {"ok": True, "detail": "fine"}


def test_panel_command_reports_probe_exception_and_unknown_item(monkeypatch):
    def boom():
        raise OSError("read-only file system")

    monkeypatch.setitem(selfcheck.NODE_PROBES, "fake", boom)
    result = selfcheck.selfcheck_probe(None, item_id="fake")
    assert result["ok"] is False and "read-only" in result["detail"]
    assert selfcheck.selfcheck_probe(None, item_id="nope")["ok"] is False


def test_data_dir_probe_writes_and_removes_file(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(selfcheck, "DATA_DIR", str(data_dir))
    assert selfcheck.run_node_probe("data_dir_writable")["ok"] is True
    assert list(data_dir.iterdir()) == []


def _broadcast_replies(monkeypatch, replies, alive=None):
    calls = []
    alive = [{node: {"ok": "pong"}} for reply in replies for node in reply] if alive is None else alive

    def fake_broadcast(command, arguments=None, reply=False, timeout=1.0, **kw):
        calls.append((command, arguments, reply, kw))
        return replies

    monkeypatch.setattr(selfcheck.bisheng_celery.control, "ping", lambda timeout=1.0: alive)
    monkeypatch.setattr(selfcheck.bisheng_celery.control, "broadcast", fake_broadcast)
    return calls


def test_broadcast_all_nodes_pass(monkeypatch):
    calls = _broadcast_replies(
        monkeypatch,
        [{"celery@node-1": {"ok": True, "detail": "ok"}}, {"celery@node-2": {"ok": True, "detail": "ok"}}],
    )
    result = selfcheck.broadcast_probe("data_dir_writable")
    # limit stops the wait as soon as every pinged node replied, instead of idling for the full timeout.
    assert calls == [
        (
            "selfcheck_probe",
            {"item_id": "data_dir_writable"},
            True,
            {"destination": ["celery@node-1", "celery@node-2"], "limit": 2},
        )
    ]
    assert result["ok"] is True
    assert result["failed_nodes"] == []
    assert set(result["nodes"]) == {"celery@node-1", "celery@node-2"}


def test_broadcast_any_node_failure_fails_with_node_name(monkeypatch):
    _broadcast_replies(
        monkeypatch,
        [
            {"celery@node-1": {"ok": True, "detail": "ok"}},
            {"celery@node-2": {"ok": False, "detail": "permission denied"}},
        ],
    )
    result = selfcheck.broadcast_probe("data_dir_writable")
    assert result["ok"] is False
    assert result["failed_nodes"] == ["celery@node-2"]
    assert "celery@node-2" in result["detail"] and "permission denied" in result["detail"]


def test_broadcast_without_replies_fails(monkeypatch):
    _broadcast_replies(monkeypatch, [])
    result = selfcheck.broadcast_probe("data_dir_writable", timeout=0.01)
    assert result["ok"] is False and result["nodes"] == {}


def test_broadcast_pinged_node_without_probe_reply_fails(monkeypatch):
    _broadcast_replies(monkeypatch, [], alive=[{"celery@node-1": {"ok": "pong"}}])
    result = selfcheck.broadcast_probe("data_dir_writable")
    assert result["ok"] is False
    assert result["failed_nodes"] == ["celery@node-1"]
