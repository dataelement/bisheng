"""Parse a built-in sample file with the saved loader (F001 AC-11, setup guide step 4).

The temporary-file pipeline picks the loader by ``knowledges.loader_provider`` exactly as
knowledge files do. It stops after loading: no knowledge base, no vector store, no image upload.
"""

import asyncio
import shutil
import tempfile
from pathlib import Path

from bisheng.common.services.config_service import settings
from bisheng.knowledge.rag.pipeline.types import PipelineConfig, PipelineStage
from bisheng.knowledge.rag.temp_file_pipeline import TempFilePipeline
from bisheng.selfcheck.domain.services.run_service import mask

SAMPLE = Path(__file__).resolve().parents[3] / "selfcheck" / "assets" / "sample.pdf"
MAX_CHARS = 300
TIMEOUT = 120
# Provider key → the name the setup guide shows.
LABELS = {
    "etl4lm": "ETL4LM",
    "mineru": "MinerU",
    "mineru_v4": "MinerU V4",
    "paddle_ocr": "PaddleOCR",
    "minicpm_ocr": "MiniCPM-OCR",
    "local": "平台内置解析",
}


async def _provider() -> str:
    return ((await settings.async_get_knowledge()).loader_provider or "").strip() or "etl4lm"


async def parse_sample(user_id: int) -> dict:
    provider = await _provider()
    label = LABELS.get(provider, provider)
    with tempfile.TemporaryDirectory(prefix="onboarding_parse_") as tmp:
        # A copy: loaders may write next to their input.
        path = Path(tmp) / SAMPLE.name
        shutil.copyfile(SAMPLE, path)
        try:
            pipeline = TempFilePipeline(invoke_user_id=user_id, local_file_path=str(path), file_name=SAMPLE.name)
            async with asyncio.timeout(TIMEOUT):
                result = await pipeline.arun(PipelineConfig(stop_at=PipelineStage.LOAD))
        except TimeoutError:
            return {
                "success": False,
                "provider": provider,
                "reason": f"用 {label} 解析样例文件, {TIMEOUT} 秒内没有完成",
            }
        except Exception as e:
            reason = f"用 {label} 解析样例文件失败 (技术细节: {type(e).__name__}: {e})"
            return {"success": False, "provider": provider, "reason": mask(reason)[:500]}
    text = "\n".join(doc.page_content for doc in result.documents or [] if doc.page_content).strip()
    if not text:
        return {"success": False, "provider": provider, "reason": f"用 {label} 解析样例文件, 没有解析出文字"}
    return {"success": True, "provider": provider, "text": text[:MAX_CHARS]}
