"""Web read model. No changes to the desktop directory, device protocol or chat originals."""

import asyncio
import re
import time
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from loguru import logger

from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.schemas.work_files import Copy
from bisheng.dsh.domain.services.work_files import WorkFileService, digest
from bisheng.dsh.infrastructure.work_files import WorkObjects
from bisheng.knowledge.domain.upload_policy import is_supported_upload_filename
from bisheng.workstation.domain.models.library import LibraryChatItem
from bisheng.workstation.domain.services.library_copy import chat_copy_task, copy_chat_file, copy_result
from bisheng.workstation.domain.services.library_history import history_state, resolve_chat_items

ENTRY = r"[cw]_[0-9a-f]{32}"
SCAN_LIMIT = 100
PROBE_LIMIT = 50


def require(ok, status=404):
    if not ok:
        raise HTTPException(status, "Library item unavailable")


async def _after(cursor, context):
    if cursor and cursor.startswith("resume."):
        require(re.fullmatch(r"resume\.[0-9a-f]{32}", cursor), 400)
        cursor = await (await get_redis_client()).aget(f"library:cursor:{context}:{cursor}")
        require(cursor, 400)
    try:
        key = decode_cursor(cursor, expected_key_len=2, expected_context=context)
    except (CursorDecodeError, AttributeError, ValueError) as exc:
        raise HTTPException(400, "Invalid library cursor") from exc
    if key is not None:
        stamp, name = key
        require(type(stamp) is int and 0 <= stamp < 2**63 and isinstance(name, str) and re.fullmatch(ENTRY, name), 400)
    return key


class LibraryObjects(WorkObjects):
    async def exists(self, key):
        # A network failure must never look like an expired file. Do not probe any other tenant's bucket.
        try:
            await asyncio.to_thread(self.storage.minio_client_sync.stat_object, self.bucket, key)
        except Exception as exc:
            if getattr(exc, "code", None) in ("NoSuchKey", "NoSuchObject", "NotFound"):
                return False
            logger.warning("Library object metadata unavailable ({})", type(exc).__name__)
            raise HTTPException(503, "Cannot check file availability") from exc
        return True


