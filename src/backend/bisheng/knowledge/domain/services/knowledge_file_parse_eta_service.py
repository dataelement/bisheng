from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

from loguru import logger

from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client_sync
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, exact_tenant_filter, get_current_tenant_id
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.knowledge.domain.models.knowledge_file import FileSource, FileType, KnowledgeFile, KnowledgeFileStatus
from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
from bisheng.knowledge.domain.parse_eta_types import is_parse_image, supports_parse_eta
from bisheng.knowledge.domain.pdf_parse_eta import (
    DurationBounds,
    build_pdf_parse_eta,
    initial_estimate,
    runtime_per_page_bounds,
    runtime_range,
    sample_quartiles,
)
from bisheng.knowledge.domain.repositories.knowledge_file_parse_attempt_repository import (
    KnowledgeFileParseAttemptRepository,
)
from bisheng.knowledge.domain.schemas.pdf_parse_eta_schema import PdfParseEta
from bisheng.knowledge.domain.services.pdf_page_count import count_pdf_pages_at_path

_active_parse: ContextVar[tuple[int, int, bool] | None] = ContextVar("pdf_parse_observation", default=None)
_SAMPLE_LOOKBACK = timedelta(days=30)
_QUEUE_LOOKBACK = timedelta(minutes=30)


def _tenant_id() -> int:
    tenant_id = get_current_tenant_id()
    if tenant_id is not None:
        return tenant_id
    if settings.multi_tenant.enabled:
        raise RuntimeError("PDF parse metrics require a tenant context")
    return DEFAULT_TENANT_ID


def _utc_now_for_db() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _estimate_bounds(
    repo: KnowledgeFileParseAttemptRepository,
    *,
    dimension: str,
    value: str,
    file_id: int,
    now: datetime,
    page_count: int = 0,
    image: bool = False,
) -> DurationBounds | None:
    # Cache raw durations with their file IDs so a retry cannot train on itself.
    key = f"knowledge:pdf-parse:samples:v2:{_tenant_id()}:{dimension}:{value}"
    after = now - (_SAMPLE_LOOKBACK if dimension == "engine" else _QUEUE_LOOKBACK)
    redis = None
    samples = None
    try:
        redis = get_redis_client_sync()
        samples = redis.get(key)
    except Exception:
        logger.warning("Could not read PDF parse sample cache")
    if samples is None:
        samples = []
        rows = repo.recent_successes(dimension=dimension, value=value, after=after)
        images = repo.image_ids(rows) if dimension == "engine" else set()
        for row in rows:
            if dimension == "engine":
                seconds = (row.finished_at - row.started_at).total_seconds()
                observed = row.finished_at
            else:
                seconds = (row.started_at - row.enqueued_at).total_seconds()
                observed = row.started_at
            samples.append((row.file_id, observed, row.page_count, seconds, row.file_id in images))
        if redis is not None:
            try:
                redis.set(key, samples, expiration=60)
            except Exception:
                logger.warning("Could not cache PDF parse samples")
    eligible = [
        (pages, seconds, is_image)
        for sample_id, observed, pages, seconds, is_image in samples
        if sample_id != file_id and after <= observed <= now
    ]
    if dimension == "queue":
        return sample_quartiles([seconds for _, seconds, _ in eligible])
    return runtime_per_page_bounds(page_count, eligible, image=image)


def record_pdf_parse_enqueue(
    *,
    file_id: int,
    queue: str,
    dispatch_key: str,
    page_count: int | None = None,
    reuse_page_count: bool = False,
    queue_observed: bool = True,
) -> bool:
    """Record one dispatch before it can reach a worker. Fail open for parsing."""
    try:
        tenant_id = _tenant_id()
        with exact_tenant_filter(tenant_id), get_sync_db_session() as session:
            repo = KnowledgeFileParseAttemptRepository(session)
            file = repo.lock_space_parse_file(file_id)
            if file is None:
                return False
            if repo.by_dispatch_key(file_id, dispatch_key) is not None:
                return True
            latest = repo.latest(file_id)
            image = is_parse_image(file.file_name)
            if image:
                page_count = 1
            # Legacy rows can have no digest. Count again if the bytes cannot be matched.
            if (
                page_count is None
                and reuse_page_count
                and latest is not None
                and file.md5
                and file.md5 == latest.content_hash
            ):
                page_count = latest.page_count
            engine = settings.get_knowledge().pdf_parse_engine
            now = _utc_now_for_db()
            estimate = None
            if page_count and queue_observed:
                runtime = _estimate_bounds(
                    repo, dimension="engine", value=engine, file_id=file_id, now=now, page_count=page_count, image=image
                )
                queue_time = _estimate_bounds(repo, dimension="queue", value=queue, file_id=file_id, now=now)
                estimate = initial_estimate(page_count, runtime=runtime, queue=queue_time)
            low, mid, high = estimate if estimate is not None else (None, None, None)
            repo.save(
                KnowledgeFileParseAttempt(
                    tenant_id=tenant_id,
                    file_id=file_id,
                    attempt_no=latest.attempt_no + 1 if latest else 1,
                    dispatch_key=dispatch_key,
                    page_count=page_count,
                    content_hash=file.md5,
                    enqueued_at=now,
                    engine=engine,
                    queue=queue,
                    queue_observed=queue_observed,
                    estimate_min_seconds=low,
                    estimate_median_seconds=mid,
                    estimate_max_seconds=high,
                )
            )
            return True
    except Exception:
        logger.exception("Could not record PDF parse enqueue for file_id={}", file_id)
        return False


