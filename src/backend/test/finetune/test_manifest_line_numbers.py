import json

import pytest

from bisheng.finetune.domain.services.dataset_validation import parse_manifest


@pytest.mark.parametrize("name", ["train.jsonl", "train.JSONL"])
@pytest.mark.parametrize("separator, line", [("\n", 2), ("\n\n", 3), ("\r\n\r\n", 3)])
def test_jsonl_syntax_error_reports_the_physical_manifest_line(name, separator, line):
    first = json.dumps({"messages": [{"role": "user", "content": "问题"}, {"role": "assistant", "content": "回答"}]})
    raw = ("\ufeff" + first + separator + '{"messages": broken}').encode()
    with pytest.raises(ValueError, match=rf"line {line}\b") as failure:
        parse_manifest(raw, name)
    assert "broken" not in str(failure.value)


@pytest.mark.parametrize("name", ["train.jsonl", "train.JSONL"])
def test_jsonl_ignores_empty_lines_and_json_retains_its_native_error_location(name):
    assert parse_manifest(b'\n{"value": 1}\r\n\n{"value": 2}\n', name) == [{"value": 1}, {"value": 2}]
    with pytest.raises(json.JSONDecodeError) as failure:
        parse_manifest(b"[{} ,\n broken]", "train.json")
    assert failure.value.lineno == 2
