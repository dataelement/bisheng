import json

from bisheng.api.services.knowledge_imp import _etl_failure_remark
from bisheng.utils.exceptions import EtlException


def _code(error: EtlException) -> int:
    return int(json.loads(_etl_failure_remark(error))["status_code"])


def test_parser_415_is_unsupported_and_keeps_the_response_body():
    remark = json.loads(_etl_failure_remark(EtlException("unsupported media type", http_status=415)))
    assert remark["status_code"] == 10914
    assert remark["data"]["exception"] == "unsupported media type"
    assert "无法解析" in remark["data"]["failure_reason"]


def test_etl4lm_timeout_keeps_its_dedicated_reason():
    assert _code(EtlException("etl4lm server timeout", operation="timeout")) == 10915


def test_other_parser_failures_stay_generic():
    plain = json.loads(_etl_failure_remark(EtlException("unexpected parser response", http_status=500)))
    assert plain["status_code"] == 10953
    assert plain["data"]["failure_reason"] == "解析过程出现了还没归类的程序错误。"
    named = json.loads(
        _etl_failure_remark(EtlException("file partition a.pdf error resp=Processing failed: ", http_status=500))
    )
    assert named["status_code"] == 10953
    assert named["data"]["failure_reason"] == "解析服务报错。"
    assert named["data"]["exception"]
