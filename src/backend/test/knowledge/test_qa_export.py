from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.cache import utils
from bisheng.core.storage.minio.minio_storage import MinioStorage
from bisheng.knowledge.api.endpoints import knowledge as endpoint
from bisheng.knowledge.domain.models import knowledge_file
from bisheng.knowledge.domain.models.knowledge_file import QAKnowledge


@pytest.fixture
def export_tenant(tenant_context):
    tenant_context(1)


async def test_export_uses_browser_proxy_and_keeps_filters_across_workbooks(monkeypatch, export_tenant):
    saved = {}
    storage = object.__new__(MinioStorage)
    storage.bucket = "public"
    storage.tmp_bucket = "temporary"
    storage.minio_config = SimpleNamespace(sharepoint="storage.invalid", share_schema=False)
    storage.share_minio_client = Mock()
    storage.share_minio_client.presigned_get_object.side_effect = lambda bucket, name, **kwargs: (
        f"http://storage.invalid/{bucket}/{name}?signed=yes"
    )

    async def upload(object_name, file):
        saved[object_name] = file.read()

    storage.put_object_tmp = upload
    monkeypatch.setattr(utils, "get_minio_storage", AsyncMock(return_value=storage))
    monkeypatch.setattr(endpoint.KnowledgeService, "ajudge_qa_knowledge_write", AsyncMock())
    monkeypatch.setattr(endpoint, "_audit_qa", Mock())
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setattr(knowledge_file, "get_async_db_session", lambda: AsyncSession(engine))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(QAKnowledge.__table__.create)
        async with AsyncSession(engine) as session:
            for i in (1, 2, 3):
                session.add(
                    QAKnowledge(
                        id=i,
                        knowledge_id=12,
                        tenant_id=1,
                        questions=[f"Q{i}", f"Alias{i}"],
                        answers=f'["=A{i}"]',
                        status=int(i == 3),
                    )
                )
            await session.commit()
        response = await endpoint.get_qa_export_url(
            qa_knowledge_id=12, max_lines=1, keyword="A", status=0, login_user=Mock()
        )
    finally:
        await engine.dispose()
    urls = response.data["file_list"]
    assert len(urls) == 2
    for i, url in zip((2, 1), urls, strict=True):
        assert url.startswith("/object/temporary/") and url.endswith(".xlsx?signed=yes")
        content = saved[url.split("?")[0].split("/")[-1]]
        sheet = load_workbook(BytesIO(content), data_only=True).active
        assert list(sheet.values) == [("Question", "Answer", "Similar question 1"), (f"Q{i}", f"=A{i}", f"Alias{i}")]
    template = await endpoint.get_export_url()
    assert template.data["url"] == "/object/temporary/qa_export_template.xlsx?signed=yes"


async def test_export_requires_write_before_listing_rows(monkeypatch):
    query = AsyncMock()
    monkeypatch.setattr(endpoint.knowledge_imp, "list_qa_by_knowledge_id", query)
    monkeypatch.setattr(endpoint.KnowledgeService, "ajudge_qa_knowledge_write", AsyncMock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        await endpoint.get_qa_export_url(qa_knowledge_id=12, login_user=Mock())
    query.assert_not_awaited()
