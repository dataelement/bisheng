"""SPACE upload dedup ignores rows the file list hides (non-primary revisions).

Community report: after deleting every visible file, re-uploading the same file
still answered "duplicate" and the content never reached retrieval. The write-path
dedup matched rows the list never shows, so the user could neither see nor delete
what blocked the upload. The real add_file, preparation and SQL run here; only
storage, permission and queue transports are isolated (see ``test_kn_upload``).
"""

import sqlalchemy as sa

from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile, KnowledgeFileStatus
from test.knowledge_unification import test_kn_upload as fixtures

store = fixtures.store
tenant = fixtures.tenant
business = fixtures.business
admission = fixtures.admission
processing = fixtures.processing
application = fixtures.application
files = fixtures.files
legacy = fixtures.legacy
upload = fixtures.upload


async def _file_ids(upload) -> set[int]:
    async with upload.context.sessions() as session:
        rows = await session.execute(sa.select(KnowledgeFile.id).where(KnowledgeFile.knowledge_id == 40))
        return {row[0] for row in rows}


async def test_visible_primary_still_blocks_same_upload(upload):
    seeded = await _file_ids(upload)
    (first,) = await upload.service.add_file(40, ["opaque-document"])
    upload.publish.reset_mock()

    (second,) = await upload.service.add_file(40, ["opaque-document"])

    assert second.id == first.id
    assert second.status == KnowledgeFileStatus.FAILED.value
    upload.publish.assert_not_called()
    assert await _file_ids(upload) - seeded == {first.id}


async def test_hidden_non_primary_leftover_does_not_block_reupload(upload):
    seeded = await _file_ids(upload)
    (first,) = await upload.service.add_file(40, ["opaque-document"])
    # Leave the row behind as a non-primary revision: the file list hides it,
    # so from the user's side the space no longer contains this file.
    async with upload.context.sessions() as session:
        await session.execute(
            sa.update(KnowledgeDocumentVersion)
            .where(KnowledgeDocumentVersion.knowledge_file_id == first.id)
            .values(is_primary=False)
        )
        await session.commit()
    upload.publish.reset_mock()

    (second,) = await upload.service.add_file(40, ["opaque-document"])

    assert second.id != first.id
    assert second.status != KnowledgeFileStatus.FAILED.value
    upload.publish.assert_called_once()
    assert upload.publish.call_args.kwargs["file_id"] == second.id
    async with upload.context.sessions() as session:
        primary = (
            await session.execute(
                sa.select(KnowledgeDocumentVersion.is_primary).where(
                    KnowledgeDocumentVersion.knowledge_file_id == second.id
                )
            )
        ).scalar_one()
    assert primary is True
    assert await _file_ids(upload) - seeded == {first.id, second.id}
