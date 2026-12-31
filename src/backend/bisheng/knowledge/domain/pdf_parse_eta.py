from datetime import UTC, datetime, timedelta
from math import ceil, floor
from statistics import quantiles

from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileStatus
from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
from bisheng.knowledge.domain.schemas.pdf_parse_eta_schema import CompletionRange, DurationRange, PdfParseEta

DurationBounds = tuple[float, float, float]
_MIN_SAMPLES = 5
_NEIGHBORS = 30


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def sample_quartiles(durations: list[float]) -> DurationBounds | None:
    if len(durations) < _MIN_SAMPLES:
        return None
    lower, median, upper = quantiles(durations, method="inclusive")
    return lower, median, upper


def _runtime_bounds(seconds: list[float]) -> DurationBounds | None:
    # Similar page counts can still have very different OCR/layout costs.
    if len(seconds) < _MIN_SAMPLES:
        return None
    deciles = quantiles(seconds, n=10, method="inclusive")
    return deciles[1], deciles[4], deciles[7]


def runtime_per_page_bounds(
    page_count: int, samples: list[tuple[int, float, bool]], *, image: bool
) -> DurationBounds | None:
    """Estimate seconds per page from newest-first (pages, seconds, is_image) observations."""
    if page_count <= 0:
        return None
    if image:
        images = [seconds for _, seconds, is_image in samples if is_image]
        if len(images) >= _MIN_SAMPLES:
            return _runtime_bounds(images[:_NEIGHBORS])
        # Preserve one-page PDF fallback while image history is warming up.
        page_count = 1

    # Rank by relative distance so a 50-page and a 200-page sample are
    # equally close to 100 pages. Stable sorting favors newer ties.
    pdfs = [(pages, seconds) for pages, seconds, is_image in samples if not is_image and pages > 0]
    pdfs.sort(key=lambda item: max(item[0] / page_count, page_count / item[0]))
    for factor in (2, 3):
        rates = [seconds / pages for pages, seconds in pdfs if page_count / factor <= pages <= page_count * factor]
        if len(rates) >= _MIN_SAMPLES:
            return _runtime_bounds(rates[:_NEIGHBORS])
    # Never multiply tiny-file setup costs across a large document.
    if page_count <= 5:
        return _runtime_bounds([seconds / pages for pages, seconds in pdfs[:_NEIGHBORS]])
    return None


def initial_estimate(
    page_count: int | None, *, runtime: DurationBounds | None, queue: DurationBounds | None
) -> tuple[int, int, int] | None:
    if not page_count or runtime is None or queue is None:
        return None
    low, mid, high = (pages * page_count + wait for pages, wait in zip(runtime, queue, strict=True))
    return floor(low), ceil(mid), ceil(high)


def runtime_range(page_count: int | None, runtime: DurationBounds | None) -> tuple[int | None, int | None]:
    if not page_count or runtime is None:
        return None, None
    return floor(page_count * runtime[0]), ceil(page_count * runtime[2])


def staged_pdf_parse(page_count: int | None) -> PdfParseEta | None:
    if page_count is None:
        return None
    return PdfParseEta(phase="staged", observed_at=datetime.now(UTC), page_count=page_count)


def _completion(start: datetime, low: int, high: int) -> CompletionRange:
    return CompletionRange(earliest=start + timedelta(seconds=low), latest=start + timedelta(seconds=high))


def build_pdf_parse_eta(
    attempt: KnowledgeFileParseAttempt, status: int, now: datetime, *, long_threshold: int = 600
) -> PdfParseEta:
    eta = PdfParseEta(phase="terminal", page_count=attempt.page_count, observed_at=now)
    if status not in (KnowledgeFileStatus.WAITING, KnowledgeFileStatus.PROCESSING):
        return eta

    # A deferred or finished attempt can coexist briefly with a newly waiting file.
    # Its old estimates cannot describe the pending attempt.
    if attempt.finished_at is not None or (status == KnowledgeFileStatus.WAITING and attempt.started_at is not None):
        eta.phase = "queued" if status == KnowledgeFileStatus.WAITING else "processing"
        return eta

    eta.enqueued_at = as_utc(attempt.enqueued_at)
    low, high = attempt.estimate_min_seconds, attempt.estimate_max_seconds
    if low is not None and high is not None:
        eta.estimate_seconds = DurationRange(min=low, max=high)
        eta.is_long_estimate = (attempt.estimate_median_seconds or 0) > long_threshold

    if attempt.started_at is None:
        eta.phase = "queued"
        if eta.estimate_seconds is not None:
            completion = _completion(eta.enqueued_at, low, high)
            eta.over_estimate = now > completion.latest
            if not eta.over_estimate:
                eta.estimated_completion_at = completion
        return eta

    eta.phase = "processing"
    eta.started_at = as_utc(attempt.started_at)
    eta.elapsed_seconds = max(0, floor((now - eta.started_at).total_seconds()))
    low, high = attempt.runtime_min_seconds, attempt.runtime_max_seconds
    if low is not None and high is not None:
        completion = _completion(eta.started_at, low, high)
        eta.over_estimate = now > completion.latest
        if not eta.over_estimate:
            eta.estimated_completion_at = completion
            eta.remaining_seconds = DurationRange(min=max(0, low - eta.elapsed_seconds), max=high - eta.elapsed_seconds)
    return eta
