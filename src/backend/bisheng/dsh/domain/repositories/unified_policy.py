"""Transactional visibility and credit policy storage within the current tenant."""

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from bisheng.common.errcode.dsh import DshInvalidRequestError, DshOperationConflictError
from bisheng.core.context.tenant import bypass_tenant_filter, strict_tenant_filter
from bisheng.database.models.group import Group
from bisheng.database.models.tenant import UserTenant
from bisheng.database.models.user_group import UserGroup
from bisheng.dsh.domain.models.unified_policy import (
    CreditRule,
    ModelVisibility,
    PersonalLedgerState,
    UnifiedPolicyAudit,
)
from bisheng.dsh.domain.repositories.admin_operation import require_tenant
from bisheng.dsh.domain.repositories.subject_policy import DshSubjectPolicyRepository
from bisheng.dsh.domain.schemas.model_policy import DshModelPolicyState, DshPolicySnapshot
from bisheng.dsh.domain.schemas.unified_policy import (
    CreditRuleValue,
    ModelVisibilityInput,
    PolicySubject,
    credits_from_tokens,
    effective_token_limit,
)


class UnifiedPolicyRepository:
    def __init__(self, session: Session):
        self.session = session
        self.memberships = DshSubjectPolicyRepository(session)

    def _validate_subject(self, subject: PolicySubject):
        if subject.kind == "DEPARTMENT":
            self.memberships._validate_subject(subject.kind, subject.id)
            return
        if subject.kind == "GROUP":
            with strict_tenant_filter():
                group = self.session.exec(select(Group.id).where(Group.id == subject.id)).first()
            if group is None:
                raise DshInvalidRequestError()
            return
        with strict_tenant_filter():
            member = self.session.exec(
                select(UserTenant).where(
                    UserTenant.user_id == subject.id, UserTenant.is_active == 1, UserTenant.status == "active"
                )
            ).first()
        if member is None:
            raise DshInvalidRequestError()

    def _group_ids(self, user_id: int) -> set[int]:
        """Groups the user is an ordinary member of; group admins are not members (F030)."""
        with strict_tenant_filter():
            rows = self.session.exec(
                select(UserGroup.group_id)
                .join(Group, Group.id == UserGroup.group_id)
                .where(UserGroup.user_id == user_id, UserGroup.is_group_admin == 0)
            ).all()
        return set(rows)

    @staticmethod
    def visibility_payload(row: ModelVisibility | None, *, default_everyone: bool = False) -> dict:
        return {
            "version": row.version if row else 0,
            "everyone": row.everyone if row else default_everyone,
            # F030: legacy ROLE grants are void; dropping them here keeps strict parsing working.
            "subjects": [item for item in row.subjects if item.get("kind") != "ROLE"] if row else [],
        }

    @staticmethod
    def rule_payload(row: CreditRule) -> dict:
        return {
            "subject_type": row.subject_type,
            "subject_id": row.subject_id,
            "version": row.version,
            "enabled": row.enabled,
            "monthly_credits": credits_from_tokens(row.monthly_token_limit),
        }

    def visibility(self, model_id: int, *, default_everyone: bool = False) -> dict:
        """``default_everyone`` describes a model without a stored row.

        Platform catalog callers use True in both deployment modes; accounting
        callers retain their explicit policy-row contract.
        """
        require_tenant()
        with strict_tenant_filter():
            row = self.session.exec(select(ModelVisibility).where(ModelVisibility.model_id == model_id)).one_or_none()
        payload = self.visibility_payload(row, default_everyone=default_everyone)
        from bisheng.user.domain.models.user import User

        user_ids = [item["id"] for item in payload["subjects"] if item["kind"] == "USER"]
        labels = []
        for offset in range(0, len(user_ids), 500):
            with strict_tenant_filter():
                users = self.session.exec(select(User).where(User.user_id.in_(user_ids[offset : offset + 500]))).all()
            labels.extend({"value": user.user_id, "label": user.user_name} for user in users)
        return {**payload, "users": labels}

    def rules(self) -> list[dict]:
        require_tenant()
        with strict_tenant_filter():
            rows = self.session.exec(
                select(CreditRule)
                .where(CreditRule.subject_type != "ROLE")
                .order_by(CreditRule.subject_type, CreditRule.subject_id)
            ).all()
        inventory = self.subject_options()
        names = {(item["kind"], item["id"]): item["name"] for item in inventory}
        from bisheng.user.domain.models.user import User

        user_ids = [row.subject_id for row in rows if row.subject_type == "USER"]
        for offset in range(0, len(user_ids), 500):
            with strict_tenant_filter():
                users = self.session.exec(select(User).where(User.user_id.in_(user_ids[offset : offset + 500]))).all()
            names.update({("USER", user.user_id): user.user_name for user in users})
        return [{**self.rule_payload(row), "name": names.get((row.subject_type, row.subject_id))} for row in rows]

    def subject_options(self) -> list[dict]:
        departments = self.memberships._ordered_department_tree(self.memberships._departments())
        with strict_tenant_filter():
            groups = self.session.exec(select(Group).order_by(Group.id)).all()
        return [
            {"kind": "DEPARTMENT", "id": row.id, "name": row.name, "depth": depth} for row, depth in departments
        ] + [{"kind": "GROUP", "id": row.id, "name": row.group_name, "depth": 0} for row in groups]

    def _audit(self, actor: int, resource: str, before: dict | None, after: dict):
        self.session.add(
            UnifiedPolicyAudit(
                tenant_id=require_tenant(),
                actor_user_id=actor,
                resource=resource,
                before_values=before,
                after_values=after,
            )
        )
        try:
            self.session.flush()
        except IntegrityError as error:
            raise DshOperationConflictError() from error

    def initialize_model_visibility(self, model_id: int, actor: int) -> dict:
        """Give a newly created dialogue model its tenant-wide initial grant."""
        self.memberships._lock_tenant()
        existing = self.visibility(model_id)
        if existing["version"]:
            return existing
        return self.save_visibility(model_id, actor, ModelVisibilityInput(version=0, everyone=True))

    def save_visibility(self, model_id: int, actor: int, value: ModelVisibilityInput) -> dict:
        tenant = require_tenant()
        # Serialize create and update, including the initially absent policy.
        self.memberships._lock_tenant()
        for subject in value.subjects:
            self._validate_subject(subject)
        with strict_tenant_filter():
            row = self.session.exec(
                select(ModelVisibility).where(ModelVisibility.model_id == model_id).with_for_update()
            ).one_or_none()
        before = self.visibility_payload(row)
        if value.version != before["version"]:
            raise DshOperationConflictError()
        if row is None:
            row = ModelVisibility(tenant_id=tenant, model_id=model_id, updated_by=actor)
        row.everyone = value.everyone
        row.subjects = [item.model_dump() for item in sorted(value.subjects, key=lambda item: (item.kind, item.id))]
        row.version = value.version + 1
        row.updated_by = actor
        self.session.add(row)
        after = self.visibility_payload(row)
        self._audit(actor, f"model:{model_id}", before, after)
        return after

    def save_rule(self, subject: PolicySubject, actor: int, value: CreditRuleValue) -> dict:
        tenant = require_tenant()
        self.memberships._lock_tenant()
        with strict_tenant_filter():
            row = self.session.exec(
                select(CreditRule)
                .where(CreditRule.subject_type == subject.kind, CreditRule.subject_id == subject.id)
                .with_for_update()
            ).one_or_none()
        # Disabling an existing allowance must work even after its subject is gone (AC-29).
        if row is None or value.enabled:
            self._validate_subject(subject)
        if value.version != (row.version if row else 0):
            raise DshOperationConflictError()
        before = self.rule_payload(row) if row else None
        if row is None:
            row = CreditRule(
                tenant_id=tenant,
                subject_type=subject.kind,
                subject_id=subject.id,
                monthly_token_limit=value.monthly_token_limit,
                updated_by=actor,
            )
        row.monthly_token_limit = value.monthly_token_limit
        row.enabled = value.enabled
        row.version = value.version + 1
        row.updated_by = actor
        self.session.add(row)
        after = self.rule_payload(row)
        self._audit(actor, f"credits:{subject.kind}:{subject.id}", before, after)
        return after

    def preview_user_limit(self, user_id: int, value: CreditRuleValue) -> int:
        """The effective limit if this user's own rule were saved as ``value``; writes nothing (F016)."""
        require_tenant()
        departments = self.memberships._department_ancestor_ids(user_id, [])
        groups = self._group_ids(user_id)
        with strict_tenant_filter():
            rules = [
                row.model_dump()
                for row in self.session.exec(select(CreditRule)).all()
                if (row.subject_type, row.subject_id) != ("USER", user_id)
            ]
        rules.append(
            {
                "subject_type": "USER",
                "subject_id": user_id,
                "enabled": value.enabled,
                "monthly_token_limit": value.monthly_token_limit,
            }
        )
        return effective_token_limit(user_id=user_id, departments=departments, groups=groups, rules=rules)

    def visible_model_ids(self, user_id: int, model_ids: list[int]) -> set[int]:
        """Models of ``model_ids`` this user may pick in either deployment mode.

        A model without a stored visibility row is visible to everyone; a stored
        row applies exactly as under DSH. Credits are not involved.
        """
        require_tenant()
        if not model_ids:
            return set()
        with strict_tenant_filter():
            rows = {
                row.model_id: row
                for row in self.session.exec(
                    select(ModelVisibility).where(ModelVisibility.model_id.in_(model_ids))
                ).all()
            }
        restricted = [row for row in rows.values() if not row.everyone]
        departments: set[int] = set()
        groups: set[int] = set()
        if restricted:
            departments = set(self.memberships._department_ancestor_ids(user_id, self.memberships._departments()))
            groups = self._group_ids(user_id)
        visible = set()
        for model_id in model_ids:
            row = rows.get(model_id)
            if row is None or ModelVisibilityInput(**self.visibility_payload(row)).permits(
                user_id=user_id, departments=departments, groups=groups
            ):
                visible.add(model_id)
        return visible

    def effective(self, user_id: int, *, lock: bool = False, model_ids: list[int] | None = None) -> DshPolicySnapshot:
        tenant = require_tenant()
        if lock:
            self.memberships._lock_tenant()
        departments = self.memberships._department_ancestor_ids(user_id, [])
        groups = self._group_ids(user_id)
        with strict_tenant_filter():
            models = self.session.exec(select(ModelVisibility)).all()
            rules = self.session.exec(select(CreditRule)).all()
            ledger = self.session.exec(
                select(PersonalLedgerState).where(PersonalLedgerState.user_id == user_id)
            ).one_or_none()
        epoch = ledger.quota_epoch if ledger else 1
        limit = effective_token_limit(
            user_id=user_id, departments=departments, groups=groups, rules=[row.model_dump() for row in rules]
        )
        rows = [
            DshModelPolicyState(
                model_id=row.model_id,
                credit_rate=row.credit_rate,
                monthly_token_limit=limit,
                enabled=1,
                version=row.version,
                quota_epoch=epoch,
                quota_sync_state="READY",
                pending_operation_id=None,
            )
            for row in models
            if ModelVisibilityInput(**self.visibility_payload(row)).permits(
                user_id=user_id, departments=departments, groups=groups
            )
        ]
        if model_ids:
            # 未在 dsh_model_visibility 建行的在线模型，与 visible_model_ids 保持一致按全员可见补齐
            configured = {row.model_id for row in models}
            for model_id in dict.fromkeys(model_ids):
                if model_id not in configured:
                    rows.append(
                        DshModelPolicyState(
                            model_id=model_id,
                            credit_rate=100,
                            monthly_token_limit=limit,
                            enabled=1,
                            version=1,
                            quota_epoch=epoch,
                            quota_sync_state="READY",
                            pending_operation_id=None,
                        )
                    )
        return DshPolicySnapshot(
            tenant_id=tenant,
            user_id=user_id,
            rows=rows,
            shared_token_limit=limit,
            ledger_epoch=epoch,
            quota_receipt_head=ledger.quota_receipt_head if ledger else 0,
        )

    def ledger_policy(self, user_id: int, *, lock: bool = False) -> DshPolicySnapshot:
        """Ledger metadata without personal grants; grants no model or allowance."""
        tenant = require_tenant()
        if lock:
            self.memberships._lock_tenant()
        with strict_tenant_filter():
            ledger = self.session.exec(
                select(PersonalLedgerState).where(PersonalLedgerState.user_id == user_id)
            ).one_or_none()
        return DshPolicySnapshot(
            tenant_id=tenant,
            user_id=user_id,
            rows=[],
            shared_token_limit=0,
            ledger_epoch=ledger.quota_epoch if ledger else 1,
            quota_receipt_head=ledger.quota_receipt_head if ledger else 0,
        )

    def accounting_policy(self, user_id: int, *, lock: bool = False) -> DshPolicySnapshot:
        """Recover historical/operator usage even if the person belongs elsewhere.

        Admission still verifies current identity and model access. A foreign
        person's accounting partition must never acquire personal grants.
        """
        tenant = require_tenant()
        with bypass_tenant_filter():
            member_here = (
                self.session.exec(
                    select(UserTenant.id)
                    .where(
                        UserTenant.user_id == user_id,
                        UserTenant.tenant_id == tenant,
                        UserTenant.status == "active",
                    )
                    .limit(1)
                ).first()
                is not None
            )
        return self.effective(user_id, lock=lock) if member_here else self.ledger_policy(user_id, lock=lock)
