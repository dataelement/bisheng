"""Three-step application for a viewer's upload batch (F027).

Why a separate interface instead of routing the existing upload endpoints into
an approval (design decision 9):

* the native upload entries each check ``upload_file`` *before* the upload
  application runs, so a viewer never reaches a shared choke point;
* WeKnora uploads arrive one HTTP request per file, so "a batch" does not exist
  on the server — approval routing there would mean one approval per file;
* ``SpaceUploadApplication._admit_destination`` is shared with the open API, MCP
  and channel uploads, which must keep returning 18040 for a viewer (AC-37).

So the client states its batch up front (``create_request``), pushes each file
(``put_item``), then asks for the decision (``submit``). Staging happens before
the gate is called — the gate creates the first-node to-do synchronously, and an
approver must never be able to approve bytes that have not arrived yet.
"""

from __future__ import annotations

import logging
import re

from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision, ApprovalGateRequest
from bisheng.approval.domain.services.approval_gate import ApprovalGate
from bisheng.approval.domain.services.knowledge_space_upload_scenario_handler import SCENARIO_CODE
from bisheng.common.errcode.approval import ApprovalScenarioDisabledError
from bisheng.common.errcode.knowledge_space import (
    SpaceFileFormatError,
    SpaceFolderDepthError,
    SpaceFolderUploadCountExceededError,
    SpacePermissionDeniedError,
    SpaceTenantMismatchError,
    SpaceUploadApprovalLimitError,
    SpaceUploadApprovalNotRequiredError,
    SpaceUploadRequestIncompleteError,
    SpaceUploadRequestNotFoundError,
    SpaceUploadRequestNotWritableError,
)
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository
from bisheng.knowledge.domain.upload_policy import validate_knowledge_upload_file

logger = logging.getLogger(__name__)

#: One batch may not be larger than a folder upload: same product ceiling, same
#: error, so the applicant sees one rule rather than two.
MAX_BATCH_FILES = 1000
#: Deepest folder chain allowed inside the destination; mirrors
#: ``MAX_FOLDER_LEVEL`` for a normal folder upload.
MAX_RELATIVE_DEPTH = 10
#: In-flight batches (draft → failed) one applicant may hold at once.
DEFAULT_MAX_IN_FLIGHT = 5
#: Files listed inline in the approval payload; execution reads the manifest.
PAYLOAD_FILE_LIMIT = 200

_BATCH_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,64}$")


class UploadRequestNotWritable(SpaceUploadRequestNotWritableError):
    """The batch already left the draft state; no byte may be added to it."""


class UploadRequestIncomplete(SpaceUploadRequestIncompleteError):
    """Submit was called while some declared items still have no bytes."""


def _plain_name(value: str | None) -> str:
    name = str(value or "").strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise SpaceFileFormatError()
    return name


