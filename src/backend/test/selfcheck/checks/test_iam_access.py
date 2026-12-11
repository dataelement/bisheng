"""F001: IAM-022 (a resource grant takes effect) and IAM-023 (knowledge space join approval).

Both act on a knowledge space owned by the administrator who started the run. The tests pin
that the grant is revoked and the space deleted, and that the join request is withdrawn,
never approved (AC-30).
"""

from types import SimpleNamespace

import pytest

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.selfcheck.domain.checks.iam import access as ac

BOT_ID = 42
ADMIN = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1)
SPACE_ID = 900
GROUP_ID = 77


class Ctx:
    def __init__(self, bot=True):
        self.run_id, self.run_no = 7, "20261210000000ab01"
        self.prefix = f"selfcheck_{self.run_no}"
        self.bot = SimpleNamespace(user_id=BOT_ID, user_name="selfcheck_bot", tenant_id=1) if bot else None
        self.cleanups: list[tuple[str, str, object]] = []

    def register_cleanup(self, kind, ref, fn):
        self.cleanups.append((kind, ref, fn))

    async def cleanup(self):
        return [await fn() for _, _, fn in reversed(self.cleanups)]


def status(outcome):
    return "pass" if outcome is None else outcome.status


class Denied(BaseErrorCode):
    Code = 19000
    Msg = "no permission"


class Spaces:
    def __init__(self, monkeypatch):
        self.created, self.deleted = [], []

        async def run_admin(ctx):
            return ADMIN

        async def create(admin, name, auth_type):
            self.created.append((admin.user_id, name, auth_type))
            return SPACE_ID

        async def delete(admin, space_id):
            self.deleted.append(space_id)

        monkeypatch.setattr(ac, "run_admin", run_admin)
        monkeypatch.setattr(ac, "_create_space", create)
        monkeypatch.setattr(ac, "_delete_space", delete)


# ---- IAM-022 -----------------------------------------------------------------


class Api:
    """In-memory resource permission api: grants on one space, effective for the bot via the group."""

    def __init__(self, models=None, effective=True):
        self.models = (
            models
            if models is not None
            else [
                {"key": "owner", "level": 4, "active": True, "visibility_only": False},
                {"key": "editor", "level": 2, "active": True, "visibility_only": False},
                {"key": "viewer", "level": 1, "active": True, "visibility_only": False},
            ]
        )
        self.effective = effective
        self.granted: dict[str, str] = {}  # assignee_id -> model key
        self.requests = []

    async def get_context(self, *, resource_type, resource_id, actor):
        return {"resource_version": 3, "catalog_release_id": 5}

    async def get_grantable_models(self, *, resource_type, resource_id, actor):
        return self.models

    async def mutate_grants(self, *, resource_type, resource_id, actor, request):
        assert (resource_type, resource_id, actor) == ("knowledge_space", str(SPACE_ID), "actor:1")
        self.requests.append(request)
        for change in request.changes:
            if change.op == "ADD":
                assert (change.subject.type, change.subject.id) == ("user_group", str(GROUP_ID))
                self.granted["5001"] = change.model_key
            else:
                assert change.assignee_id == "5001" and change.expected_assignee_version == 1
                self.granted.pop("5001")
        return {
            "resource_version": 4,
            "items": [
                {"assignee_id": a, "assignee_version": 1, "subject": {"type": "user_group", "id": str(GROUP_ID)}}
                for a in self.granted
            ],
        }

    async def get_my_permissions(self, *, resource_type, resource_id, actor):
        assert actor == f"actor:{BOT_ID}"
        if not (self.granted and self.effective):
            raise Denied()
        return {"actions": ["view_space"]}


@pytest.fixture
def grant_world(monkeypatch):
    spaces = Spaces(monkeypatch)
    api = Api()

    async def resource_api():
        return api

    async def actor(user):
        return f"actor:{user.user_id}"

    async def group_id(ctx):
        return GROUP_ID

    monkeypatch.setattr(ac, "_resource_api", resource_api)
    monkeypatch.setattr(ac, "_actor", actor)
    monkeypatch.setattr(ac, "_run_group_id", group_id)
    monkeypatch.setattr(ac, "GRANT_WAIT", 0)
    return SimpleNamespace(spaces=spaces, api=api)