def record_pdf_parse_start(file_id: int, dispatch_key: str, *, queue: str | None = None) -> tuple[int, bool] | None:
    """Called after the parse worker acquires its exclusive execution lock."""
    try:
        tenant_id = _tenant_id()
        with exact_tenant_filter(tenant_id), get_sync_db_session() as session:
            repo = KnowledgeFileParseAttemptRepository(session)
            if repo.lock_space_parse_file(file_id) is None:
                return None
            attempt = repo.latest(file_id)
            if attempt is None or attempt.dispatch_key != dispatch_key:
                return None
            now = _utc_now_for_db()
            if attempt.started_at is not None or attempt.finished_at is not None:
                # Another worker held the lock for this delivery. This execution
                # is a redelivery with no separately measured broker wait.
                if attempt.finished_at is None:
                    attempt.finished_at = now
                    attempt.result = "interrupted"
                attempt = KnowledgeFileParseAttempt(
                    file_id=file_id,
                    tenant_id=tenant_id,
                    attempt_no=attempt.attempt_no + 1,
                    dispatch_key=dispatch_key,
                    page_count=attempt.page_count,
                    content_hash=attempt.content_hash,
                    enqueued_at=now,
                    engine=attempt.engine,
                    queue=attempt.queue,
                    queue_observed=False,
                )
            attempt.started_at = now
            attempt.queue = queue or attempt.queue
            needs_page_count = attempt.page_count is None
            attempt_no = attempt.attempt_no
            repo.save(attempt)
            return attempt_no, needs_page_count
    except Exception:
        logger.exception("Could not record PDF parse start for file_id={}", file_id)
        return None


def record_pdf_parse_engine(file_id: int, attempt_no: int, engine: str, *, page_count: int | None = None) -> None:
    try:
        with exact_tenant_filter(_tenant_id()), get_sync_db_session() as session:
            repo = KnowledgeFileParseAttemptRepository(session)
            file = repo.lock_space_parse_file(file_id)
            if file is None:
                return
            attempt = repo.latest(file_id)
            if attempt is None or attempt.attempt_no != attempt_no or attempt.finished_at is not None:
                return
            attempt.engine = engine
            attempt.page_count = attempt.page_count or page_count
            if attempt.page_count:
                runtime = _estimate_bounds(
                    repo,
                    dimension="engine",
                    value=engine,
                    file_id=file_id,
                    now=_utc_now_for_db(),
                    page_count=attempt.page_count,
                    image=is_parse_image(file.file_name),
                )
                attempt.runtime_min_seconds, attempt.runtime_max_seconds = runtime_range(attempt.page_count, runtime)
            repo.save(attempt)
    except Exception:
        logger.exception("Could not record PDF parse engine for file_id={}", file_id)


def record_pdf_parse_finish(file_id: int, attempt_no: int) -> None:
    try:
        with exact_tenant_filter(_tenant_id()), get_sync_db_session() as session:
            repo = KnowledgeFileParseAttemptRepository(session)
            row = repo.lock_space_parse_file(file_id)
            attempt = repo.latest(file_id)
            if attempt is None or attempt.attempt_no != attempt_no or attempt.finished_at is not None:
                return
            attempt.finished_at = _utc_now_for_db()
            outcomes = {
                KnowledgeFileStatus.SUCCESS: "success",
                KnowledgeFileStatus.TIMEOUT: "timeout",
                KnowledgeFileStatus.WAITING: "deferred",
            }
            attempt.result = outcomes.get(row.status, "failed") if row is not None else "cancelled"
            repo.save(attempt)
    except Exception:
        logger.exception("Could not record PDF parse finish for file_id={}", file_id)


async def pdf_parse_eta_by_file(files: list[KnowledgeFile]) -> dict[int, PdfParseEta]:
    """Enrich only already-authorized space file rows."""
    groups: dict[int, dict[int, KnowledgeFile]] = defaultdict(dict)
    for row in files:
        if (
            row.id
            and row.file_type == FileType.FILE.value
            and supports_parse_eta(row.file_name)
            and row.file_source != FileSource.WEB_LINK.value
            and row.tenant_id is not None
        ):
            groups[row.tenant_id][row.id] = row
    if not groups:
        return {}
    now = datetime.now(UTC)
    result = {}
    try:
        long_threshold = settings.knowledge_file_worker.pdf_long_estimate_seconds
        async with get_async_db_session() as session:
            for tenant_id, rows in groups.items():
                with exact_tenant_filter(tenant_id):
                    attempts = (
                        await session.exec(KnowledgeFileParseAttemptRepository.latest_batch_statement(list(rows)))
                    ).all()
                for attempt in attempts:
                    if attempt.tenant_id == tenant_id:
                        result[attempt.file_id] = build_pdf_parse_eta(
                            attempt,
                            rows[attempt.file_id].status,
                            now,
                            long_threshold=long_threshold,
                        )
    except Exception:
        logger.exception("Could not load PDF parse estimates")
    return result


@contextmanager
def observe_pdf_parse(file_id: int, dispatch_key: str | None, *, queue: str | None = None):
    if dispatch_key is None:
        yield
        return
    attempt = record_pdf_parse_start(file_id, dispatch_key, queue=queue)
    if attempt is None:
        yield
        return
    attempt_no, needs_page_count = attempt
    token = _active_parse.set((file_id, attempt_no, needs_page_count))
    try:
        yield
    finally:
        _active_parse.reset(token)
        record_pdf_parse_finish(file_id, attempt_no)


def observe_pdf_engine(file_id: int, engine: str, local_path: str) -> None:
    active_parse = _active_parse.get()
    if active_parse is None or active_parse[0] != file_id:
        return
    _, attempt_no, needs_page_count = active_parse
    page_count = count_pdf_pages_at_path(local_path) if needs_page_count else None
    record_pdf_parse_engine(file_id, attempt_no, engine, page_count=page_count)
