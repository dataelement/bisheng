from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import fitz
from sqlalchemy import event
from sqlmodel import Session, create_engine

from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileStatus
from bisheng.knowledge.domain.schemas.knowledge_space_schema import KnowledgeSpaceFileResponse

ENQUEUED = datetime(2026, 12, 12, 6, tzinfo=UTC)


def test_space_file_response_accepts_optional_pdf_parse():
    schema = KnowledgeSpaceFileResponse.model_json_schema()
    assert "pdf_parse" in schema["properties"]
    assert "pdf_parse" not in schema.get("required", [])


def test_sparse_runtime_samples_have_no_estimate():
    from bisheng.knowledge.domain.pdf_parse_eta import sample_quartiles

    assert sample_quartiles([4, 5, 6, 7]) is None
    assert sample_quartiles([3, 4, 5, 6, 7]) == (4, 5, 6)


def test_initial_estimate_adds_queue_and_runtime_percentiles():
    from bisheng.knowledge.domain.pdf_parse_eta import initial_estimate

    assert initial_estimate(120, runtime=(4, 5, 6), queue=(120, 180, 240)) == (600, 780, 960)
    assert initial_estimate(120, runtime=(4, 5, 6), queue=None) is None
    assert initial_estimate(None, runtime=(4, 5, 6), queue=(120, 180, 240)) is None


def test_running_estimate_uses_actual_start_without_queue_samples():
    from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
    from bisheng.knowledge.domain.pdf_parse_eta import build_pdf_parse_eta

    started = ENQUEUED + timedelta(minutes=1)
    attempt = KnowledgeFileParseAttempt(
        file_id=42,
        attempt_no=1,
        enqueued_at=ENQUEUED,
        page_count=120,
        engine="paddle_ocr",
        queue="ocr",
        started_at=started,
        runtime_min_seconds=480,
        runtime_max_seconds=720,
    )
    estimate = build_pdf_parse_eta(attempt, KnowledgeFileStatus.PROCESSING, started + timedelta(minutes=2))

    assert estimate.enqueued_at == ENQUEUED
    assert estimate.elapsed_seconds == 120
    assert estimate.remaining_seconds.model_dump() == {"min": 360, "max": 600}
    assert estimate.estimated_completion_at.latest == started + timedelta(minutes=12)


def test_overdue_and_terminal_states_hide_remaining_estimate():
    from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
    from bisheng.knowledge.domain.pdf_parse_eta import build_pdf_parse_eta

    attempt = KnowledgeFileParseAttempt(
        file_id=42,
        attempt_no=1,
        enqueued_at=ENQUEUED,
        page_count=120,
        engine="paddle_ocr",
        queue="ocr",
        started_at=ENQUEUED,
        runtime_min_seconds=480,
        runtime_max_seconds=720,
    )
    now = ENQUEUED + timedelta(minutes=13)
    running = build_pdf_parse_eta(attempt, KnowledgeFileStatus.PROCESSING, now)
    terminal = build_pdf_parse_eta(attempt, KnowledgeFileStatus.SUCCESS, now)

    assert running.over_estimate is True
    assert running.elapsed_seconds == 780
    assert running.remaining_seconds is None
    assert terminal.phase == "terminal"
    assert terminal.enqueued_at is None
    assert terminal.over_estimate is False
    assert terminal.estimated_completion_at is None


def test_waiting_retry_uses_its_own_queue_timestamp_and_initial_median():
    from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
    from bisheng.knowledge.domain.pdf_parse_eta import build_pdf_parse_eta

    retry = ENQUEUED + timedelta(hours=1)
    attempt = KnowledgeFileParseAttempt(
        file_id=42,
        attempt_no=2,
        enqueued_at=retry,
        page_count=120,
        engine="paddle_ocr",
        queue="ocr",
        estimate_min_seconds=480,
        estimate_median_seconds=601,
        estimate_max_seconds=720,
    )
    estimate = build_pdf_parse_eta(attempt, KnowledgeFileStatus.WAITING, retry + timedelta(minutes=1))

    assert estimate.phase == "queued"
    assert estimate.enqueued_at == retry
    assert estimate.started_at is None
    assert estimate.is_long_estimate is True
    assert estimate.estimated_completion_at.earliest == retry + timedelta(minutes=8)


