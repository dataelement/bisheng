"""Fence an in-flight chat copy against hide, reindex and replacement."""

from bisheng.dsh.domain.repositories.work_files import Records, WorkFiles
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden


class ChatCopyFiles(WorkFiles):
    def __init__(self, tenant_id, user_id, item, verify_source, **kwargs):
        super().__init__(tenant_id, user_id, **kwargs)
        self.item = item
        self.verify_source = verify_source
        self.registered = False

    async def visible(self, rows):
        # Hide takes the same row lock before inserting its independent tombstone.
        current = await rows.one(LibraryChatItem, lock=True, item_id=self.item.item_id)
        return (
            current is not None
            and current.availability == "ready"
            and current.revision == self.item.revision
            and current.identity_key == self.item.identity_key
            and current.source_kind == self.item.source_kind
            and current.source_id == self.item.source_id
            and current.chat_id == self.item.chat_id
            and current.source_file_id == self.item.source_file_id
            and current.storage_key == self.item.storage_key
            and current.name == self.item.name
            and current.size == self.item.size
            and not await rows.one(LibraryHidden, lock=True, identity_key=current.identity_key)
        )

    async def lock_copy_source(self, session, task, now):
        # Match download/reconciliation lock order. A ready index can outlive a revoked source.
        self.registered = await self.verify_source(session) and await self.visible(
            Records(session, self.tenant_id, self.user_id)
        )
        return self.registered
