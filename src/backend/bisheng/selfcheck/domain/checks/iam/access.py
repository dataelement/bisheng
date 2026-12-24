"""IAM checks on a knowledge space of the run administrator (F001): IAM-022 and IAM-023.

The bot owns every resource the other domains create, and an owner already holds every
permission, so a grant on those resources proves nothing. Both items therefore create a
``ctx.prefix`` knowledge space owned by the super administrator who started the run.

IAM-022 grants the lowest grantable model on a private space to the user group of IAM-019
(the bot is its only member) through the same resource permission api the grants:mutate
endpoint calls, reads the bot's own permissions, then removes the grant. IAM-023 makes the
bot apply to join an approval-required space, checks that the approvers' to-do lists hold
the task, and withdraws the request: nobody approves (AC-30). Cleanup deletes the spaces.
"""

import asyncio
import time

from loguru import logger

from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
from bisheng.approval.domain.repositories.approval_query_repository import ApprovalQueryRepository
from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum
from bisheng.permission.domain.schemas import GrantMutationChange, GrantMutationRequest, GrantSubjectInput
from bisheng.selfcheck.domain.checks.iam.common import Failed, iam_check, require_bot, run_admin, user_names
from bisheng.selfcheck.domain.checks.iam.smokes import RETAINED_APPROVAL, sweep_admin
from bisheng.selfcheck.domain.registry import Outcome
from bisheng.selfcheck.domain.repositories.iam_repository import IamRepository
from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, Retained, running_prefixes, stale

RESOURCE = "knowledge_space"
JOIN_SCENARIO = "knowledge_space_subscribe_request"
# Grants project to OpenFGA in the same request; the wait only covers a slow projection.
GRANT_WAIT = 10.0


# ---- seams the tests replace ----------------------------------------------------


async def _create_space(admin, name: str, auth_type: AuthTypeEnum, is_released: bool = False) -> int:
    from bisheng.selfcheck.domain.checks.kb import _support as kb

    async with kb.space_service(admin) as svc:
        space = await svc.create_knowledge_space(
            name=name,
            description="系统自检临时数据, 自检结束自动删除",
            auth_type=auth_type,
            is_released=is_released,  # "publish to the square"; only a released space is listed there
            skip_user_limit=True,  # the administrator's own space quota stays untouched
        )
    return space.id


async def _delete_space(admin, space_id: int) -> None:
    from bisheng.selfcheck.domain.checks.kb import _support as kb

    await kb.delete_space(admin, space_id)


async def _resource_api():
    """The api behind /resources/{type}/{id}/grants:mutate. Its HTTP wiring exists only in the
    API process, so build it from the runtime parts every process installs."""
    from bisheng.permission.application.access import (
        get_f048_resource_registry,
        get_f048_runtime,
        get_grant_subject_directory,
    )
    from bisheng.permission.application.resource_api import F048ResourcePermissionApi

    return F048ResourcePermissionApi(
        resources=await get_f048_resource_registry(),
        runtime=await get_f048_runtime(),
        subjects=await get_grant_subject_directory(),
    )


async def _actor(user):
    from bisheng.permission.application.identity import resolve_permission_actor

    return await resolve_permission_actor(user)


async def _run_group_id(ctx) -> int | None:
    ids = await IamRepository.group_ids_named(f"{ctx.prefix}_group")
    return ids[0] if ids else None


async def _subscribe(bot, space_id: int) -> dict:
    from bisheng.selfcheck.domain.checks.kb import _support as kb

    async with kb.space_service(bot) as svc:
        return await svc.subscribe_space(space_id)


async def _join_instance(bot, space_id: int):
    key = f"space:{space_id}:user:{bot.user_id}"
    instances = await ApprovalQueryRepository.list_instances_by_applicant(bot.tenant_id, bot.user_id)
    return next((i for i in instances if i.scenario_code == JOIN_SCENARIO and i.business_key == key), None)


# ---- IAM-022 ---------------------------------------------------------------------


def _lowest_model(models: list[dict]) -> str | None:
    usable = [m for m in models if m.get("active") and not m.get("visibility_only") and m["key"] != "owner"]
    return min(usable, key=lambda m: (m.get("level") or 99, m["key"] != "viewer"))["key"] if usable else None


async def _my_actions(api, bot_actor, space_id: int) -> list[str]:
    deadline = time.monotonic() + GRANT_WAIT
    while True:
        try:
            data = await api.get_my_permissions(resource_type=RESOURCE, resource_id=str(space_id), actor=bot_actor)
            if data.get("actions"):
                return list(data["actions"])
        except BaseErrorCode:
            pass  # not visible to the bot (yet)
        if time.monotonic() >= deadline:
            return []
        await asyncio.sleep(1)