async def test_iam022_grants_the_lowest_model_to_the_group_then_revokes(grant_world):
    ctx = Ctx()
    assert status(await ac.resource_grant_takes_effect(ctx)) == "pass"
    created = grant_world.spaces.created[0]
    assert created[0] == ADMIN.user_id and created[1].startswith(ctx.prefix) and created[2] == "private"
    add, remove = grant_world.api.requests
    assert add.changes[0].model_key == "viewer"
    assert (add.expected_resource_version, add.expected_catalog_release_id) == (3, 5)
    assert remove.expected_resource_version == 4 and not grant_world.api.granted
    await ctx.cleanup()
    assert grant_world.spaces.deleted == [SPACE_ID]


async def test_iam022_fails_when_the_grant_does_not_reach_the_member(grant_world):
    grant_world.api.effective = False
    ctx = Ctx()
    outcome = await ac.resource_grant_takes_effect(ctx)
    assert outcome.status == "fail" and outcome.failed_step == "验证生效"
    # Cleanup revokes the grant that is still there, then deletes the space.
    await ctx.cleanup()
    assert not grant_world.api.granted and grant_world.spaces.deleted == [SPACE_ID]


async def test_iam022_fails_without_the_group_or_a_grantable_model(grant_world, monkeypatch):
    async def no_group(ctx):
        return None

    grant_world.api.models = [{"key": "owner", "level": 4, "active": True, "visibility_only": False}]
    outcome = await ac.resource_grant_takes_effect(Ctx())
    assert outcome.status == "fail" and outcome.failed_step == "读取可授权限"
    monkeypatch.setattr(ac, "_run_group_id", no_group)
    outcome = await ac.resource_grant_takes_effect(Ctx())
    assert outcome.status == "fail" and "能新建用户组并添加成员" in outcome.reason


async def test_iam022_fails_plainly_without_the_bot(grant_world):
    outcome = await ac.resource_grant_takes_effect(Ctx(bot=False))
    assert outcome.status == "fail" and "selfcheck_bot" in outcome.reason
    assert not grant_world.spaces.created


# ---- IAM-023 -----------------------------------------------------------------


class Approval:
    def __init__(self, monkeypatch, subscribe_status="pending", visible=True, instance=True):
        self.withdrawn, self.approved = [], []
        self.instance = (
            SimpleNamespace(id=31, status="pending", tenant_id=1, scenario_code=ac.JOIN_SCENARIO) if instance else None
        )
        task = SimpleNamespace(id=310, instance_id=31, tenant_id=1, approver_user_id=ADMIN.user_id, status="pending")

        async def subscribe(bot, space_id):
            assert (bot.user_id, space_id) == (BOT_ID, SPACE_ID)
            return {"status": subscribe_status, "space_id": space_id}

        async def join_instance(bot, space_id):
            return self.instance

        async def get_instance(instance_id):
            return self.instance

        async def list_tasks(instance_id):
            return [task]

        async def todo(tenant_id, approver_user_id):
            return [task] if visible and approver_user_id == ADMIN.user_id else []

        async def withdraw(*, instance_id, operator_user_id, operator_user_name=None):
            assert operator_user_id == BOT_ID
            self.withdrawn.append(instance_id)
            self.instance.status = "withdrawn"

        async def decide(*args, **kwargs):
            self.approved.append(args)

        monkeypatch.setattr(ac, "_subscribe", subscribe)
        monkeypatch.setattr(ac, "_join_instance", join_instance)
        monkeypatch.setattr(ac.ApprovalInstanceRepository, "get_instance", get_instance)
        monkeypatch.setattr(ac.ApprovalInstanceRepository, "list_tasks", list_tasks)
        monkeypatch.setattr(ac.ApprovalQueryRepository, "list_tasks_by_approver", todo)
        monkeypatch.setattr(ac.ApprovalCenterService, "withdraw_instance", withdraw)
        monkeypatch.setattr(ac.ApprovalCenterService, "decide_task", decide, raising=False)