class LibraryService:
    def __init__(self, user, repo, objects, capacity, *, clock=time.time):
        self.user, self.repo, self.objects = user, repo, objects
        self.now = lambda: int(clock())
        self.work = (
            WorkFileService(
                WorkFiles(user.tenant_id, user.user_id, repo.sessions), objects, tenant_limit=capacity, clock=clock
            )
            if capacity > 0
            else None
        )

    def _work(self):
        require(self.work, 503)
        return self.work

    async def _visible(self, rows, limit):
        chats = [x.record for x in rows if isinstance(x.record, LibraryChatItem)]
        verified = await resolve_chat_items(self.user, chats) if chats else {}
        semaphore = asyncio.Semaphore(8)

        # Never probe revoked rows. Distinct deliveries can reference the same object.
        selected = []
        scanned = 0
        for row in rows:
            scanned += 1
            record = row.record
            key = verified.get(record.item_id) if isinstance(record, LibraryChatItem) else record.object_key
            if key:
                selected.append((row, key))
                if len(selected) == min(limit, PROBE_LIMIT):
                    break

        async def probe(key):
            async with semaphore:
                return key, await self.objects.exists(key)

        unique = {key for _, key in selected}
        exists = dict(await asyncio.gather(*(probe(key) for key in unique)))
        items = []
        for row, key in selected:
            if not exists[key]:
                continue
            record = row.record
            chat = isinstance(record, LibraryChatItem)
            timestamp = datetime.fromtimestamp(row.modified / 1000, tz=UTC)
            data = {
                "entry_id": row.entry_id,
                "name": record.name if chat else record.filename,
                "source": "chat" if chat else "work",
                "size_bytes": record.size,
                "revision": record.revision if chat else record.version_id,
                "modified_at": timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            }
            if chat:
                data.update(
                    conversation_id=record.chat_id,
                    conversation_kind=row.conversation_kind,
                    actions=["download", "open_conversation", "copy", "hide"],
                )
            else:
                data["actions"] = (
                    ["download", "copy", "remove"]
                    if is_supported_upload_filename(record.filename)
                    else ["download", "remove"]
                )
            items.append(data)
        return items, scanned

    async def list_items(self, *, q="", source="all", order="desc", cursor=None, limit=50):
        keyword = q.strip().lower()
        context = digest(self.user.tenant_id, self.user.user_id, source, order, keyword)
        after = await _after(cursor, context)
        state = await history_state(self.user) if source != "work" else "complete"
        rows = await self.repo.candidates(
            source=source,
            keyword=keyword,
            asc=order == "asc",
            after=after,
            limit=SCAN_LIMIT + 1,
            now=self.now(),
            work_enabled=self.work is not None,
        )
        items, scanned = await self._visible(rows[:SCAN_LIMIT], limit)
        token = None
        if scanned < len(rows):
            last = rows[scanned - 1]
            token = encode_cursor(last.key, context=context)
            if not items or items[-1]["entry_id"] != last.entry_id:
                # Normal cursors contain a readable entry ID. Keep private scan boundaries server-side.
                handle = "resume." + uuid4().hex
                await (await get_redis_client()).aset(f"library:cursor:{context}:{handle}", token, expiration=3600)
                token = handle
        return {"items": items, "history_state": state, "next_cursor": token}

    async def _chat(self, ident, revision):
        async with self.repo.chat(ident) as (item, hidden, _):
            require(item and not hidden and item.availability == "ready")
            require(item.revision == revision, 409)
        key = (await resolve_chat_items(self.user, [item])).get(ident)
        require(key and await self.objects.exists(key))
        return item, key

    async def download(self, entry_id, revision):
        ident = entry_id[2:]
        if entry_id.startswith("w_"):
            result = await self._work().download(ident, revision)
            return {"url": result["url"], "expires_at": result["expires_at"]}
        original, key = await self._chat(ident, revision)
        async with self.repo.transaction() as db:
            # Match reconciliation lock order: live source and session, then projection and hide marker.
            verified = await resolve_chat_items(self.user, [original], lock_db=db)
            require(verified.get(ident) == key)
            item, hidden = await self.repo.read_chat(db, ident, lock=True)
            require(item and not hidden and item.availability == "ready")
            require(item.revision == revision and item.identity_key == original.identity_key, 409)
            return {"url": await self.objects.sign(key, 300), "expires_at": str(self.now() + 300)}

    async def remove(self, entry_id, revision, request_id):
        ident = entry_id[2:]
        if entry_id.startswith("w_"):
            receipt = await self._work().remove(ident, revision, request_id)
            return {"removed_at": receipt["removed_at"]}
        receipt_key = digest(ident, revision, request_id)
        async with self.repo.chat(ident) as (item, hidden, db):
            if not item:
                stamp = await self.repo.hidden_receipt(db, receipt_key)
                require(stamp is not None)
                return {"removed_at": str(stamp)}
            require(item.revision == revision, 409)
            if hidden:
                return {"removed_at": str(hidden.hidden_at)}
        original, _ = await self._chat(ident, revision)
        async with self.repo.chat(ident, lock=True) as (item, hidden, db):
            require(item and item.availability == "ready")
            require(item.revision == revision and item.identity_key == original.identity_key, 409)
            if hidden:
                return {"removed_at": str(hidden.hidden_at)}
            now = self.now()
            self.repo.hide(db, item, now, receipt_key)
            return {"removed_at": str(now)}

    @staticmethod
    def _task(prefix, receipt):
        return copy_result(receipt, prefix)

    async def copy(self, entry_id, body, space):
        if entry_id.startswith("w_"):
            command = Copy(
                version_id=body.revision, request_id=body.request_id, space_id=body.space_id, parent_id=body.parent_id
            )
            return self._task("w_", await self._work().copy(entry_id[2:], command, space))
        receipt = await copy_chat_file(self.user, space, body, lambda: self._chat(entry_id[2:], body.revision))
        return self._task("c_", receipt)

    async def task(self, task_id):
        ident = task_id[2:]
        if task_id.startswith("w_"):
            require(re.fullmatch("[0-9a-f]{64}", ident) and await self.repo.is_copy(ident))
            return self._task("w_", await self._work().task(ident))
        require(task_id.startswith("c_"))
        return self._task("c_", await chat_copy_task(self.user, ident))
