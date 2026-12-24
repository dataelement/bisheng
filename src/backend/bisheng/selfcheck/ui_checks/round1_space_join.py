"""E2E-040: the bot applies to join an approval-required space; the request reaches the approver and is withdrawn.

Nobody approves (AC-30): the acceptance case lets the owner click "approve", the self-check stops
at "pending", like IAM-023. The space belongs to the super administrator who started the run
(created through the service, as in IAM-023). When that admin is one of the approvers, the case
also opens the admin's "my approvals" page and finds the task there; it never clicks approve.
"""

import time

from bisheng.selfcheck.ui_checks import ui_check
from bisheng.selfcheck.ui_checks.ctx import CaseFailed

JOIN_WAIT = 20.0


async def _create_space(run_id: int, name: str) -> int:
    from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum
    from bisheng.selfcheck.domain.checks.iam.access import _create_space as create
    from bisheng.selfcheck.ui_checks.ctx import run_admin

    # Released, as in the acceptance case: the square lists only spaces published to it.
    return await create(await run_admin(run_id), name, AuthTypeEnum.APPROVAL, is_released=True)


def _track_space(ui, name: str, space_id: int) -> None:
    async def remove() -> None:
        from bisheng.selfcheck.domain.checks.iam.access import _delete_space
        from bisheng.selfcheck.ui_checks.ctx import run_admin

        await _delete_space(await run_admin(ui.run_id), space_id)

    ui.register_cleanup("knowledge_space", name, remove)


async def _pending_request(space_id: int) -> dict | None:
    """The bot's join request and whether the run's admin is one of its approvers."""
    from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
    from bisheng.selfcheck.domain.checks.iam.access import _join_instance
    from bisheng.selfcheck.domain.checks.kb._support import bot_user

    bot = await bot_user()
    instance = await _join_instance(bot, space_id) if bot else None
    if instance is None:
        return None
    tasks = [t for t in await ApprovalInstanceRepository.list_tasks(instance.id) if t.status == "pending"]
    return {"id": instance.id, "status": instance.status, "approvers": [t.approver_user_id for t in tasks]}


def _track_withdraw(ui, instance_id: int):
    async def withdraw() -> str:
        from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
        from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService
        from bisheng.selfcheck.domain.checks.iam.smokes import RETAINED_APPROVAL
        from bisheng.selfcheck.domain.checks.kb._support import bot_user

        current = await ApprovalInstanceRepository.get_instance(instance_id)
        bot = await bot_user()
        if current is not None and current.status == "pending" and bot is not None:
            await ApprovalCenterService.withdraw_instance(
                instance_id=instance_id, operator_user_id=bot.user_id, operator_user_name=bot.user_name
            )
        return RETAINED_APPROVAL

    ui.register_cleanup("approval_instance", str(instance_id), withdraw)
    return withdraw


async def _admin_id(run_id: int) -> int:
    from bisheng.selfcheck.ui_checks.ctx import run_admin

    return (await run_admin(run_id)).user_id


@ui_check("IAM-036", "E2E-040", needs=("IAM-023",), timeout=180)
def join_request_reaches_approver(ui):
    # The square search box takes at most 40 characters; the prefix alone is 28.
    name = ui.name("ui_join")
    with ui.step("准备需审批的知识空间"):
        space_id = ui.call(_create_space, ui.run_id, name)
        _track_space(ui, name, space_id)

    page = ui.page
    with ui.step("在发现广场申请加入"):
        page.goto(ui.client_url("/square?type=knowledge"))
        page.get_by_test_id("square-tab-knowledge").click()
        page.get_by_test_id("square-kspace-search").fill(name)
        card = page.get_by_test_id("square-kspace-card").filter(has_text=name)
        card.hover()
        card.get_by_test_id("square-kspace-join").click()
    with ui.step("申请进入待审批"):
        deadline = time.monotonic() + JOIN_WAIT
        request = None
        while request is None and time.monotonic() < deadline:
            page.wait_for_timeout(1_000)
            request = ui.call(_pending_request, space_id)
        if request is None:
            raise CaseFailed("在发现广场点了「加入」, 但没有生成审批单")
        withdraw = _track_withdraw(ui, request["id"])
        if request["status"] != "pending" or not request["approvers"]:
            raise CaseFailed(f"审批单生成了, 但没有进入待审批 (状态 {request['status']}) 或没有审批人")
    with ui.step("在我的申请中看到待审批"):
        page.get_by_test_id("sidebar-user-settings").click()
        page.get_by_test_id("settings-nav-my-requests").click()
        page.locator('[data-testid="approval-request-item"][data-status="pending"]').filter(has_text=name).wait_for()

    if ui.call(_admin_id, ui.run_id) not in request["approvers"]:
        ui.call(withdraw)
        return "申请已送到审批人的待办。你不是这条申请的审批人, 所以没有打开审批页。申请已撤回"
    admin = ui.admin_page
    with ui.step("审批人在我的审批中看到申请"):
        admin.goto(ui.client_url("/"))
        admin.get_by_test_id("sidebar-user-settings").click()
        admin.get_by_test_id("settings-nav-my-tasks").click()
        admin.get_by_test_id("approval-filter-pending").click()
        admin.get_by_test_id("approval-task-item").filter(has_text=name).wait_for()
    ui.call(withdraw)
    return "申请已进入你的「我的审批」待处理列表。自检没有替你审批, 已撤回申请"
