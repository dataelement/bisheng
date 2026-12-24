"""Exercise the production HTTP log boundary in process, without external services."""

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from loguru import logger

from bisheng.common.errcode.http_error import NotFoundError, ServerError
from bisheng.core.logger import TraceIdFilter
from bisheng.main import _EXCEPTION_HANDLERS
from bisheng.utils.http_middleware import CustomMiddleware


@pytest.mark.parametrize(
    "case,status,code,severity",
    [
        ("ok", 200, 200, None),
        ("invalid", 200, 422, "WARNING"),
        ("missing", 200, 404, "WARNING"),
        ("upstream", 200, 503, "ERROR"),
        ("wrapped", 200, 10001, "ERROR"),
        ("unexpected", 500, 500, "ERROR"),
    ],
)
async def test_request_log_boundary(case, status, code, severity):
    """AC-02, AC-03: one timed access record, no query or validation data, and one diagnostic per failure."""
    app = FastAPI(exception_handlers=_EXCEPTION_HANDLERS)
    app.add_middleware(CustomMiddleware)

    @app.get("/health/{kind}")
    async def probe(kind: str, number: int = 1):
        if kind == "missing":
            raise NotFoundError(msg="private-detail")
        if kind == "upstream":
            raise HTTPException(503, "private-detail")
        if kind == "wrapped":
            raise ServerError(code=10001, exception=RuntimeError("private-detail"))
        if kind == "unexpected":
            raise RuntimeError("backend unavailable")
        return {"status_code": 200}

    records = []
    sink = logger.add(lambda message: records.append(message.record), level="DEBUG", filter=TraceIdFilter())
    try:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", trust_env=False) as client:
            response = await client.get(
                f"/health/{case}",
                params={"number": "private-detail" if case == "invalid" else 1, "token": "private-token"},
                headers={"X-Trace-ID": "e2e-logging-trace"},
            )
    finally:
        logger.remove(sink)

    assert response.status_code == status
    assert response.json()["status_code"] == code
    events = [r for r in records if r["name"] in {"bisheng.utils.http_middleware", "bisheng.main"}]
    assert all("private-" not in r["message"] for r in events)
    assert all(r["extra"]["trace_id"] == "e2e-logging-trace" for r in events)
    assert [r["level"].name for r in events if r["message"].startswith("HTTP request started")] == ["DEBUG"]
    access = [r for r in events if r["level"].name == "INFO"]
    assert len(access) == 1
    assert access[0]["message"].startswith("HTTP_ACCESS_METRIC |")
    assert f"GET /health/{case} | status_code={status} | process_time=" in access[0]["message"]
    failures = [r for r in events if r["level"].no >= 30]
    assert [r["level"].name for r in failures] == ([severity] if severity else [])
    if case == "unexpected":
        assert failures[0]["exception"].traceback is not None
    else:
        assert response.headers["X-Trace-ID"] == "e2e-logging-trace"
        assert float(response.headers["X-Process-Time"]) >= 0