@iam_check("IAM-022", "smoke", needs=("IAM-016", "IAM-019", "IAM-021", "IAM-001", "KB-009"), timeout=60)
async def resource_grant_takes_effect(ctx):
    bot = require_bot(ctx)
    group_id = await _run_group_id(ctx)
    if group_id is None:
        raise Failed("「能新建用户组并添加成员」一项没有建好临时用户组，这一项没法验证授权。", "准备用户组")  # noqa: RUF001
    admin = await run_admin(ctx)
    name = f"{ctx.prefix}_grant_space"
    space_id = await _create_space(admin, name, AuthTypeEnum.PRIVATE)
    api = await _resource_api()
    admin_actor, bot_actor = await _actor(admin), await _actor(bot)
    grant: dict = {}  # the grant still to remove: assignee id/version, resource version, release

    async def remove() -> None:
        request = GrantMutationRequest(
            idempotency_key=f"{ctx.prefix}-iam022-remove",
            expected_resource_version=grant["resource_version"],
            expected_catalog_release_id=grant["release"],
            changes=(
                GrantMutationChange(
                    op="REMOVE", assignee_id=grant["assignee_id"], expected_assignee_version=grant["version"]
                ),
            ),
        )
        await api.mutate_grants(resource_type=RESOURCE, resource_id=str(space_id), actor=admin_actor, request=request)
        grant.clear()

    async def drop() -> None:
        if grant:
            await remove()
        await _delete_space(admin, space_id)

    ctx.register_cleanup("knowledge_space", name, drop)
    context = await api.get_context(resource_type=RESOURCE, resource_id=str(space_id), actor=admin_actor)
    models = await api.get_grantable_models(resource_type=RESOURCE, resource_id=str(space_id), actor=admin_actor)
    model = _lowest_model(models)
    if model is None:
        raise Failed("知识空间没有可以授予的权限: 权限规则里没有启用中的知识空间权限。", "读取可授权限")
    result = await api.mutate_grants(
        resource_type=RESOURCE,
        resource_id=str(space_id),
        actor=admin_actor,
        request=GrantMutationRequest(
            idempotency_key=f"{ctx.prefix}-iam022-add",
            expected_resource_version=context["resource_version"],
            expected_catalog_release_id=context["catalog_release_id"],
            changes=(
                GrantMutationChange(
                    op="ADD", model_key=model, subject=GrantSubjectInput(type="user_group", id=str(group_id))
                ),
            ),
        ),
    )
    item = next(
        (i for i in result["items"] if (i["subject"]["type"], i["subject"]["id"]) == ("user_group", str(group_id))),
        None,
    )
    if item is None:
        raise Failed("提交授权后，知识空间的授权列表里没有这个用户组。", "授权")  # noqa: RUF001
    grant.update(
        assignee_id=item["assignee_id"],
        version=item["assignee_version"],
        resource_version=result["resource_version"],
        release=context["catalog_release_id"],
    )
    if not await _my_actions(api, bot_actor, space_id):
        raise Failed(
            f"把知识空间的「{model}」权限授给用户组后，等了 {GRANT_WAIT:.0f} 秒，组内成员仍然没有这个知识空间的权限。",  # noqa: RUF001
            "验证生效",
        )
    await remove()
    return None


# ---- IAM-023 ---------------------------------------------------------------------


@iam_check("IAM-023", "smoke", needs=("IAM-016", "IAM-006", "KB-009"), timeout=60)
async def space_join_approval(ctx):
    bot = require_bot(ctx)
    admin = await run_admin(ctx)
    name = f"{ctx.prefix}_join_space"
    space_id = await _create_space(admin, name, AuthTypeEnum.APPROVAL)

    async def drop() -> None:
        await _delete_space(admin, space_id)

    ctx.register_cleanup("knowledge_space", name, drop)
    result = await _subscribe(bot, space_id)
    instance = await _join_instance(bot, space_id)
    if instance is not None:

        async def withdraw() -> str:
            current = await ApprovalInstanceRepository.get_instance(instance.id)
            if current is not None and current.status == "pending":
                await ApprovalCenterService.withdraw_instance(
                    instance_id=instance.id, operator_user_id=bot.user_id, operator_user_name=bot.user_name
                )
            return RETAINED_APPROVAL

        ctx.register_cleanup("approval_instance", str(instance.id), withdraw)
    if result.get("status") == "subscribed":
        # The bot is now a member; deleting the space removes the membership.
        return Outcome("pass", "知识空间加入审批配置成了直接通过，申请没有经过审批人。")  # noqa: RUF001
    if instance is None or instance.status != "pending":
        raise Failed(
            "申请加入知识空间后，没有生成待审批的审批单。",  # noqa: RUF001
            "提交申请",
        )
    tasks = [t for t in await ApprovalInstanceRepository.list_tasks(instance.id) if t.status == "pending"]
    missing = []
    for task in tasks:
        todo = await ApprovalQueryRepository.list_tasks_by_approver(task.tenant_id, task.approver_user_id)
        if task.id not in {t.id for t in todo}:
            missing.append(task.approver_user_id)
    if missing or not tasks:
        who = await user_names(missing) if missing else "审批人"
        raise Failed(f"申请已提交，但{who}的待办里看不到这条审批。", "审批人待办")  # noqa: RUF001
    await withdraw()
    owner = "空间负责人" if admin.user_id in {t.approver_user_id for t in tasks} else f"{len(tasks)} 位审批人"
    return Outcome("pass", f"加入申请已进入{owner}的待办，随后已撤回。")  # noqa: RUF001


# ---- leftovers of an earlier run (AC-28) -------------------------------------------


async def _sweep_spaces():
    """`selfcheck_` spaces of earlier runs, whoever owns them, deleted as the run's administrator.

    IAM-022/023 and E2E-040 spaces belong to an administrator. The bot's own spaces are KB's, but
    the KB sweeper cannot act at run start: the bot is still disabled then. One failed space does
    not stop the others.
    """
    admin = await sweep_admin()
    if admin is None:
        return []
    keep = await running_prefixes()
    retained = []
    for space in await IamRepository.spaces_named(PREFIX):
        if not stale(space.name, keep):
            continue
        try:
            await _delete_space(admin, space.id)
        except Exception as exc:
            logger.opt(exception=True).warning("[selfcheck] sweeping knowledge space {} failed", space.id)
            retained.append(Retained(kind=RESOURCE, ref=space.name, reason=f"删除失败（{exc}）"))  # noqa: RUF001
    return retained


Cleanup.add_sweeper("iam_knowledge_space", _sweep_spaces)
