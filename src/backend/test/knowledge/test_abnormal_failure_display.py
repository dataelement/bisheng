# Expected copy is the Chinese sentence shown to operators.
# ruff: noqa: RUF001
import json

from bisheng.knowledge.domain.services.abnormal_failure_display import describe_abnormal_failure


def _remark(**payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def test_encrypted_and_damaged_are_not_retryable_and_hide_stock_text():
    encrypted = describe_abnormal_failure(
        3,
        _remark(
            status_code=10958,
            status_message="原始文件已加密或结构损坏。无法读取。请检查后重新上传",
            data={"reason": "encrypted", "exception": "原始文件已加密或结构损坏。无法读取。请检查后重新上传"},
        ),
    )
    assert encrypted.failure_reason == "此文件因加密，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。"
    assert encrypted.error_message == ""
    assert encrypted.retryable is False

    exempt = describe_abnormal_failure(
        3, _remark(status_code=10958, data={"reason": "damaged"}), auto_delete_exempt=True
    )
    assert exempt.failure_reason == "此文件因文件结构损坏，无法解析，请上传合规文档。"
    assert exempt.retryable is False

    damaged = describe_abnormal_failure(
        3,
        _remark(
            status_code=10913,
            data={"exception": "The file may be corrupted and cannot be parsed, please check and upload again"},
        ),
    )
    assert "文件结构损坏" in damaged.failure_reason
    assert damaged.error_message == ""
    assert damaged.retryable is False


def test_unsupported_keeps_parser_body_and_blocks_retry():
    display = describe_abnormal_failure(
        3,
        _remark(status_code=10914, data={"exception": "file partition a.pdf failed resp=unsupported"}),
    )
    assert (
        display.failure_reason == "此文件因当前格式不支持，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。"
    )
    assert display.error_message == "file partition a.pdf failed resp=unsupported"
    assert display.retryable is False

    stock = describe_abnormal_failure(
        3,
        _remark(
            status_code=10914,
            data={"exception": "Parsing of this type of file is not supported, please check and upload again"},
        ),
    )
    assert stock.error_message == ""


def test_empty_text_blocks_retry_and_chunk_limit_stays_retryable():
    empty = describe_abnormal_failure(3, _remark(status_code=10911, data={"exception": "File resolution is empty"}))
    assert empty.failure_reason == "文件里没有识别到可用文字。"
    assert empty.error_message == "File resolution is empty"
    assert empty.retryable is False

    chunk = describe_abnormal_failure(3, _remark(status_code=10912, data={"exception": "chunk too long"}))
    assert chunk.failure_reason == "文档有一段超过长度上限，需调整切分后再解析。"
    assert chunk.retryable is True


def test_parser_timeout_and_connection_are_specific_and_retryable():
    timeout = describe_abnormal_failure(3, _remark(status_code=10915, data={"exception": "etl4lm server timeout"}))
    assert timeout.failure_reason == "解析超时。"
    assert timeout.error_message == "etl4lm server timeout"
    assert timeout.retryable is True

    queued = describe_abnormal_failure(6, "")
    assert queued.failure_reason == "解析超时。"
    assert queued.error_message == ""
    assert queued.retryable is True

    offline = describe_abnormal_failure(3, _remark(status_code=10953, data={"exception": "connection refused"}))
    assert offline.failure_reason == "解析服务连不上。"
    assert offline.error_message == "connection refused"
    assert offline.retryable is True


def test_unclassified_parser_response_keeps_the_body():
    display = describe_abnormal_failure(
        3,
        _remark(status_code=10953, data={"exception": "MinerU returned invalid response"}),
    )
    assert display.failure_reason == "解析服务报错。"
    assert display.error_message == "MinerU returned invalid response"
    assert display.retryable is True


def test_program_exception_is_generic_and_keeps_the_original():
    display = describe_abnormal_failure(3, _remark(status_code=10953, data={"exception": "KeyError: chunk"}))
    assert display.failure_reason == "解析失败。"
    assert display.error_message == "KeyError: chunk"
    assert display.retryable is True

    blank = describe_abnormal_failure(3, "")
    assert blank.failure_reason == "解析失败。"
    assert blank.error_message == ""


def test_violation_and_stale_membership_are_not_retryable():
    violation = describe_abnormal_failure(
        7,
        _remark(reason="sensitive_check", hits=[{"word": "secret"}, {"word": "secret"}]),
    )
    assert violation.failure_reason == "您上传的文件包含违规内容：{secret}，请上传合规文档"
    assert violation.retryable is False

    stale = describe_abnormal_failure(
        3,
        _remark(status_code=10953, data={"exception": "stale membership generation 2 < 3"}),
        auto_delete_exempt=True,
    )
    assert stale.failure_reason == "此文件因归属已更新，无法重新解析，请上传合规文档。"
    assert "stale membership generation" in stale.error_message
    assert stale.retryable is False


def test_asr_configuration_and_empty_transcript():
    missing = describe_abnormal_failure(3, _remark(status_code=10014, data={"exception": "No asr model"}))
    assert missing.failure_reason == "未配置语音识别模型，音视频无法转写。"
    assert missing.retryable is True

    empty = describe_abnormal_failure(3, _remark(status_code=10954, data={"exception": "ASR returned empty text"}))
    assert empty.failure_reason == "文件里没有识别到可用文字。"
    assert empty.retryable is False

    ffmpeg = describe_abnormal_failure(3, _remark(status_code=10954, data={"exception": "ffmpeg is not installed"}))
    assert "音频转换组件" in ffmpeg.failure_reason
    assert ffmpeg.retryable is True