async def test_iam023_reaches_the_owner_todo_then_withdraws(monkeypatch):
    spaces = Spaces(monkeypatch)
    approval = Approval(monkeypatch)
    ctx = Ctx()
    outcome = await ac.space_join_approval(ctx)
    assert outcome.status == "pass" and "撤回" in outcome.reason
    assert spaces.created[0][0] == ADMIN.user_id and spaces.created[0][2] == "approval"
    assert approval.withdrawn == [31] and not approval.approved
    await ctx.cleanup()
    assert approval.withdrawn == [31] and spaces.deleted == [SPACE_ID]


async def test_iam023_fails_when_the_owner_cannot_see_the_task(monkeypatch):
    Spaces(monkeypatch)
    approval = Approval(monkeypatch, visible=False)
    ctx = Ctx()
    outcome = await ac.space_join_approval(ctx)
    assert outcome.status == "fail" and outcome.failed_step == "审批人待办"
    await ctx.cleanup()
    assert approval.withdrawn == [31] and not approval.approved


async def test_iam023_fails_when_no_pending_request_is_created(monkeypatch):
    spaces = Spaces(monkeypatch)
    Approval(monkeypatch, instance=False)
    ctx = Ctx()
    outcome = await ac.space_join_approval(ctx)
    assert outcome.status == "fail" and outcome.failed_step == "提交申请"
    await ctx.cleanup()
    assert spaces.deleted == [SPACE_ID]


async def test_iam023_direct_pass_branch_is_reported(monkeypatch):
    Spaces(monkeypatch)
    approval = Approval(monkeypatch, subscribe_status="subscribed", instance=False)
    outcome = await ac.space_join_approval(Ctx())
    assert outcome.status == "pass" and "直接通过" in outcome.reason
    assert not approval.withdrawn


# ---- sweeper -------------------------------------------------------------------


async def test_space_sweeper_deletes_stale_spaces_of_any_owner(monkeypatch):
    """Run 5 on 119: the bot is disabled at run start, so the KB sweeper skips its leftovers."""
    deleted = []
    rows = [
        SimpleNamespace(id=1, name="selfcheck_20261201000000ab01_grant_space", user_id=ADMIN.user_id),
        SimpleNamespace(id=2, name="selfcheck_20261201000000ab01_ui_space", user_id=BOT_ID),
        SimpleNamespace(id=3, name="selfcheck_20261210000000ab01_join_space", user_id=ADMIN.user_id),  # running run
    ]

    async def sweep_admin():
        return ADMIN

    async def spaces_named(prefix):
        return rows

    async def running():
        return {"selfcheck_20261210000000ab01"}

    async def delete(admin, space_id):
        deleted.append(space_id)

    monkeypatch.setattr(ac, "sweep_admin", sweep_admin)
    monkeypatch.setattr(ac.IamRepository, "spaces_named", spaces_named)
    monkeypatch.setattr(ac, "running_prefixes", running)
    monkeypatch.setattr(ac, "_delete_space", delete)
    assert await ac._sweep_spaces() == []
    assert deleted == [1, 2]


async def test_space_sweeper_goes_on_after_a_failed_space(monkeypatch):
    deleted = []
    rows = [
        SimpleNamespace(id=1, name="selfcheck_20261201000000ab01_grant_space", user_id=ADMIN.user_id),
        SimpleNamespace(id=2, name="selfcheck_20261201000000ab01_join_space", user_id=ADMIN.user_id),
    ]

    async def sweep_admin():
        return ADMIN

    async def spaces_named(prefix):
        return rows

    async def running():
        return set()

    async def delete(admin, space_id):
        if space_id == 1:
            raise RuntimeError("boom")
        deleted.append(space_id)

    monkeypatch.setattr(ac, "sweep_admin", sweep_admin)
    monkeypatch.setattr(ac.IamRepository, "spaces_named", spaces_named)
    monkeypatch.setattr(ac, "running_prefixes", running)
    monkeypatch.setattr(ac, "_delete_space", delete)
    retained = await ac._sweep_spaces()
    assert deleted == [2]
    assert [r["ref"] for r in retained] == ["selfcheck_20261201000000ab01_grant_space"]
