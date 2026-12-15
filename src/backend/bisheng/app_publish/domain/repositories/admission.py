"""Serialize package admission across API processes using the application row."""

from contextlib import asynccontextmanager

from sqlmodel import select

from bisheng.app_publish.domain.models.app_deployment import AppDeploymentDao
from bisheng.app_runtime.domain.constants import AppState
from bisheng.core.database import get_async_db_session
from bisheng.database.models.app import App, AppDao


class AdmissionTransaction:
    def __init__(self, session, app):
        self._session = session
        self._app = app
        self.exists = app is not None
        self.current_version_id = app.current_version_id if app is not None else None

    async def insert(self, deployment):
        await AppDeploymentDao.acreate(self._session, deployment)

    async def unused_draft(self) -> bool:
        """Still a bare draft nothing refers to: no version, and no deployment row of any publish.

        Asked under the row lock every admission takes, so no other publish can
        attach itself between this answer and :meth:`remove_app`.
        """
        app = self._app
        if app is None or app.state != AppState.DRAFT.value or app.current_version_id or app.pending_version_id:
            return False
        return not await AppDeploymentDao.alist_by_app(self._session, app.id, limit=1)

    async def remove_app(self) -> bool:
        """Delete the locked row (compensation only); committed when the lock is released."""
        return await AppDao.adelete_row(self._session, self._app.id)


class AdmissionRepository:
    @staticmethod
    @asynccontextmanager
    async def locked(app_id):
        async with get_async_db_session() as session:
            app = (await session.exec(select(App).where(App.id == app_id).with_for_update())).first()
            yield AdmissionTransaction(session, app)
            await session.commit()
