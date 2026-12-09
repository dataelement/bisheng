"""Temporary mobile problem reports. The tmp bucket expires the objects."""

import json
import re
import uuid
from urllib.parse import urlsplit

from fastapi import Request
from minio.error import S3Error

from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError

REPORT_ID = re.compile(r"^[0-9a-fA-F]{32}$")
OBJECT_PREFIX = "dsh/mobile/problem-logs/"
_KINDS = ("http", "resource", "document", "console", "ticket")
_PHASES = frozenset({"consuming", "target", "ready"})
_EVENTS = frozenset({"http_error", "resource_error", "probe", "retry", "ticket_failed"})
_SECRET = re.compile(
    r"ticket|token|cookie|authorization|password|session_?id|\bbearer\b|\bbasic\b",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_PHONE = re.compile(r"(?:^|\D)(1\d{10})(?:\D|$)")
EXPIRED_MESSAGE = "报告已过期或不存在"


def problem_object_name(report_id: str, tenant_id: int) -> str:
    if not isinstance(tenant_id, int) or isinstance(tenant_id, bool) or tenant_id <= 0:
        raise DshAuthorizationUnavailableError()
    return f"{OBJECT_PREFIX}{tenant_id}/{report_id}.json"


def normalize_report_id(value) -> str:
    if isinstance(value, str) and REPORT_ID.fullmatch(value.strip()):
        return value.strip().lower()
    return uuid.uuid4().hex


def redact_problem_message(value) -> str | None:
    if not isinstance(value, str):
        return None
    # Credential values can span words; discard their whole tail before truncating.
    text = _SECRET.split(" ".join(value.split()), maxsplit=1)[0]
    kept = [part for part in text.split(" ") if part and not _leaks(part)]
    cleaned = " ".join(kept).strip()
    return cleaned[:80] or None


def problem_log_path(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = urlsplit(value.strip()).path
    return path or None


def sanitize_problem_report(body: dict, *, user_id, tenant_id, report_id: str) -> dict:
    records = []
    raw_records = body.get("records")
    if isinstance(raw_records, list):
        for item in raw_records:
            if not isinstance(item, dict) or len(records) == 50:
                continue
            record = _record(item)
            if record is None:
                continue
            records.append(record)
    return {
        "reportId": report_id,
        "userId": user_id,
        "tenantId": tenant_id,
        "appVersion": redact_problem_message(body.get("appVersion") or body.get("app_version")),
        "total": body.get("total") if isinstance(body.get("total"), int) else None,
        "counts": _counts(body.get("counts")),
        "records": records,
    }


class ProblemLogBucket:
    async def put_if_absent(self, name: str, payload: bytes) -> None:
        raise NotImplementedError

    async def get(self, name: str) -> bytes | None:
        raise NotImplementedError


class MinioProblemLogBucket(ProblemLogBucket):
    def __init__(self, storage):
        self.storage = storage

    async def put_if_absent(self, name: str, payload: bytes) -> None:
        await self.storage.put_object_if_absent(
            bucket_name=self.storage.tmp_bucket,
            object_name=name,
            payload=payload,
            content_type="application/json",
        )

    async def get(self, name: str) -> bytes | None:
        try:
            return await self.storage.get_object(bucket_name=self.storage.tmp_bucket, object_name=name)
        except S3Error as error:
            if error.code == "NoSuchKey":
                return None
            raise


async def problem_log_bucket(request: Request) -> ProblemLogBucket:
    override = getattr(request.app.state, "problem_log_bucket", None)
    if override is not None:
        return override
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    return MinioProblemLogBucket(await get_minio_storage())


async def save_problem_report(bucket: ProblemLogBucket, report_id: str, payload: dict) -> str:
    name = problem_object_name(report_id, payload["tenantId"])
    await bucket.put_if_absent(name, json.dumps(payload, ensure_ascii=False).encode())
    return report_id


async def read_problem_report(bucket: ProblemLogBucket, report_id: str, *, tenant_id: int) -> bytes | None:
    if not isinstance(report_id, str) or not REPORT_ID.fullmatch(report_id):
        return None
    return await bucket.get(problem_object_name(report_id.lower(), tenant_id))


def _record(item: dict) -> dict | None:
    kind = _text(item.get("kind"))
    if kind is not None and kind not in _KINDS:
        return None
    record = {
        "kind": kind,
        "path": problem_log_path(item.get("path")),
        "status": item.get("status") if isinstance(item.get("status"), int) else None,
        "message": redact_problem_message(item.get("message")),
        "at": redact_problem_message(item.get("at")),
        "phase": _choice(item.get("phase"), _PHASES),
        "event": _choice(item.get("event"), _EVENTS),
    }
    if all(value is None for value in record.values()):
        return None
    return record


def _counts(value) -> dict:
    if not isinstance(value, dict):
        return {}
    counts = {}
    for kind in _KINDS:
        item = value.get(kind)
        if isinstance(item, int):
            counts[kind] = item
    return counts


def _choice(value, allowed: frozenset[str]) -> str | None:
    text = _text(value)
    if text in allowed:
        return text
    return None


def _text(value) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _leaks(part: str) -> bool:
    return bool(_SECRET.search(part) or _URL.search(part) or "@" in part or _PHONE.search(part))