def test_queue_and_engine_history_use_independent_successful_samples():
    from bisheng.core.context.tenant import exact_tenant_filter
    from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
    from bisheng.knowledge.domain.repositories.knowledge_file_parse_attempt_repository import (
        KnowledgeFileParseAttemptRepository,
    )

    engine = create_engine("sqlite://")
    KnowledgeFileParseAttempt.__table__.create(engine)
    start = ENQUEUED.replace(tzinfo=None)
    with exact_tenant_filter(1), Session(engine) as session:
        for file_id, parser, queue, result, queue_observed, offset in [
            (1, "local", "normal", "success", True, 0),
            (2, "mineru", "normal", "success", True, 0),
            (3, "mineru", "ocr", "success", True, 0),
            (4, "mineru", "normal", "failed", True, 0),
            (5, "mineru", "normal", "success", True, -36),
            (6, "mineru", "normal", "success", False, 0),
        ]:
            enqueued = start + timedelta(days=offset)
            session.add(
                KnowledgeFileParseAttempt(
                    tenant_id=1,
                    file_id=file_id,
                    attempt_no=1,
                    dispatch_key=f"test-{file_id}",
                    page_count=20,
                    engine=parser,
                    queue=queue,
                    result=result,
                    queue_observed=queue_observed,
                    enqueued_at=enqueued,
                    started_at=enqueued + timedelta(minutes=1),
                    finished_at=enqueued + timedelta(minutes=2),
                )
            )
        session.commit()
        repo = KnowledgeFileParseAttemptRepository(session)

        runtime = repo.recent_successes(dimension="engine", value="mineru", after=start - timedelta(days=30))
        statements = []

        @event.listens_for(engine, "before_cursor_execute")
        def capture_sql(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        queue_wait = repo.recent_successes(dimension="queue", value="normal", after=start - timedelta(days=30))
        # SQLite accepts IS 1, but DM8 rejects it for numeric boolean columns.
        assert "queue_observed IS 1" not in statements[0]

        assert {attempt.file_id for attempt in runtime} == {2, 3, 6}
        assert {attempt.file_id for attempt in queue_wait} == {1, 2}


def test_locked_redelivery_restarts_observation_and_old_completion_cannot_finish_it(monkeypatch):
    from bisheng.core.context.tenant import exact_tenant_filter
    from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
    from bisheng.knowledge.domain.services import knowledge_file_parse_eta_service as service

    engine = create_engine("sqlite://")
    for model in (Knowledge, KnowledgeFile, KnowledgeFileParseAttempt):
        model.__table__.create(engine)
    with exact_tenant_filter(1), Session(engine) as session:
        session.add(Knowledge(id=8, tenant_id=1, name="Space", type=KnowledgeTypeEnum.SPACE.value))
        session.add(KnowledgeFile(id=42, tenant_id=1, knowledge_id=8, file_name="test.pdf"))
        session.commit()

    monkeypatch.setattr(service, "get_sync_db_session", lambda: Session(engine))
    monkeypatch.setattr(
        service, "settings", SimpleNamespace(get_knowledge=lambda: SimpleNamespace(pdf_parse_engine="local"))
    )
    with exact_tenant_filter(1):
        assert service.record_pdf_parse_enqueue(file_id=42, queue="normal", dispatch_key="one")
        assert service.record_pdf_parse_enqueue(file_id=42, queue="normal", dispatch_key="one")
        assert service.record_pdf_parse_start(42, "one") == (1, True)
        assert service.record_pdf_parse_start(42, "one") == (2, True)
        service.record_pdf_parse_finish(42, 1)
    with exact_tenant_filter(1), Session(engine) as session:
        old = session.get(KnowledgeFileParseAttempt, (42, 1))
        current = session.get(KnowledgeFileParseAttempt, (42, 2))
        assert old.result == "interrupted"
        assert current.finished_at is None
        assert current.queue_observed is False


def test_pdf_page_count_is_best_effort(tmp_path):
    from bisheng.knowledge.domain.services.pdf_page_count import count_pdf_pages_at_path

    path = tmp_path / "sample.pdf"
    with fitz.open() as document:
        document.new_page()
        document.new_page()
        document.save(path)

    assert count_pdf_pages_at_path(str(path)) == 2
    path.write_bytes(b"an invalid PDF")
    assert count_pdf_pages_at_path(str(path)) is None


async def test_image_upload_counts_as_one_page_without_reading_bytes():
    from bisheng.knowledge.domain.services.pdf_page_count import count_uploaded_parse_pages

    for name in ("scan.PNG", "a.jpg", "b.JPEG", "c.bmp"):
        assert await count_uploaded_parse_pages(SimpleNamespace(filename=name)) == 1
    for name in ("png", "a.jpg.txt", "letter.docx", "a.ofd"):
        assert await count_uploaded_parse_pages(SimpleNamespace(filename=name)) is None


def test_image_uses_one_page_of_pdf_history_on_dispatch_processing_and_retry(monkeypatch):
    from unittest.mock import MagicMock

    from bisheng.core.context.tenant import exact_tenant_filter
    from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
    from bisheng.knowledge.domain.services import knowledge_file_parse_eta_service as service
    from bisheng.worker.knowledge import scheduler

    engine = create_engine("sqlite://")
    for model in (Knowledge, KnowledgeFile, KnowledgeFileParseAttempt):
        model.__table__.create(engine)
    now = ENQUEUED.replace(tzinfo=None)
    with exact_tenant_filter(1), Session(engine) as session:
        session.add(Knowledge(id=8, tenant_id=1, name="Space", type=KnowledgeTypeEnum.SPACE.value))
        session.add(KnowledgeFile(id=42, tenant_id=1, knowledge_id=8, file_name="scan.PNG"))
        for i in range(5):
            session.add(KnowledgeFileParseAttempt(
                tenant_id=1, file_id=i + 1, attempt_no=1, dispatch_key=str(i), page_count=10,
                engine="mineru", queue="ocr", result="success", enqueued_at=now - timedelta(seconds=130),
                started_at=now - timedelta(seconds=120), finished_at=now - timedelta(seconds=20),
            ))
        session.commit()

    monkeypatch.setattr(service, "get_sync_db_session", lambda: Session(engine))
    monkeypatch.setattr(service, "_utc_now_for_db", lambda: now)
    monkeypatch.setattr(service, "get_redis_client_sync", lambda: None)
    monkeypatch.setattr(service, "settings", SimpleNamespace(get_knowledge=lambda: SimpleNamespace(pdf_parse_engine="mineru")))
    monkeypatch.setattr(scheduler, "_fair_scheduler_enabled", lambda: False)
    monkeypatch.setattr(scheduler, "decide_queue", lambda name: "ocr")
    dispatch = MagicMock()
    monkeypatch.setattr(scheduler, "_parse_apply_async", dispatch)
    with exact_tenant_filter(1), Session(engine) as session:
        scheduler.enqueue_or_dispatch(
            user_id=7, file_id=42, file_name="scan.PNG", track_pdf=True, preview_cache_key="", callback_url="",
        )
        key = dispatch.call_args.kwargs["task_id"]
        with service.observe_pdf_parse(42, key, queue="ocr"):
            service.observe_pdf_engine(42, "mineru", "scan.PNG")
        attempt = session.get(KnowledgeFileParseAttempt, (42, 1))
        assert attempt.page_count == 1
        assert attempt.estimate_min_seconds == attempt.estimate_max_seconds == 20
        assert attempt.runtime_min_seconds == attempt.runtime_max_seconds == 10
        assert attempt.finished_at is not None
        assert service.record_pdf_parse_enqueue(file_id=42, queue="ocr", dispatch_key="retry", reuse_page_count=True)
        assert session.get(KnowledgeFileParseAttempt, (42, 2)).page_count == 1