class UploadApprovalSubmitApplication:
    """Create / fill / submit one staged upload batch."""

    def __init__(
        self,
        *,
        space,
        session_factory=None,
        repository: UploadApprovalRepository | None = None,
        staging=None,
        scenario_repository=None,
        gate: ApprovalGate | None = None,
        department_space_lookup=None,
        space_lookup=None,
        quota_check=None,
        max_in_flight: int | None = None,
    ):
        self.space = space
        self._session_factory = session_factory
        self._repository = repository or UploadApprovalRepository()
        self._staging = staging
        self._scenario_repository = scenario_repository
        self._gate = gate
        self._department_space_lookup = department_space_lookup
        self._space_lookup = space_lookup
        self._quota_check = quota_check
        self._max_in_flight = DEFAULT_MAX_IN_FLIGHT if max_in_flight is None else int(max_in_flight)

    # ── step 1: declare the batch ────────────────────────────────────────────

    async def create_request(self, *, space_id: int, parent_id: int | None, batch_key: str, items: list[dict]) -> dict:
        if not _BATCH_KEY.match(str(batch_key or "")):
            raise ValueError("batch_key must be 8-64 characters of [A-Za-z0-9._:-]")
        manifest = self._normalize_items(items)

        space = await self._load_space(space_id)
        if parent_id is not None:
            await self.space._get_folder_for_action(space_id, parent_id)

        # AC-22: eligibility is the *current* visibility, and a folder target is
        # its own permission object.
        target_type = "folder" if parent_id is not None else "knowledge_space"
        target_id = parent_id if parent_id is not None else space_id
        await self.space._require_action(target_type, target_id, "visible")
        if await self.space._check_action(target_type, target_id, "upload_file"):
            # AC-07: the capability changed under the client's feet (an editor
            # was granted after the page opened). Do not create an approval
            # nobody needs.
            raise SpaceUploadApprovalNotRequiredError()

        await self._require_scenario_enabled()
        total_bytes = sum(int(item["size"]) for item in manifest)
        await self._precheck_quota(space, total_bytes)

        login_user = self.space.login_user
        async with self._session() as session:
            existing = await self._repository.afind_by_batch_key(
                session, tenant_id=login_user.tenant_id, applicant_user_id=login_user.user_id, batch_key=batch_key
            )
            if existing is not None:
                return self._describe(existing)
            open_count = await self._repository.acount_open_by_applicant(
                session, tenant_id=login_user.tenant_id, applicant_user_id=login_user.user_id
            )
            if open_count >= self._max_in_flight:
                raise SpaceUploadApprovalLimitError(msg=None)
            row = await self._repository.acreate(
                session,
                KnowledgeUploadApproval(
                    tenant_id=login_user.tenant_id,
                    space_id=int(space_id),
                    parent_id=int(parent_id) if parent_id is not None else None,
                    applicant_user_id=login_user.user_id,
                    applicant_user_name=getattr(login_user, "user_name", "") or str(login_user.user_id),
                    batch_key=batch_key,
                    status=UploadApprovalStatus.DRAFT,
                    file_count=len(manifest),
                    total_bytes=total_bytes,
                    file_manifest=manifest,
                ),
            )
            await session.commit()
            return self._describe(row)

    # ── step 2: push one file ────────────────────────────────────────────────

    async def put_item(
        self,
        *,
        request_id: int,
        index: int,
        file_name: str,
        size: int,
        sha256: str,
        chunks,
    ) -> dict:
        login_user = self.space.login_user
        async with self._session() as session:
            row = await self._repository.afind_by_id(
                session, tenant_id=login_user.tenant_id, request_id=int(request_id)
            )
        if row is None or row.applicant_user_id != login_user.user_id:
            raise SpaceUploadRequestNotFoundError()
        if row.status != UploadApprovalStatus.DRAFT:
            raise UploadRequestNotWritable()

        declared = next((item for item in (row.file_manifest or []) if int(item.get("index", -1)) == int(index)), None)
        if declared is None:
            raise SpaceUploadRequestIncompleteError(msg=f"item {index} was never declared")
        if str(declared.get("name")) != _plain_name(file_name):
            raise SpaceFileFormatError(msg="file name does not match the declared item")

        staged_object = await self._staging_service().put_item(
            tenant_id=login_user.tenant_id,
            request_id=int(request_id),
            index=int(index),
            file_name=file_name,
            sha256=str(sha256 or ""),
            size=int(size),
            chunks=chunks,
        )
        async with self._session() as session:
            await self._repository.amark_item(
                session,
                tenant_id=login_user.tenant_id,
                request_id=int(request_id),
                index=int(index),
                state=UploadApprovalItemState.STAGED,
                staged_object=staged_object,
            )
            await session.commit()
        return {"request_id": int(request_id), "index": int(index), "state": UploadApprovalItemState.STAGED}

    # ── step 3: ask for the decision ─────────────────────────────────────────

    async def submit(self, *, request_id: int) -> dict:
        login_user = self.space.login_user
        async with self._session() as session:
            row = await self._repository.afind_by_id(
                session, tenant_id=login_user.tenant_id, request_id=int(request_id)
            )
        if row is None or row.applicant_user_id != login_user.user_id:
            raise SpaceUploadRequestNotFoundError()
        if row.status != UploadApprovalStatus.DRAFT:
            # Submitting twice must not create a second instance (AC-06); a
            # closed batch has nothing left to submit.
            if row.instance_id is not None:
                return self._describe(row)
            raise UploadRequestNotWritable()

        pending_items = [
            item for item in (row.file_manifest or []) if item.get("state") != UploadApprovalItemState.STAGED
        ]
        if pending_items:
            raise UploadRequestIncomplete(
                msg=f"{len(pending_items)} of {len(row.file_manifest or [])} files were not uploaded"
            )

        payload = await self._build_payload(row)
        gate = self._gate or self._build_gate()
        business_key = f"upload:{row.id}"
        try:
            result = await gate.request_or_pass(
                ApprovalGateRequest(
                    tenant_id=int(row.tenant_id),
                    scenario_code=SCENARIO_CODE,
                    business_key=business_key,
                    business_resource_type="knowledge_space",
                    business_resource_id=str(row.space_id),
                    business_name=payload["space_name"],
                    applicant_user_id=int(row.applicant_user_id),
                    applicant_user_name=row.applicant_user_name,
                    payload_snapshot=payload,
                )
            )
        except ApprovalScenarioDisabledError:
            # AC-13 / AC-28: a scenario that turned off between create and
            # submit answers 18040, exactly like "no upload right". The staged
            # bytes are released — this batch can never be executed.
            await self._discard(row)
            raise SpacePermissionDeniedError() from None
        except BaseException:
            await self._discard(row)
            raise

        status = (
            UploadApprovalStatus.EXCEPTION
            if result.decision == ApprovalGateDecision.EXCEPTION
            else UploadApprovalStatus.PENDING
        )
        async with self._session() as session:
            bound = await self._repository.abind_instance(
                session, request_id=row.id, instance_id=int(result.instance_id), status=status
            )
            await session.commit()
        if not bound:
            logger.warning(
                "upload approval: batch %s was no longer a draft when the gate answered; instance=%s",
                row.id,
                result.instance_id,
            )
        if status == UploadApprovalStatus.PENDING and result.task_ids:
            await _send_approver_notification(
                instance_id=int(result.instance_id),
                task_ids=list(result.task_ids),
                applicant_user_id=int(row.applicant_user_id),
                business_name=payload["space_name"],
            )
        return {
            "request_id": int(row.id),
            "instance_id": int(result.instance_id),
            "status": status,
            "file_count": int(row.file_count),
        }

    # ── internals ────────────────────────────────────────────────────────────

    def _normalize_items(self, items: list[dict]) -> list[dict]:
        if not isinstance(items, list) or not items:
            raise SpaceFileFormatError(msg="a request must declare at least one file")
        if len(items) > MAX_BATCH_FILES:
            raise SpaceFolderUploadCountExceededError()

        seen: set[int] = set()
        manifest: list[dict] = []
        for raw in items:
            index = int(raw.get("index", -1))
            if index < 0 or index in seen:
                raise ValueError(f"item index {index} is negative or duplicated")
            seen.add(index)
            name = _plain_name(raw.get("name"))
            size = raw.get("size")
            if type(size) is not int or size < 0:
                raise ValueError(f"item {index}: size must be a non-negative integer")
            # A free-text relative path decides where the tree is rebuilt later;
            # traversal segments are dropped rather than trusted.
            parts = [
                part
                for part in str(raw.get("relative_path") or name).replace("\\", "/").split("/")
                if part and part not in (".", "..")
            ]
            if not parts:
                raise SpaceFileFormatError()
            if len(parts) - 1 > MAX_RELATIVE_DEPTH:
                raise SpaceFolderDepthError()
            # AC-35: the same format/size rules as a direct upload, applied at
            # submit time so a 3 GB .exe does not cost a staging round trip.
            validate_knowledge_upload_file(name, size)
            manifest.append(
                {
                    "index": index,
                    "name": name,
                    "size": size,
                    "sha256": str(raw.get("sha256") or "").lower(),
                    "relative_path": "/".join(parts),
                    "staged_object": None,
                    "state": UploadApprovalItemState.DECLARED,
                }
            )
        manifest.sort(key=lambda item: item["index"])
        if [item["index"] for item in manifest] != list(range(len(manifest))):
            raise ValueError("item indexes must be 0..n-1 with no gap")
        return manifest

    async def _load_space(self, space_id: int):
        from bisheng.common.errcode.knowledge_space import SpaceNotFoundError

        lookup = self._space_lookup or _load_space_row
        space = await lookup(int(space_id))
        if space is None or getattr(space, "type", None) != 3:
            raise SpaceNotFoundError()
        if int(getattr(space, "tenant_id", 0) or 0) != int(self.space.login_user.tenant_id):
            raise SpaceTenantMismatchError()
        return space

    async def _require_scenario_enabled(self) -> None:
        """Answer 18040 when the scenario is off — never 18106, never a silent pass.

        Only the *scenario* gate is checked here. A missing or unusable route is
        deliberately left to the approval gate, which records it as a
        ``route_missing`` exception an administrator can see (AC-31): telling the
        applicant "you may not upload" for a configuration problem would be a lie.
        """
        tenant_id = int(self.space.login_user.tenant_id)
        scenario = await self._scenario().get_scenario_by_code(tenant_id, SCENARIO_CODE)
        if scenario is None or not scenario.enabled:
            raise SpacePermissionDeniedError()

    async def _precheck_quota(self, space, total_bytes: int) -> None:
        check = self._quota_check or _precheck_upload_quota
        await check(space=space, user=self.space.login_user, total_bytes=int(total_bytes))

    async def _build_payload(self, row: KnowledgeUploadApproval) -> dict:
        space = await self._load_space(int(row.space_id))
        parent_name = ""
        if row.parent_id is not None:
            folder = await self.space._get_folder_for_action(int(row.space_id), int(row.parent_id))
            parent_name = getattr(folder, "file_name", "") or ""
        files = [
            {
                # `index` is what the preview route addresses; without it the
                # approver can see a name but cannot open the file.
                "index": item.get("index"),
                "name": item.get("name"),
                "size": item.get("size"),
                "relative_path": item.get("relative_path"),
            }
            for item in (row.file_manifest or [])[:PAYLOAD_FILE_LIMIT]
        ]
        return {
            # ``tenant_id`` is read back by the terminal callbacks (reject /
            # withdraw / cancel), which only receive the payload.
            "tenant_id": int(row.tenant_id),
            "request_id": int(row.id),
            "space_id": int(row.space_id),
            "space_name": getattr(space, "name", "") or str(row.space_id),
            "parent_id": int(row.parent_id) if row.parent_id is not None else None,
            "parent_name": parent_name,
            "file_count": int(row.file_count),
            "total_bytes": int(row.total_bytes),
            "files": files,
            # Routed by the admin's "space type" branch. The platform dropdown
            # speaks public/department; ``spacKind`` is mapped here so the branch
            # an administrator configured actually fires.
            "space_type": await self._space_type(int(row.space_id)),
        }

    async def _space_type(self, space_id: int) -> str:
        lookup = self._department_space_lookup or _load_department_space
        return "department" if await lookup(space_id) is not None else "public"

    async def _discard(self, row: KnowledgeUploadApproval) -> None:
        """Submit failed before an instance existed: no request, no bytes."""
        async with self._session() as session:
            moved = await self._repository.acas_status(
                session,
                tenant_id=int(row.tenant_id),
                request_id=int(row.id),
                expect=UploadApprovalStatus.DRAFT,
                to=UploadApprovalStatus.DISCARDED,
            )
            await session.commit()
        if not moved:
            return
        try:
            await self._staging_service().delete_batch(
                tenant_id=int(row.tenant_id), request_id=int(row.id), manifest=row.file_manifest or []
            )
        except Exception:
            logger.exception("upload approval: could not release staging for discarded batch %s", row.id)

    def _describe(self, row: KnowledgeUploadApproval) -> dict:
        manifest = row.file_manifest or []
        return {
            "request_id": int(row.id),
            "status": row.status,
            "instance_id": int(row.instance_id) if row.instance_id is not None else None,
            "file_count": int(row.file_count),
            "total_bytes": int(row.total_bytes),
            "missing_items": [
                int(item["index"]) for item in manifest if item.get("state") != UploadApprovalItemState.STAGED
            ],
        }

    def _scenario(self):
        if self._scenario_repository is None:
            from bisheng.approval.domain.repositories.approval_scenario_repository import (
                ApprovalScenarioRepository,
            )

            self._scenario_repository = ApprovalScenarioRepository()
        return self._scenario_repository

    def _staging_service(self):
        if self._staging is None:
            from bisheng.knowledge.application import upload_approval_staging

            self._staging = upload_approval_staging
        return self._staging

    def _session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from bisheng.core.database import get_async_db_session

        return get_async_db_session()

    def _build_gate(self) -> ApprovalGate:
        from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
        from bisheng.approval.domain.services.knowledge_space_upload_scenario_handler import (
            KnowledgeSpaceUploadScenarioHandler,
        )

        registry = ApprovalRegistry.with_default_presets()
        registry.register_handler(SCENARIO_CODE, KnowledgeSpaceUploadScenarioHandler())
        return ApprovalGate(registry=registry)


