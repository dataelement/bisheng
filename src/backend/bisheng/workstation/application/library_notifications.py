"""Publish only durable delivery IDs after commit. Beat handles missed signals."""

import asyncio

from loguru import logger

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.workstation.domain.repositories.library_history import register_deliveries


def _send(tenant_id, job_id):
    try:
        from bisheng.worker.library import project_delivery

        with tenant_execution_scope(tenant_id):
            project_delivery.apply_async(args=(job_id,), headers={"tenant_id": tenant_id}, retry=False)
    except Exception as exc:
        logger.warning("Library broker notification deferred to polling ({})", type(exc).__name__)


def _wake(tenant_id, job_id):
    try:
        asyncio.get_running_loop().run_in_executor(None, _send, tenant_id, job_id)
    except RuntimeError:
        # Synchronous writers have no event loop: leave the job to beat.
        return


def register_library():
    register_deliveries(_wake)
