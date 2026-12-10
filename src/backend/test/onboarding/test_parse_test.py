"""F001 setup guide step 4 (AC-11): parse a built-in sample file with the saved loader.

``parse_sample`` copies ``selfcheck/assets/sample.pdf`` to a temp dir, loads it through the
temporary-file pipeline (same loader selection as knowledge files, stopped after loading:
no knowledge base, no vector store), and returns the first 300 characters or a Chinese reason.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.onboarding.domain.services import parse_test

SUPER = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1, is_global_super=True)
NORMAL = SimpleNamespace(user_id=7, user_name="alice", tenant_id=1, is_global_super=False)


class FakePipeline:
    text = "样例文件 " * 100
    error: Exception | None = None
    seen: dict = {}

    def __init__(self, invoke_user_id, local_file_path, file_name, **kwargs):
        FakePipeline.seen = {"user": invoke_user_id, "path": local_file_path, "name": file_name, **kwargs}

    async def arun(self, config=None):
        FakePipeline.seen["stop_at"] = config.stop_at
        FakePipeline.seen["exists"] = Path(FakePipeline.seen["path"]).is_file()
        if FakePipeline.error:
            raise FakePipeline.error
        return SimpleNamespace(documents=[SimpleNamespace(page_content=FakePipeline.text)])


@pytest.fixture
def pipeline(monkeypatch):
    FakePipeline.text, FakePipeline.error, FakePipeline.seen = "样例文件 " * 100, None, {}
    monkeypatch.setattr(parse_test, "TempFilePipeline", FakePipeline)

    async def provider():
        return "etl4lm"

    monkeypatch.setattr(parse_test, "_provider", provider)
    return FakePipeline


async def test_success_returns_the_first_300_characters(pipeline):
    from bisheng.knowledge.rag.pipeline.types import PipelineStage

    result = await parse_test.parse_sample(SUPER.user_id)
    assert result["success"] is True
    assert result["provider"] == "etl4lm"
    assert len(result["text"]) == parse_test.MAX_CHARS == 300
    assert pipeline.seen["user"] == 1
    assert pipeline.seen["name"] == "sample.pdf"
    assert pipeline.seen["stop_at"] == PipelineStage.LOAD
    assert pipeline.seen["exists"]
    # The shipped fixture is never handed to the loader itself.
    assert Path(pipeline.seen["path"]) != parse_test.SAMPLE
    assert not Path(pipeline.seen["path"]).exists()


async def test_failure_gives_a_chinese_reason_without_secrets(pipeline):
    pipeline.error = ConnectionError("http://user:pw@etl:8180 refused api_key=sk-abcdefghijk")
    result = await parse_test.parse_sample(SUPER.user_id)
    assert result["success"] is False
    assert result["reason"].startswith("用 etl4lm 解析样例文件失败")
    assert "pw@" not in result["reason"] and "sk-abcdefghijk" not in result["reason"]


async def test_empty_text_is_a_failure(pipeline):
    pipeline.text = "   "
    result = await parse_test.parse_sample(SUPER.user_id)
    assert result["success"] is False
    assert "没有解析出文字" in result["reason"]


def test_sample_ships_with_the_backend():
    assert parse_test.SAMPLE.is_file()


def _client(user) -> TestClient:
    from bisheng.main import _EXCEPTION_HANDLERS
    from bisheng.onboarding.api.router import router

    app = FastAPI(exception_handlers=_EXCEPTION_HANDLERS)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    return TestClient(app)


def test_parse_test_endpoint(pipeline):
    body = _client(SUPER).post("/api/v1/onboarding/parse-test").json()
    assert body["status_code"] == 200
    assert body["data"]["success"] is True


def test_parse_test_is_super_admin_only(pipeline):
    assert _client(NORMAL).post("/api/v1/onboarding/parse-test").json()["status_code"] == 28202
    assert pipeline.seen == {}
