from datetime import datetime

from sqlalchemy import true
from sqlmodel import Session, col, func, select

from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import FileSource, FileType, KnowledgeFile
from bisheng.knowledge.domain.models.knowledge_file_parse_attempt import KnowledgeFileParseAttempt
from bisheng.knowledge.domain.parse_eta_types import is_parse_image, supports_parse_eta


class KnowledgeFileParseAttemptRepository:
    def __init__(self, session: Session):
        self.session = session

    def lock_space_parse_file(self, file_id: int) -> KnowledgeFile | None:
        spaces = select(Knowledge.id).where(Knowledge.type == KnowledgeTypeEnum.SPACE.value)
        query = (
            select(KnowledgeFile)
            .where(
                KnowledgeFile.id == file_id,
                KnowledgeFile.file_type == FileType.FILE.value,
                col(KnowledgeFile.knowledge_id).in_(spaces),
            )
            .with_for_update()
        )
        row = self.session.exec(query).first()
        if row and supports_parse_eta(row.file_name) and row.file_source != FileSource.WEB_LINK.value:
            return row
        return None

    def latest(self, file_id: int) -> KnowledgeFileParseAttempt | None:
        return self.session.exec(
            select(KnowledgeFileParseAttempt)
            .where(KnowledgeFileParseAttempt.file_id == file_id)
            .order_by(col(KnowledgeFileParseAttempt.attempt_no).desc())
            .limit(1)
        ).first()

    def by_dispatch_key(self, file_id: int, dispatch_key: str) -> KnowledgeFileParseAttempt | None:
        return self.session.exec(
            select(KnowledgeFileParseAttempt)
            .where(
                KnowledgeFileParseAttempt.file_id == file_id,
                KnowledgeFileParseAttempt.dispatch_key == dispatch_key,
            )
            .order_by(col(KnowledgeFileParseAttempt.attempt_no).desc())
            .limit(1)
        ).first()

    def save(self, attempt: KnowledgeFileParseAttempt) -> None:
        self.session.add(attempt)
        self.session.commit()

    @staticmethod
    def latest_batch_statement(file_ids: list[int]):
        attempt = KnowledgeFileParseAttempt
        newest = (
            select(attempt.file_id, func.max(attempt.attempt_no).label("attempt_no"))
            .where(col(attempt.file_id).in_(file_ids))
            .group_by(col(attempt.file_id))
            .subquery()
        )
        return select(attempt).join(
            newest, (col(attempt.file_id) == newest.c.file_id) & (col(attempt.attempt_no) == newest.c.attempt_no)
        )

    def recent_successes(
        self,
        *,
        dimension: str,
        value: str,
        after: datetime,
    ) -> list[KnowledgeFileParseAttempt]:
        attempt = KnowledgeFileParseAttempt
        field = attempt.engine if dimension == "engine" else attempt.queue
        query = select(attempt).where(
            field == value,
            attempt.result == "success",
            col(attempt.finished_at) >= after,
            col(attempt.started_at).is_not(None),
        )
        if dimension == "engine":
            query = query.where(col(attempt.page_count) > 0, attempt.finished_at > attempt.started_at)
        else:
            # DM8 represents booleans numerically and rejects IS 1.
            query = query.where(col(attempt.queue_observed) == true(), attempt.started_at >= attempt.enqueued_at)
        limit = 500 if dimension == "engine" else 100
        return list(self.session.exec(query.order_by(col(attempt.finished_at).desc()).limit(limit)).all())

    def image_ids(self, attempts: list[KnowledgeFileParseAttempt]) -> set[int]:
        # Only single-page attempts can be images. Fetch names once per cache fill.
        ids = {row.file_id for row in attempts if row.page_count == 1}
        if not ids:
            return set()
        query = select(KnowledgeFile.id, KnowledgeFile.file_name).where(col(KnowledgeFile.id).in_(ids))
        return {file_id for file_id, name in self.session.exec(query) if is_parse_image(name)}
