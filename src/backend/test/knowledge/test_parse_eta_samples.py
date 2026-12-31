"""Regression coverage for page-size matching, queue freshness and cached samples."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from sqlmodel import Session, create_engine

from bisheng.core.context.tenant import exact_tenant_filter
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
from bisheng.knowledge.domain.pdf_parse_eta import runtime_per_page_bounds, runtime_range
from bisheng.knowledge.domain.repositories.knowledge_file_parse_attempt_repository import (
    KnowledgeFileParseAttemptRepository,
)
from bisheng.knowledge.domain.services import knowledge_file_parse_eta_service as service


def test_large_pdf_uses_comparable_files_even_after_a_burst_of_small_uploads():
    samples = [(1, 40, False)] * 150 + [(90, 270, False)] * 5 + [(40, 600, False)] * 15
    bounds = runtime_per_page_bounds(100, samples, image=False)
    assert runtime_range(100, bounds) == (300, 300)


def test_sparse_history_expands_once_but_does_not_scale_tiny_files_to_a_large_pdf():
    samples = [(1, 90, False)] * 100 + [(40, 120, False)] * 4
    assert runtime_per_page_bounds(100, samples, image=False) is None
    assert runtime_per_page_bounds(100, [*samples, (40, 120, False)], image=False) == (3, 3, 3)
    assert runtime_per_page_bounds(0, samples, image=False) is None


def test_nearest_thirty_prefer_recent_ties_and_keep_spread():
    samples = [(110, 2200, False)] * 50 + [(100, 300, False)] * 30 + [(100, 700, False)] * 30
    assert runtime_per_page_bounds(100, samples, image=False) == (3, 3, 3)
    assert runtime_per_page_bounds(10, [(10, n * 10, False) for n in range(11)], image=False) == (2, 5, 8)


def test_images_do_not_skew_pdf_estimates_and_fall_back_only_during_warmup():
    pdf = [(1, 12, False)] * 6
    images = [(1, 70, True)] * 5
    assert runtime_per_page_bounds(1, pdf + images, image=False) == (12, 12, 12)
    assert runtime_per_page_bounds(1, pdf + images, image=True) == (70, 70, 70)
    assert runtime_per_page_bounds(1, pdf + images[:4], image=True) == (12, 12, 12)
    assert runtime_per_page_bounds(1, images, image=False) is None


def test_cached_engine_samples_are_selected_per_request_and_exclude_retries(monkeypatch):
    now = datetime(2026, 12, 31, 12)
    cache = {}
    monkeypatch.setattr(
        service,
        "get_redis_client_sync",
        lambda: SimpleNamespace(get=cache.get, set=lambda key, samples, expiration: cache.update({key: samples})),
    )
    engine = create_engine("sqlite://")
    KnowledgeFile.__table__.create(engine)
    KnowledgeFileParseAttempt.__table__.create(engine)
    with exact_tenant_filter(1), Session(engine) as session:
        for i in range(15):
            name, pages, seconds = [("scan.PNG", 1, 50), ("small.pdf", 1, 15), ("big.pdf", 100, 300)][i // 5]
            session.add(KnowledgeFile(id=i + 1, tenant_id=1, knowledge_id=8, file_name=name))
            session.add(
                KnowledgeFileParseAttempt(
                    tenant_id=1,
                    file_id=i + 1,
                    attempt_no=1,
                    page_count=pages,
                    engine="mineru",
                    queue="ocr",
                    result="success",
                    enqueued_at=now - timedelta(seconds=500),
                    started_at=now - timedelta(seconds=seconds),
                    finished_at=now,
                )
            )
        session.commit()
        repo = KnowledgeFileParseAttemptRepository(session)

        def estimate(pages, image=False, file_id=99):
            return service._estimate_bounds(
                repo, dimension="engine", value="mineru", file_id=file_id, now=now, page_count=pages, image=image
            )

        assert estimate(100) == (3, 3, 3)
        monkeypatch.setattr(repo, "recent_successes", Mock(side_effect=AssertionError("cache miss")))
        assert estimate(1) == (15, 15, 15)
        assert estimate(1, image=True) == (50, 50, 50)
        assert estimate(100, file_id=11) is None


def test_old_queue_spikes_do_not_inflate_new_estimates(monkeypatch):
    now = datetime(2026, 12, 31, 12)
    repo = Mock()

    def wait(i, minutes, seconds):
        start = now - timedelta(minutes=minutes)
        return SimpleNamespace(
            file_id=i,
            started_at=start,
            enqueued_at=start - timedelta(seconds=seconds),
            finished_at=now,
            page_count=None,
        )

    repo.recent_successes.return_value = [wait(i, 31, 18000) for i in range(10)] + [
        wait(i, 1, 5) for i in range(10, 15)
    ]
    monkeypatch.setattr(service, "get_redis_client_sync", lambda: None)
    with exact_tenant_filter(1):
        assert service._estimate_bounds(repo, dimension="queue", value="ocr", file_id=42, now=now) == (5, 5, 5)
        assert service._estimate_bounds(repo, dimension="queue", value="ocr", file_id=10, now=now) is None
