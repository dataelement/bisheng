"""Composition for the already-authorized submission-detail reader."""

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry.domain.repositories.sync_results import get_sync_results
from bisheng.telemetry_search.domain.repositories.submission_details import SubmissionDetailsRepository
from bisheng.telemetry_search.domain.schemas.submission_details import SubmissionDetailsQuery
from bisheng.telemetry_search.domain.services.submission_details import SubmissionDetailsService


async def query_submission_details(scope: TelemetryReadScope, reader_user_id: int, query: SubmissionDetailsQuery):
    service = SubmissionDetailsService(SubmissionDetailsRepository(), get_sync_results)
    return await service.query(scope, reader_user_id, query)
