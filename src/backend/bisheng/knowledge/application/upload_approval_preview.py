"""Let an approver read a staged file before deciding (F027).

The earlier design refused this ("审批前预览 不做, 避免批准前的字节被当内容读").
The requirement changed: an approver asked to admit a file they cannot open has
to approve blind, which is exactly the decision the approval exists to inform.

Three constraints shape the implementation:

* **The bytes never become a knowledge file.** Parsing runs on a worker-local
  copy of the staged object; nothing is registered, nothing is projected to FGA.
* **Authorization is per-batch, not per-space.** The reader must be the
  applicant, an administrator, or a holder of a task on this very approval
  instance — deliberately *not* "anyone who can see the space", because the
  batch is not part of the space yet (AC-21).
* **Repeated views must be cheap.** Parsing a PDF is slow; the cache key is
  derived from the staged digest, so reopening the panel reuses the result.
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from bisheng.knowledge.application import upload_approval_staging

logger = logging.getLogger(__name__)

SCENARIO_CODE = "knowledge_space_upload_request"


class UploadApprovalPreviewDenied(PermissionError):
    """The reader may not see this batch's bytes."""


@dataclass(frozen=True, slots=True)
class StagedPreview:
    parse_type: str
    file_url: str
    chunks: list[dict]
    partitions: list | dict | None


def cache_key_for(*, request_id: int, index: int, sha256: str) -> str:
    """Stable per staged object: the same bytes are only parsed once."""
    digest = (sha256 or "").lower()[:16] or "unknown"
    return f"space_upload_approval_preview:{int(request_id)}:{int(index)}:{digest}"


async def read_staged_preview(
    *,
    row,
    item: dict,
    login_user,
    check_reader=None,
    parser=None,
) -> StagedPreview:
    """Parse one staged item for an authorized reader.

    ``check_reader`` is injected so the caller owns the authorization decision;
    the default refuses everything rather than silently allowing a read.
    """
    if check_reader is None:
        raise UploadApprovalPreviewDenied("no reader authorization configured")

    staged_object = item.get("staged_object")
    if not staged_object:
        # Declared but never uploaded, or already released after execution.
        raise FileNotFoundError("this file has no staged bytes to preview")

    await check_reader()

    parse = parser or _default_parser
    key = cache_key_for(request_id=int(row.id), index=int(item["index"]), sha256=str(item.get("sha256") or ""))
    return await parse(row=row, item=item, login_user=login_user, cache_key=key)


async def _default_parser(*, row, item: dict, login_user, cache_key: str) -> StagedPreview:
    from bisheng.api.v1.schemas import KnowledgeFileOne, KnowledgeFileProcess
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

    file_name = str(item.get("name") or "file")
    with tempfile.TemporaryDirectory(prefix="f027-preview-") as workspace:
        # `file_download` strips a leading legacy md5 prefix up to the first "_",
        # so the digest leads and the real name survives intact.
        local_path = Path(workspace) / f"{str(item.get('sha256') or '')[:16] or 'staged'}_{file_name}"
        await upload_approval_staging.download_to_path(item, str(local_path))

        request = KnowledgeFileProcess(
            knowledge_id=int(row.space_id),
            file_list=[KnowledgeFileOne(file_path=str(local_path))],
        )
        parse_type, file_url, chunks, partitions = await KnowledgeService.parse_staged_file(
            login_user, request, cache_key=cache_key
        )

    return StagedPreview(
        parse_type=str(parse_type or ""),
        file_url=str(file_url or ""),
        chunks=[chunk.model_dump(mode="json") if hasattr(chunk, "model_dump") else dict(chunk) for chunk in chunks],
        partitions=partitions,
    )


async def _is_approver_of(instance_id: int | None, user_id: int) -> bool:
    """A task on *this* instance is what makes someone an approver of it."""
    if instance_id is None:
        return False
    from bisheng.approval.domain.repositories.approval_instance_repository import (
        ApprovalInstanceRepository,
    )

    tasks = await ApprovalInstanceRepository.list_tasks(int(instance_id))
    return any(int(getattr(task, "approver_user_id", -1) or -1) == int(user_id) for task in tasks)
