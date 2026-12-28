"""Actual processing commands; existing four-kind kernels retain their algorithms."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid5

from bisheng.common.errcode.knowledge import KnowledgeOperationPlanChangedError
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.knowledge.application.model_availability import probe_embedding
from bisheng.knowledge.application.model_reference import KnowledgeModelReferenceApplication
from bisheng.knowledge.application.processing_identity import capture_processing_actor
from bisheng.knowledge.application.processing_owner import KnowledgeProcessingOwner
from bisheng.knowledge.domain.repositories.source_move_input_repository import SourceMoveInputRepository
from bisheng.knowledge.domain.schemas.processing_job import (
    OperationItem,
    ProcessingCreateRequest,
    ProcessingPrecheckRequest,
)
from bisheng.knowledge.domain.services.processing_job_service import ProcessingJobService
from bisheng.permission.application.business_authorization import require_business_action
from bisheng.resource_reference.application.source_sync import notify_reference_sync


class KnowledgeProcessingCommands:
    def __init__(self, *, session_factory=get_async_db_session, service=None):
        self.sessions = session_factory
        self.service = (
            service
            if service is not None
            else ProcessingJobService(
                owner=KnowledgeProcessingOwner(),
                available_kinds={"embedding_rebuild", "file_reprocess", "file_resplit", "metadata_schema_change"},
            )
        )

    @staticmethod
    def _clean(session):
        if session.new or session.dirty or session.deleted:
            raise KnowledgeOperationPlanChangedError()

    async def aread_metadata_schema(self, space_id, *, identity):
        from copy import deepcopy

        await self.service._authorize(identity, space_id)
        async with self.sessions() as session:
            root = await KnowledgeModelReferenceApplication.repository.aget(session, space_id)
            if (
                root is None
                or root.type != 3
                or type(root.metadata_schema_revision) is not int
                or root.metadata_schema_revision < 0
            ):
                raise KnowledgeOperationPlanChangedError()
            return {"revision": root.metadata_schema_revision, "fields": deepcopy(root.metadata_fields or [])}

    async def afile_preview_rule(self, space_id, file_id, reference, *, identity):
        from bisheng.knowledge.application.file_processing_adapter import legacy_rule_from_snapshot

        await self.service._authorize(identity, space_id)
        actor = await capture_processing_actor(identity, space_id=space_id, required_action="edit", entry_kind="web")
        async with self.sessions() as session:
            plan = await self.service.plans.aget_for_execution(
                session,
                reference.confirmation_id,
                space_id=space_id,
                operation="file_reprocess",
                actor_reference=actor.reference,
                plan_digest=reference.plan_digest,
            )
            if plan.operation_id or len(plan.target_manifest) != 1 or plan.target_manifest[0]["file_id"] != file_id:
                raise KnowledgeOperationPlanChangedError()
            preview = await self.service.owner.apreview_file_processing(
                session,
                space_id,
                identity=identity,
                kind=plan.operation,
                targets=plan.target_manifest,
                overrides=plan.parameters["overrides"],
            )
            if not preview.executable or preview.source_revisions != plan.source_revisions:
                raise KnowledgeOperationPlanChangedError()
            return legacy_rule_from_snapshot(
                preview.items[0].processing_snapshot["effective_processing"], space_id=space_id
            )

    async def aread_target(self, space_id, file_id, *, identity):
        from bisheng.core.context.tenant import get_current_tenant_id
        from bisheng.knowledge.domain.repositories.knowledge_version_read_repository import (
            KnowledgeVersionReadRepository,
        )
        from bisheng.knowledge.domain.schemas.processing_job import ResourceVersionTarget

        await self.service._authorize(identity, space_id)
        anchor = await KnowledgeVersionReadRepository(self.sessions).aget_anchor(
            tenant_id=get_current_tenant_id(), file_id=file_id
        )
        if anchor is None or anchor.space.id != space_id:
            raise KnowledgeOperationPlanChangedError()
        await require_business_action(identity, resource_type="knowledge_file", resource_id=file_id, action="visible")
        return ResourceVersionTarget(file_id=file_id, document_id=anchor.document.id, version_id=anchor.version.id)

    async def _verify_rebuild_model(self, space_id, parameters, identity):
        # Full target/tenant/action admission uses a short, rolled-back plan.
        # The endpoint probe runs after its SQL locks have been released.
        async with self.sessions() as session:
            prepared = await self.service.owner.apreview(session, space_id, identity=identity, parameters=parameters)
            selected = int(prepared.transition["pending_model_id"])
            knowledge = SimpleNamespace(name=prepared.row.name)
            operator = await self.service.owner._operator(identity)
            user_id = operator.user_id
            self._clean(session)
        await asyncio.to_thread(probe_embedding, knowledge, selected, user_id)

    @staticmethod
    async def _require_source_inputs(session, space_id, operation, targets):
        file_id = None
        if operation in {"file_reprocess", "file_resplit"} and isinstance(targets, list) and len(targets) == 1:
            candidate = targets[0].get("file_id") if isinstance(targets[0], dict) else None
            if type(candidate) is int and candidate > 0:
                file_id = candidate
        await SourceMoveInputRepository().arequire_released(
            session, space_id=space_id, include_copy=False, file_id=file_id
        )

    async def aprecheck(self, space_id, request, *, identity, entry_kind="web"):
        await self.service._authorize(identity, space_id)
        request = ProcessingPrecheckRequest.model_validate(request.model_dump(mode="json"))
        async with self.sessions() as session:
            await session.connection()
            await self._require_source_inputs(session, space_id, request.kind, request.model_dump()["targets"])
        if request.kind == "embedding_rebuild":
            await self._verify_rebuild_model(space_id, request.parameters.model_dump(mode="json"), identity)
        selected = request.parameters.embedding_model_id if request.kind == "embedding_rebuild" else None
        if selected is not None:
            async with self.sessions() as session:
                await self.service._authorize(identity, space_id)
                scope = await self.service.scope.aload_scope(session, space_id)
                row = await KnowledgeModelReferenceApplication.repository.aget(session, space_id)
                if not any(item.status == 2 for item in scope) and row is not None and str(row.model) != str(selected):
                    self.service.require_rebuild_scope_ready(scope)
                    await self.service.scope.aassert_empty_model_change(session, space_id)
                    preview = await self.service.owner.apreview(
                        session, space_id, identity=identity, parameters=request.parameters.model_dump(mode="json")
                    )
                    target_revisions, source_revisions = self.service._versions(preview, scope)
                    actor = await capture_processing_actor(
                        identity, space_id=space_id, required_action="edit", entry_kind=entry_kind
                    )
                    result = await self.service.plans.acreate(
                        session,
                        operation=request.kind,
                        space_id=space_id,
                        actor_reference=actor.reference,
                        targets=[item.target for item in scope],
                        target_revisions=target_revisions,
                        source_revisions=source_revisions,
                        parameters=request.parameters.model_dump(mode="json"),
                        impact={
                            "configuration_only": True,
                            "retrieval_paused": False,
                            "preserves_chunks": True,
                            "whole_version_count": len(scope),
                        },
                        expires_at=self.service.plans.clock() + timedelta(minutes=5),
                    )
                    self._clean(session)
                    await session.commit()
                    return result.model_copy(
                        update={"can_execute": True, "valid_items": [OperationItem(id=space_id, type="space")]}
                    )
        async with self.sessions() as session:
            result = await self.service.aprecheck(session, space_id, request, identity=identity, entry_kind=entry_kind)
            self._clean(session)
            await session.commit()
            return result

    async def aconfirm(self, space_id, request, *, identity, entry_kind="web"):
        return await self._confirm(space_id, request, identity, entry_kind)

    async def alegacy_model_confirm(self, space_id, request, *, identity, name=None, description=None):
        return await self._confirm(
            space_id, request, identity, "web", metadata=(name, description), kind="embedding_rebuild"
        )

    async def alegacy_file_confirm(self, space_id, request, *, identity, file_id):
        return await self._confirm(space_id, request, identity, "web", file_id=file_id)

    async def _confirm(self, space_id, request, identity, entry_kind, *, metadata=None, kind=None, file_id=None):
        await self.service._authorize(identity, space_id)
        async with self.sessions() as session:
            actor = await capture_processing_actor(
                identity, space_id=space_id, required_action="edit", entry_kind=entry_kind
            )
            candidate = await self.service.plans._locked(session, request.confirmation_id)
            header = await self.service.plans.aget_for_execution(
                session,
                request.confirmation_id,
                space_id=space_id,
                operation=candidate.operation,
                actor_reference=actor.reference,
                plan_digest=request.plan_digest,
            )
            parameters = (
                dict(header.parameters)
                if header.operation == "embedding_rebuild" and header.operation_id is None
                else None
            )
        if parameters is not None:
            await self._verify_rebuild_model(space_id, parameters, identity)

        request = ProcessingCreateRequest.model_validate(request.model_dump(mode="json"))
        await self.service._authorize(identity, space_id)
        async with self.sessions() as session:
            plan = await self.service.plans._locked(session, request.confirmation_id)
            if kind is not None and plan.operation != kind:
                raise KnowledgeOperationPlanChangedError()
            if file_id is not None and (
                plan.operation not in {"file_reprocess", "file_resplit"}
                or {item["file_id"] for item in plan.target_manifest} != {file_id}
            ):
                raise KnowledgeOperationPlanChangedError()
            await self._require_source_inputs(session, space_id, plan.operation, plan.target_manifest)
            if not plan.impact.get("configuration_only"):
                result = await self.service.acreate(
                    session, space_id, request, identity=identity, entry_kind=entry_kind
                )
            else:
                result = await self._configuration(session, space_id, request, plan, identity, entry_kind)
            if metadata is not None:
                row = await KnowledgeModelReferenceApplication.repository.aget(session, space_id, for_update=True)
                name, description = metadata
                if name is not None:
                    row.name = name
                row.description = description
                await KnowledgeModelReferenceApplication.repository.asave(session, row)
            self._clean(session)
            await session.commit()
            await notify_reference_sync(get_current_tenant_id(), "knowledge", str(space_id))
            return result

    async def _configuration(self, session, space_id, request, plan, identity, entry_kind):
        await self.service._authorize(identity, space_id)
        actor = await capture_processing_actor(
            identity, space_id=space_id, required_action="edit", entry_kind=entry_kind
        )
        plan = await self.service.plans.aget_for_execution(
            session,
            request.confirmation_id,
            space_id=space_id,
            operation="embedding_rebuild",
            actor_reference=actor.reference,
            plan_digest=request.plan_digest,
        )
        operation_id = str(uuid5(UUID(plan.id), request.idempotency_key))
        if plan.operation_id not in (None, operation_id):
            raise KnowledgeOperationPlanChangedError()
        selected = plan.parameters["embedding_model_id"]
        if plan.operation_id is None:
            scope = await self.service.scope.aload_scope(session, space_id)
            self.service.require_rebuild_scope_ready(scope)
            prepared = await KnowledgeModelReferenceApplication.aprepare_empty_model_change(
                session,
                space_id,
                selected,
                login_user=await self.service.owner._operator(identity),
                expected_model_config_revision=plan.source_revisions["model_config_revision"],
                expected_index_generation=plan.source_revisions["index_generation"],
                operation_id=plan.id,
            )
            targets, source = self.service._versions(prepared, scope)
            if targets != plan.target_revisions or source != plan.source_revisions:
                raise KnowledgeOperationPlanChangedError()
            row = await KnowledgeModelReferenceApplication.aapply_model_change(session, prepared)
            await self.service.plans.aconsume(
                session, plan.id, operation_id=operation_id, expected_digest=plan.plan_digest
            )
        else:
            current = await self.service.owner.aread_current(session, space_id, identity=identity)
            row = await KnowledgeModelReferenceApplication.repository.aget(session, space_id)
            if (
                str(current.model_id) != str(selected)
                or row.model_transition is not None
                or row.model_config_revision != plan.source_revisions["model_config_revision"] + 1
            ):
                raise KnowledgeOperationPlanChangedError()
        return {
            "completed": True,
            "operation": "embedding_rebuild",
            "space_id": space_id,
            "model_config_revision": row.model_config_revision,
        }
