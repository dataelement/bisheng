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


def test_program_exception_is_unclassified_and_keeps_the_original():
    display = describe_abnormal_failure(3, _remark(status_code=10953, data={"exception": "KeyError: chunk"}))
    assert display.failure_reason == "解析过程出现了还没归类的程序错误。"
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


def test_component_and_kind_cover_new_wording_of_the_same_failure():
    vector_down = describe_abnormal_failure(
        3,
        _remark(
            status_code=10953,
            data={
                "exception": (
                    "<MilvusException: (code=2, message=Fail connecting to server on milvus:19530: server unavailable)>"
                )
            },
        ),
    )
    assert vector_down.failure_reason == "向量库连不上。"
    assert "Fail connecting" in vector_down.error_message
    assert vector_down.retryable is True

    vector_schema = describe_abnormal_failure(
        3,
        _remark(
            status_code=10953,
            data={
                "exception": (
                    "<DataNotMatchException: (code=1, message=Attempt to insert an unexpected "
                    "field `tenant_id` to collection without enabling dynamic field)>"
                )
            },
        ),
    )
    assert vector_schema.failure_reason == "向量库字段和当前版本不一致。"
    assert vector_schema.retryable is True

    parser_down = describe_abnormal_failure(
        3,
        _remark(
            status_code=10953,
            data={"exception": "file partition a.pdf error resp=All connection attempts failed"},
        ),
    )
    assert parser_down.failure_reason == "解析服务连不上。"
    assert parser_down.retryable is True

    arrears = describe_abnormal_failure(
        3,
        _remark(status_code=10953, data={"exception": '{"code":"Arrearage","message":"overdue-payment"}'}),
    )
    assert arrears.failure_reason == "模型服务账号欠费，结清后可以重新解析。"
    assert arrears.retryable is True

    missing_model = describe_abnormal_failure(
        3,
        _remark(
            status_code=10953,
            data={"exception": "embeddingModel configuration has been deleted, please reconfigure the model"},
        ),
    )
    assert missing_model.failure_reason == "模型配置不可用，请重新配置后再解析。"
    assert missing_model.error_message.startswith("embeddingModel")
    assert missing_model.retryable is True


def test_recorded_reason_is_shown_and_exempt_rows_drop_the_delete_sentence():
    recorded = describe_abnormal_failure(
        3,
        _remark(
            status_code=10953,
            data={"exception": "KeyError: chunk", "failure_reason": "写入时记下的原因。"},
        ),
    )
    assert recorded.failure_reason == "写入时记下的原因。"
    assert recorded.error_message == "KeyError: chunk"

    exempt = describe_abnormal_failure(
        3,
        _remark(
            status_code=10958,
            data={
                "reason": "encrypted",
                "exception": "原始文件已加密或结构损坏。无法读取。请检查后重新上传",
                "failure_reason": "此文件因加密，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
            },
        ),
        auto_delete_exempt=True,
    )
    assert "自动删除" not in exempt.failure_reason
    assert exempt.retryable is False


def test_known_program_text_gets_a_business_sentence_and_stays_retryable():
    cases = [
        (
            "Error code: 404 - {'error': {'message': 'Model not exist.', 'code': 'model_not_found'}}",
            "模型服务里没有这个模型，请更换后再解析。",
        ),
        (
            "ApiError(429, 'cluster_block_exception', 'index [idx_space_shared_1] blocked by: "
            "[TOO_MANY_REQUESTS/12/disk usage exceeded flood-stage watermark')",
            "检索库磁盘满了，暂时不能写入。",
        ),
        ("96 document(s) failed to index.", "检索库写入失败。"),
        (
            "Segmentation results are too long, try reducing the number of table segmentation rows",
            "文档有一段超过长度上限，需调整切分后再解析。",
        ),
        ("failed to convert 3038.doc to docx, please check backend log", "文档转换成可解析格式失败。"),
        ("only a parsed file can become manager", "文件还没解析完，不能转成正式文件。"),
        (
            "(1213, 'Deadlock found when trying to get lock; try restarting transaction')",
            "数据库暂时锁住了，可以重新解析。",
        ),
    ]
    for exception, reason in cases:
        display = describe_abnormal_failure(3, _remark(status_code=10953, data={"exception": exception}))
        assert display.failure_reason == reason
        assert display.error_message == exception
        assert display.retryable is True

    rejected = describe_abnormal_failure(3, "拒绝新文件名：氧气站设计规范.pdf")
    assert rejected.failure_reason == "拒绝新文件名：氧气站设计规范.pdf"
    assert rejected.error_message == ""
    assert rejected.retryable is True


def test_unidentified_program_text_stays_unclassified():
    for exception in (
        "'request'",
        "shared ingestion received no parsed chunks",
        "OpenCV(4.5.4) imwrite: can't write empty image",
    ):
        display = describe_abnormal_failure(3, _remark(status_code=10953, data={"exception": exception}))
        assert display.failure_reason == "解析过程出现了还没归类的程序错误。"
        assert display.error_message == exception
        assert display.retryable is True
