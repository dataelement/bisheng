import json

from bisheng.api.services.knowledge_imp import _etl_failure_remark
from bisheng.utils.exceptions import EtlException


def _code(error: EtlException) -> int:
    return int(json.loads(_etl_failure_remark(error))["status_code"])


def test_parser_415_is_normalized_as_unsupported_format():
    assert _code(EtlException("unsupported media type", http_status=415)) == 10914


def test_etl4lm_timeout_keeps_its_dedicated_reason():
    assert _code(EtlException("etl4lm server timeout", operation="timeout")) == 10915


def test_other_parser_failures_stay_generic():
    assert _code(EtlException("unexpected parser response", http_status=500)) == 10953
    assert _code(EtlException("task failed", operation="task")) == 10953
