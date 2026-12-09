"""覆盖 AC: AC-02, AC-03, AC-38, AC-40: incomplete ES reads cannot replace a day."""

from copy import deepcopy
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bisheng.telemetry.domain.mid_table import client_usage
from bisheng.telemetry.domain.repositories.client_usage_raw import ClientUsageRawRepository

FAILURES = [{"timed_out": True}, {"timed_out": False, "_shards": {"failed": 1}}]


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("has_rows", [False, True])
@pytest.mark.parametrize("later_page", [False, True])
def test_incomplete_partition_scan_never_starts_bulk(monkeypatch, failure, has_rows, later_page):
    good = [{"_id": f"old-{i}", "sort": [f"old-{i:04}"]} for i in range(1000)]
    bad = {**deepcopy(failure), "hits": {"hits": [{"_id": "omitted", "sort": ["z"]}] if has_rows else []}}
    pages = ([{"hits": {"hits": good}}] if later_page else []) + [bad, {"hits": {"hits": []}}]
    client = SimpleNamespace(indices=SimpleNamespace(refresh=MagicMock()), search=MagicMock(side_effect=pages))
    table = client_usage.ClientActivityUsageTable.model_construct()
    table._es_client_sync = client
    bulk = MagicMock()
    monkeypatch.setattr(client_usage.helpers, "bulk", bulk)
    with pytest.raises(RuntimeError, match="incomplete"):
        table.replace_day_sync(6, date(2026, 11, 30), [])
    bulk.assert_not_called()


def raw_hit(key):
    return {
        "_id": key,
        "sort": [1796011200, key],
        "_source": {
            "event_type": "dsh_user_submission",
            "user_context": {"tenant_id": 6, "user_id": 42},
            "event_data": {
                "dsh_user_submission_submission_id": key,
                "dsh_user_submission_query_text": "fixture-query",
                "dsh_user_submission_has_attachment": False,
            },
        },
    }


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("has_rows", [False, True])
@pytest.mark.parametrize("later_page", [False, True])
def test_raw_scan_rejects_empty_or_nonempty_incomplete_pages(failure, has_rows, later_page):
    bad = {**deepcopy(failure), "hits": {"hits": [raw_hit("z-bad")] if has_rows else []}}
    pages = ([{"hits": {"hits": [raw_hit(str(i)) for i in range(1000)]}}] if later_page else []) + [
        bad,
        {"hits": {"hits": []}},
    ]
    client = SimpleNamespace(search=MagicMock(side_effect=pages))
    repository = ClientUsageRawRepository(client)
    repository._mapping_ready = True  # Mapping validation has its own transport regression.
    with pytest.raises(RuntimeError, match="incomplete"):
        list(repository.events(6, ("dsh_user_submission",), 0, 1796097600000))