# ── module-level collaborators (patched in tests) ────────────────────────────


async def _load_space_row(space_id: int):
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    return await KnowledgeDao.aquery_by_id(int(space_id))


async def _load_department_space(space_id: int):
    from bisheng.knowledge.domain.models.department_knowledge_space import DepartmentKnowledgeSpaceDao

    return await DepartmentKnowledgeSpaceDao.aget_by_space_id(int(space_id))


async def _precheck_upload_quota(*, space, user, total_bytes: int) -> None:
    """Reject an impossible batch before any byte is staged.

    Advisory only: the authoritative per-file check still runs during
    registration, because both quotas can move between submit and execution.
    """
    from bisheng.common.errcode.knowledge_space import SpaceFileSizeLimitError
    from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao
    from bisheng.role.domain.services.quota_service import QuotaService

    role_limit = await QuotaService.get_knowledge_space_upload_limit_bytes(user)
    if role_limit is not None:
        used = int(await SpaceFileDao.get_user_total_file_size(user.user_id))
        if used + total_bytes > role_limit:
            raise SpaceFileSizeLimitError()

    tenant_id = int(getattr(space, "tenant_id", user.tenant_id))
    remaining = await QuotaService.get_tenant_storage_remaining_bytes(tenant_id)
    if remaining is not None and total_bytes > remaining:
        used = await QuotaService.get_tenant_storage_used_bytes(tenant_id)
        blocker = (
            tenant_id,
            "tenant_limit",
            round((used + total_bytes) / (1024**3), 2),
            round((used + remaining) / (1024**3), 2),
            "",
        )
        raise QuotaService._make_storage_quota_error(blocker, "storage_gb")


async def _send_approver_notification(
    *,
    instance_id: int,
    task_ids: list[int],
    applicant_user_id: int,
    business_name: str,
) -> None:
    """Tell the first node's approvers they have something to do.

    The approval gate creates the tasks but sends no station message (every
    scenario sends its own); without this an approver has a to-do nobody told
    them about. ``approval_task_pending`` is the existing notification for
    exactly this event, so the inbox and the approval centre agree.
    """
    from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
    from bisheng.approval.domain.services.approval_notification_service import ApprovalNotificationService

    for task_id in task_ids:
        task = await ApprovalInstanceRepository.get_task(int(task_id))
        if task is None:
            continue
        await ApprovalNotificationService.notify_user(
            sender=int(applicant_user_id),
            receiver_user_id=int(task.approver_user_id),
            action_code="approval_task_pending",
            business_name=business_name,
            instance_id=int(instance_id),
            scenario_code=SCENARIO_CODE,
            task_id=int(task.id),
        )
