"""Exercise the downloadable assistant script without a live platform."""
import io
import json
import runpy
import sys
import urllib.request
from urllib.error import HTTPError
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bisheng/open_api/skill_packs/knowledge-search/scripts/search.py"
FILE = {"id": 42, "knowledge_id": 8, "status": 2, "tags": [{"id": 7, "name": "old"}]}


@pytest.fixture
def apply_tags(monkeypatch, capsys):
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "bs-pat-abcdefgh1234")

    def run(row, saved=None, exit_code=0, extra=(), flags=()):
        requests = []
        replies = iter([{"data": [row]}, saved, *extra])

        def respond(request, timeout):
            requests.append(request)
            data = next(replies)
            if isinstance(data, HTTPError):
                raise data
            body = {"status_code": data} if isinstance(data, int) else {"status_code": 200, "data": data}
            return io.BytesIO(json.dumps(body).encode())

        monkeypatch.setattr(urllib.request, "urlopen", respond)
        monkeypatch.setattr(sys, "argv", [
            "search.py", "--base-url", "https://kb.test", "--space-id", "8",
            "--apply-upload-tags", "42", "--confirmed", "--tag-id", "8", "--tag-id", "9", *flags,
        ])
        with pytest.raises(SystemExit) as exc:
            runpy.run_path(str(SCRIPT), run_name="__main__")
        assert exc.value.code == exit_code
        output = capsys.readouterr()
        assert requests[0].full_url.endswith("/file/list?knowledge_id=8&file_ids=42")
        return requests, output.err if exit_code else json.loads(output.out)

    return run


def test_followup_merges_latest_manual_tags(apply_tags):
    requests, result = apply_tags(dict(FILE, status=1))
    assert len(requests) == 1 and result["state"] == "processing"
    requests, result = apply_tags(FILE, {"file_id": 42, "tag_ids": [7, 8, 9]})
    assert result == {"state": "saved", "tag_ids": [7, 8, 9]}
    assert len(requests) == 2
    assert requests[1].full_url.endswith("/file/tags")
    assert json.loads(requests[1].data) == {
        "knowledge_id": 8, "file_id": 42, "tag_ids": [7, 8, 9], "expected_tag_ids": [7],
    }


@pytest.mark.parametrize("status, state", [(4, "processing"), (5, "processing"), (3, "not_parsed"), (6, "not_parsed"), (7, "not_parsed")])
def test_check_once_without_writing(apply_tags, status, state):
    requests, result = apply_tags(dict(FILE, status=status))
    assert len(requests) == 1 and result["state"] == state


def test_denial_does_not_retry(apply_tags):
    code = 403
    requests, error = apply_tags(FILE, code, exit_code=2)
    assert len(requests) == 2 and str(code) in error


@pytest.mark.parametrize("ids, state", [([7, 8, 9], "unchanged"), (range(10, 20), "over_limit")])
def test_no_rewrite_or_truncation(apply_tags, ids, state):
    requests, result = apply_tags(dict(FILE, tags=[{"id": i} for i in ids]))
    assert len(requests) == 1 and result["state"] == state


def test_merge_again_after_concurrent_change(apply_tags):
    changed = dict(FILE, tags=[{"id": 12}])
    requests, result = apply_tags(FILE, 18077, extra=(
        {"data": [changed]}, {"file_id": 42, "tag_ids": [12, 8, 9]},
    ))
    assert result == {"state": "saved", "tag_ids": [12, 8, 9]}
    assert len(requests) == 4
    assert json.loads(requests[-1].data)["expected_tag_ids"] == [12]


def test_second_conflict_stops(apply_tags):
    requests, result = apply_tags(FILE, 18077, extra=({"data": [FILE]}, 18077))
    assert len(requests) == 4 and result["state"] == "conflict"


@pytest.mark.parametrize("http", [True, False])
def test_parse_state_changed_during_write(apply_tags, http):
    error = HTTPError("https://kb.test", 400, "error", {}, io.BytesIO(b'{"status_code":18074}'))
    requests, result = apply_tags(FILE, error if http else 18074)
    assert len(requests) == 2 and result["state"] == "processing"


def test_duplicate_gains_manual_tag_before_retry(apply_tags):
    requests, result = apply_tags(dict(FILE, tags=[]), 18077, extra=({"data": [FILE]},),
                                  flags=("--only-if-untagged",))
    assert len(requests) == 3 and result == {"state": "unchanged", "tag_ids": [7]}


def test_ten_tags_allowed(apply_tags):
    flags = [item for i in range(10, 18) for item in ("--tag-id", str(i))]
    requests, result = apply_tags(dict(FILE, tags=[]), {"file_id": 42, "tag_ids": list(range(8, 18))},
                                  flags=flags)
    assert len(requests) == 2 and len(result["tag_ids"]) == 10 and result["state"] == "saved"
