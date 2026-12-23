"""Fence an in-flight chat copy against hide, reindex and replacement."""

from bisheng.dsh.domain.repositories.work_files import Records, WorkFiles
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden


class ChatCopyFiles(WorkFiles):
    def __init__(self, tenant_id, user_id, item, **kwargs):
        super().__init__(tenant_id, user_id, **kwargs)
        self.item = item
        self.registered = False

    async def visible(self, rows):
        # Hide takes the same row lock before inserting its independent tombstone.
        current = await rows.one(LibraryChatItem, lock=True, item_id=self.item.item_id)
        return (
            current is not None
            and current.availability == "ready"
            and current.revision == self.item.revision
            and current.identity_key == self.item.identity_key
            and not await rows.one(LibraryHidden, lock=True, identity_key=current.identity_key)
        )

    async def register_copy(self, session, task_id, marker, file_id, now):
        # Recheck inside the transaction that creates the independent space file.
        if not await self.visible(Records(session, self.tenant_id, self.user_id)):
            return False
        self.registered = await super().register_copy(session, task_id, marker, file_id, now)
        return self.registered
