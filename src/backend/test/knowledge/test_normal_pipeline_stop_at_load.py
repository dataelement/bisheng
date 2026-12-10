"""Stopping at the load stage returns the loaded documents (F001 setup-guide test parse)."""

import asyncio

from langchain_core.documents import Document

from bisheng.knowledge.rag.pipeline.base import NormalPipeline
from bisheng.knowledge.rag.pipeline.types import PipelineConfig, PipelineStage


class _Loader:
    def load(self):
        return [Document(page_content="hello")]

    async def aload(self):
        return self.load()


def test_sync_run_stopping_at_load_keeps_documents():
    result = NormalPipeline(loader=_Loader()).run(PipelineConfig(stop_at=PipelineStage.LOAD))
    assert [d.page_content for d in result.documents] == ["hello"]


def test_async_run_stopping_at_load_keeps_documents():
    result = asyncio.run(NormalPipeline(loader=_Loader()).arun(PipelineConfig(stop_at=PipelineStage.LOAD)))
    assert [d.page_content for d in result.documents] == ["hello"]
