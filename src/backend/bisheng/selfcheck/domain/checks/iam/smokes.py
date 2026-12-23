"""IAM checks that write data: login, password, organization, roles, approval, brand, OAuth2 (F001 T015).

Ordinary-user steps run as ``selfcheck_bot``. Steps only an administrator may take
(create a department, group, role, OAuth2 client, invite batch, brand asset) run as
the super administrator who started the run. Every object is named ``ctx.prefix...``,
registers its cleanup, and has a sweeper for leftovers of a crashed run. Approval
requests only reach "pending" and are then withdrawn: nobody approves (AC-30).
"""

import asyncio
import base64
import hashlib
import secrets
from datetime import datetime
from io import BytesIO
from pathlib import PurePosixPath
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import rsa
from fastapi import UploadFile
from starlette.datastructures import Headers
from starlette.requests import Request

from bisheng.api.services.invite_code.invite_code import InviteCodeService
from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
from bisheng.approval.domain.repositories.approval_query_repository import ApprovalQueryRepository
from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository
from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService
from bisheng.approval.domain.services.user_menu_access_service import UserMenuAccessService
from bisheng.brand.domain.services.brand_service import BrandService
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.database.constants import DefaultRole
from bisheng.department.domain.schemas.department_schema import DepartmentCreate, DepartmentMemberAdd
from bisheng.department.domain.services.department_service import DepartmentService
from bisheng.oauth2_provider.domain.schemas.client import OAuth2ClientCreate
from bisheng.oauth2_provider.runtime import build_oauth2_runtime
from bisheng.permission.application import PermissionObject, PermissionSubject, get_permission_relation_api
from bisheng.role.domain.schemas.role_schema import RoleCreateRequest
from bisheng.role.domain.services.role_service import RoleService
from bisheng.selfcheck.domain.checks.iam.common import (
    MENU_NAMES,
    Failed,
    iam_check,
    menu_names,
    require_bot,
    run_admin,
    user_names,
    web_menu,
)
from bisheng.selfcheck.domain.checks.iam.probes import EXCEPTION_NAMES, _login_key_pair
from bisheng.selfcheck.domain.models.run import SelfcheckRunDao
from bisheng.selfcheck.domain.registry import Outcome
from bisheng.selfcheck.domain.repositories.iam_repository import IamRepository
from bisheng.selfcheck.domain.services.bot_account import BOT_NAME, BotAccount, bot_user_id, starter_identity
from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, is_run_name
from bisheng.user.application.platform_auth import issue_password_session, validate_password_identity
from bisheng.user.domain.models.user import UserDao
from bisheng.user.domain.schemas.password_identity import PasswordLoginIdentity
from bisheng.user.domain.services.user import UserService
from bisheng.user.platform_auth_runtime import platform_auth_service
from bisheng.user_group.domain.schemas.user_group_schema import UserGroupCreate
from bisheng.user_group.domain.services.user_group_service import UserGroupService
from bisheng.utils import generate_uuid
from bisheng.utils.constants import CAPTCHA_PREFIX

LOGIN_CLIENT = "bisheng-desktop"  # native client: no browser Origin check, token comes back in the body
CAPTCHA_TEXT = "sc01"
# Menus an ordinary role usually lacks; IAM-020 grants the first one the bot does not have yet.
EXTRA_MENUS = ("dataset", "evaluation", "mark_task", "board", "tool", "mcp", "channel")
MENU_APPLY_STATES = {
    **EXCEPTION_NAMES,
    "exception": "审批单进入了异常状态",
    "pending": "审批单没有生成审批任务",
}
MENU_APPLY_CANDIDATES = ("knowledge_space", "apps", "subscription", "linsight_task_mode", "home", *EXTRA_MENUS)
OAUTH_REDIRECT = "https://selfcheck.invalid/callback"
BRAND_CATEGORY = "favicon"
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
RETAINED_APPROVAL = "审批记录和站内信不能删除，申请已撤回。"  # noqa: RUF001


# ---- login helpers ---------------------------------------------------------


def _strong_password() -> str:
    return f"Sc{secrets.token_urlsafe(12)}#7"


async def _encrypt(plain: str) -> str:
    public_key = (await asyncio.to_thread(_login_key_pair))[0]
    return base64.b64encode(rsa.encrypt(plain.encode(), public_key)).decode()


def _internal_request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/login",
            "headers": [],
            "query_string": b"",
            "client": ("127.0.0.1", 0),
            "server": ("selfcheck", 80),
            "scheme": "http",
        }
    )


async def _set_password(user_id: int, plain: str) -> None:
    """Admin reset: the same strength check and storage as POST /api/v1/user/reset_password."""
    user = await UserDao.aget_user(user_id)
    user.password = UserService.decrypt_md5_password_strict(await _encrypt(plain))
    user.password_update_time = datetime.now()
    await UserDao.aupdate_user(user)
    await UserService.clear_error_password_key(user_id)


async def _login(ctx, user_name: str, plain: str, step: str) -> dict:
    """Password login like POST /api/v1/auth/login; the session is revoked at run end."""
    body = {"user_name": user_name, "password": await _encrypt(plain)}
    if await settings.aget_from_db("use_captcha"):
        key = CAPTCHA_PREFIX + generate_uuid()[:8]
        await (await get_redis_client()).aset(key, CAPTCHA_TEXT, expiration=300)
        body.update(captcha_key=key, captcha=CAPTCHA_TEXT)
    request = _internal_request()
    identity = await validate_password_identity(body, request, None)
    if not isinstance(identity, PasswordLoginIdentity):
        code = getattr(identity, "status_code", "")
        raise Failed(f"自检账号用密码登录失败: {getattr(identity, 'status_message', identity)}（错误码 {code}）", step)  # noqa: RUF001
    service = platform_auth_service()
    body = SimpleNamespace(client_id=LOGIN_CLIENT, device_label=ctx.prefix, client_version=None)
    data = await issue_password_session(identity, request, service, body)
    token = data["access_token"]

    async def logout() -> None:
        await service.logout(token)

    ctx.register_cleanup("login_session", data["session_id"], logout)
    return data


# ---- cleanup helpers -------------------------------------------------------


async def sweep_admin() -> UserPayload | None:
    """Sweepers run at run start, as the administrator of the running run."""
    runs = await SelfcheckRunDao.alist_running()
    if not runs:
        return None
    return await starter_identity(runs[0].id)


async def drop_department(dept_id: str, status: str, bot_id: int | None, admin) -> None:
    if status == "active":
        await DepartmentService.aset_admins(dept_id, [], admin)
        if bot_id is not None:
            try:
                await DepartmentService.aremove_member(dept_id, bot_id, admin)
            except Exception:
                pass  # not a member: nothing to remove
        await DepartmentService.adelete_department(dept_id, admin)
    await DepartmentService.apurge_department(dept_id, admin)


# ---- checks ----------------------------------------------------------------


@iam_check("IAM-016", "smoke", needs=("IAM-003",))
async def new_user_gets_default_menus(ctx):
    # Decision 7: no new account per run. The bot is created by the same steps as an
    # administrator creating a user (UserService.create_user), so its menus show what a new user gets.
    bot = require_bot(ctx)
    if DefaultRole not in bot.user_role:
        return Outcome("fail", "新建的自检账号没有拿到默认角色「普通用户」，新用户登录后会没有菜单。")  # noqa: RUF001
    _, menus = await web_menu(bot.user_id)
    if "workstation" not in menus:
        return Outcome(
            "fail",
            f"默认角色「普通用户」的菜单里没有「前台」，新用户进不了前台。现有菜单: {menu_names(sorted(menus))}。",  # noqa: RUF001
        )
    return Outcome("pass", f"新用户拿到了默认角色的菜单: {menu_names(sorted(menus))}。")


@iam_check("IAM-014", "smoke", needs=("IAM-016", "IAM-004"))
async def password_login_session(ctx):
    bot = require_bot(ctx)
    plain = _strong_password()
    await _set_password(bot.user_id, plain)
    data = await _login(ctx, BOT_NAME, plain, "密码登录")
    inspected = await platform_auth_service().inspect(data["access_token"])
    if str(inspected["user"]["id"]) != str(bot.user_id):
        raise Failed("登录后读到的会话不属于自检账号。", "读取会话")
    return None


@iam_check("IAM-017", "smoke", needs=("IAM-016", "IAM-014"))
async def reset_and_change_password(ctx):
    bot = require_bot(ctx)
    reset = _strong_password()
    await _set_password(bot.user_id, reset)
    await _login(ctx, BOT_NAME, reset, "用重置后的密码登录")
    # Change password, as POST /api/v1/user/change_password does for the logged-in user.
    user = await UserDao.aget_user(bot.user_id)
    if user.password != UserService.decrypt_md5_password(await _encrypt(reset)):
        raise Failed("修改密码时，平台认为输入的旧密码不对。", "修改密码")  # noqa: RUF001
    changed = _strong_password()
    user.password = UserService.decrypt_md5_password_strict(await _encrypt(changed))
    user.password_update_time = datetime.now()
    await UserDao.aupdate_user(user)
    await _login(ctx, BOT_NAME, changed, "用修改后的密码登录")
    return None


@iam_check("IAM-018", "smoke", needs=("IAM-016", "IAM-001"))
async def department_with_admin(ctx):
    bot = require_bot(ctx)
    admin = await run_admin(ctx)
    roots = await DepartmentService.aget_children_layer(admin, None, False)
    if not roots:
        raise Failed("组织架构里没有根部门，首次启动时的组织架构初始化不完整。", "读取部门树")  # noqa: RUF001
    dept = await DepartmentService.acreate_department(
        DepartmentCreate(name=f"{ctx.prefix}_dept", parent_id=roots[0]["id"]), admin
    )

    async def drop() -> None:
        await drop_department(dept.dept_id, "active", bot.user_id, admin)

    ctx.register_cleanup("department", dept.name, drop)
    await DepartmentService.aadd_members(dept.dept_id, DepartmentMemberAdd(user_ids=[bot.user_id]), admin)
    await DepartmentService.aset_admins(dept.dept_id, [bot.user_id], admin)
    admins = await DepartmentService.aget_admins(dept.dept_id, admin)
    if bot.user_id not in {a["user_id"] for a in admins}:
        raise Failed("设置部门管理员后，部门的管理员列表里没有这个账号: 权限服务没有记下这条关系。", "设置部门管理员")  # noqa: RUF001
    return None


@iam_check("IAM-019", "smoke", needs=("IAM-016", "IAM-001"))
async def user_group_members(ctx):
    bot = require_bot(ctx)
    admin = await run_admin(ctx)
    group = await UserGroupService.acreate_group(UserGroupCreate(group_name=f"{ctx.prefix}_group"), admin)
    group_id = group["id"]

    async def drop() -> None:
        await UserGroupService.adelete_group(group_id, admin)

    ctx.register_cleanup("user_group", group["group_name"], drop)
    await UserGroupService.aadd_members(group_id, [bot.user_id], admin)
    members = await UserGroupService.aget_members(group_id, 1, 50, "", admin)
    if bot.user_id not in {m["user_id"] for m in members["data"]}:
        raise Failed("把账号加入用户组后，组的成员列表里没有它。", "添加成员")  # noqa: RUF001
    permissions = await get_permission_relation_api()
    if not await permissions.check(
        subject=PermissionSubject("user", str(bot.user_id)),
        relation="member",
        resource=PermissionObject("user_group", str(group_id)),
    ):
        raise Failed("成员已存进数据库，但权限服务里没有这条用户组成员关系，成员拿不到用户组的权限。", "添加成员")  # noqa: RUF001
    return None


@iam_check("IAM-020", "smoke", needs=("IAM-016", "IAM-014"))
async def role_menu_grant(ctx):
    bot = require_bot(ctx)
    admin = await run_admin(ctx)
    _, before = await web_menu(bot.user_id)
    target = next((m for m in EXTRA_MENUS if m not in before), None)
    if target is None:
        return Outcome("pass", "默认角色已经有全部可选菜单，不需要再验证授予角色。")  # noqa: RUF001
    role = await RoleService.create_role_with_menu(
        RoleCreateRequest(role_name=f"{ctx.prefix}_role", menu_ids=["admin", target]), admin
    )

    async def drop() -> None:
        await RoleService.delete_role(role.id, admin)

    ctx.register_cleanup("role", role.role_name, drop)
    await BotAccount.grant_roles(ctx.run_id, [role.id])
    _, after = await web_menu(bot.user_id)
    if target not in after:
        raise Failed(f"给账号授予新角色后，账号的菜单里没有「{MENU_NAMES.get(target, target)}」。", "授予角色")  # noqa: RUF001
    return None


@iam_check("IAM-025", "smoke", level="可选", group="default_off", needs=("IAM-016",))
async def menu_access_request_pending(ctx):
    bot = require_bot(ctx)
    scenario = await ApprovalScenarioRepository.get_scenario_by_code(bot.tenant_id, "menu_access_request")
    if scenario is None or not scenario.enabled:
        return Outcome("disabled", "菜单权限申请的审批场景没有启用。")
    user = await UserDao.aget_user(bot.user_id)
    _, menus = await web_menu(bot.user_id)
    menu_key = None
    for key in MENU_APPLY_CANDIDATES:
        if key not in menus and await UserPayload.compute_menu_approval_mode_for_menu(user, key):
            menu_key = key
            break
    if menu_key is None:
        return Outcome("disabled", "默认角色没有开启菜单申请，前台不会出现申请入口。")  # noqa: RUF001
    result = await ApprovalCenterService.apply_menu_access_request(
        login_user=bot, menu_key=menu_key, menu_name=menu_key, reason=f"{ctx.prefix} 系统自检, 随后自动撤回"
    )
    instance_id = result["instance_id"]
    if result["decision"] == "pass":
        # The branch is set to pass straight through: the grant already exists, so take it back.
        async def revoke() -> str:
            rows = await UserMenuAccessService.revoke_menu_access(
                tenant_id=bot.tenant_id,
                user_id=bot.user_id,
                menu_key=menu_key,
                grant_source="approval_instance",
                grant_instance_id=instance_id,
                revoked_by_user_id=bot.user_id,
                revoked_reason=f"{ctx.prefix} 自检收回",
            )
            if not rows:
                return "未找到本次自检的有效菜单授权，请核对异步审批执行结果。"  # noqa: RUF001
            return "审批记录不能删除，授予的菜单已收回。"  # noqa: RUF001

        ctx.register_cleanup("menu_grant", str(instance_id), revoke)
        return Outcome("pass", "菜单申请配置成了直接通过，申请没有经过审批人。")  # noqa: RUF001

    async def withdraw() -> str:
        instance = await ApprovalInstanceRepository.get_instance(instance_id)
        if instance is not None and instance.status == "pending":
            await ApprovalCenterService.withdraw_instance(
                instance_id=instance_id, operator_user_id=bot.user_id, operator_user_name=bot.user_name
            )
        return RETAINED_APPROVAL

    ctx.register_cleanup("approval_instance", str(instance_id), withdraw)
    if result["decision"] != "pending" or not result["task_ids"]:
        state = result.get("exception_type") or result["decision"]
        return Outcome(
            "fail",
            f"菜单申请没有送到审批人: {MENU_APPLY_STATES.get(state, state)}。",
        )
    tasks = [t for t in await ApprovalInstanceRepository.list_tasks(instance_id) if t.id in result["task_ids"]]
    missing = []
    for task in tasks:
        todo = await ApprovalQueryRepository.list_tasks_by_approver(task.tenant_id, task.approver_user_id)
        if task.id not in {t.id for t in todo}:
            missing.append(task.approver_user_id)
    if missing or not tasks:
        who = await user_names(missing) if missing else "审批人"
        return Outcome("fail", f"申请已提交，但{who}的待办里看不到这条审批。")  # noqa: RUF001
    await withdraw()
    return Outcome("pass", f"菜单申请已进入 {len(tasks)} 位审批人的待办，随后已撤回。")  # noqa: RUF001


@iam_check("IAM-026", "smoke")
async def brand_asset_upload(ctx):
    service = BrandService()
    upload = UploadFile(
        file=BytesIO(PNG_1X1), filename=f"{ctx.prefix}.png", headers=Headers({"content-type": "image/png"})
    )
    asset = await service.upload_asset(upload, BRAND_CATEGORY)
    path = asset.relative_path

    async def drop() -> None:
        await service.delete_asset(BRAND_CATEGORY, path)

    ctx.register_cleanup("brand_asset", path, drop)
    storage = await get_minio_storage()
    bucket = settings.object_storage.minio.public_bucket
    try:
        stat = await asyncio.to_thread(storage.minio_client_sync.stat_object, bucket, path)
    except Exception as e:
        raise Failed(f"上传的图片在文件存储（MinIO 公共桶 {bucket}）里找不到（{e}）。", "读取对象") from e  # noqa: RUF001
    if stat.content_type != "image/png":
        raise Failed(f"上传的 PNG 图片存下来的文件类型是 {stat.content_type}，应该是 image/png。", "读取对象")  # noqa: RUF001
    return None


@iam_check("IAM-031", "smoke", level="可选", group="integration", needs=("IAM-016", "IAM-030", "IAM-005"))
async def oauth2_authorization_code(ctx):
    bot = require_bot(ctx)
    issuer = (settings.dsh.platform_public_url or settings.open_api.public_base_url).rstrip("/")
    runtime = await build_oauth2_runtime()
    created = await runtime.clients.create_client(
        OAuth2ClientCreate(
            client_id=f"{ctx.prefix}-client",
            client_name=f"{ctx.prefix}_client",
            redirect_uris=[OAUTH_REDIRECT],
            require_consent=False,
        )
    )
    client_id, secret = created.client.client_id, created.client_secret

    async def drop() -> None:
        await runtime.clients.delete_client(client_id)

    ctx.register_cleanup("oauth2_client", client_id, drop)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    request_id, _, _ = await runtime.auth.start_authorization(
        client_id=client_id,
        redirect_uri=OAUTH_REDIRECT,
        response_type="code",
        scope="openid profile",
        state=ctx.prefix,
        code_challenge=challenge,
        code_challenge_method="S256",
        nonce=generate_uuid(),
    )
    callback = await runtime.auth.approve_request_direct(
        request_id=request_id, user_id=bot.user_id, tenant_id=bot.tenant_id
    )
    code = parse_qs(urlsplit(callback).query).get("code", [None])[0]
    if not code:
        raise Failed("授权后，平台跳回第三方应用的地址里没有授权码。", "授权")  # noqa: RUF001
    tokens = await runtime.auth.exchange_code(
        origin=issuer,
        code=code,
        client_id=client_id,
        redirect_uri=OAUTH_REDIRECT,
        code_verifier=verifier,
        client_secret=secret,
    )

    async def revoke() -> None:
        await runtime.auth.revoke_token(
            token=tokens.refresh_token or tokens.access_token, client_id=client_id, client_secret=secret
        )

    ctx.register_cleanup("oauth2_token", client_id, revoke)
    info = await runtime.auth.userinfo(f"Bearer {tokens.access_token}")
    if info.sub != str(bot.user_id):
        raise Failed(f"第三方应用用令牌读到的用户不是自检账号（读到的用户编号是 {info.sub}）。", "读取用户信息")  # noqa: RUF001
    return None


@iam_check("IAM-032", "smoke", level="可选", group="default_off", needs=("IAM-016",))
async def invite_code_bind(ctx):
    if not (await settings.aget_all_config()).get("linsight_invitation_code"):
        return Outcome("disabled", "深度研究邀请码没有开启。")
    bot = require_bot(ctx)
    admin = await run_admin(ctx)
    codes = await InviteCodeService.create_batch_invite_codes(admin, name=ctx.prefix, num=1, limit=3)
    listed = await InviteCodeService.list_invite_codes(codes[0], 1, 10)
    row = next((item for item in listed["items"] if item["code"] == codes[0]), None)
    if row is None:
        raise Failed("新生成的邀请码在「邀请码」列表里查不到。", "查询邀请码")

    async def drop() -> None:
        await InviteCodeService.delete_invite_code(row["id"])

    ctx.register_cleanup("invite_code", ctx.prefix, drop)
    await InviteCodeService.bind_invite_code(bot, codes[0])
    remaining = await InviteCodeService.get_invite_code_num(bot)
    if remaining != 3:
        raise Failed(f"账号绑定邀请码后，剩余次数是 {remaining}，应该是 3。", "读取剩余次数")  # noqa: RUF001
    return None


# ---- sweepers for leftovers of an earlier run (AC-28) -----------------------


async def _sweep_departments():
    admin = await sweep_admin()
    if admin is None:
        return []
    bot_id = await bot_user_id()
    for dept in await IamRepository.departments_named(PREFIX):
        await drop_department(dept.dept_id, dept.status, bot_id, admin)
    return []


async def _sweep_groups():
    admin = await sweep_admin()
    if admin is None:
        return []
    for group_id in await IamRepository.group_ids_named(PREFIX):
        await UserGroupService.adelete_group(group_id, admin)
    return []


async def _sweep_roles():
    admin = await sweep_admin()
    if admin is None:
        return []
    for role_id in await IamRepository.role_ids_named(PREFIX):
        await RoleService.delete_role(role_id, admin)
    return []


async def _sweep_invite_codes():
    listed = await InviteCodeService.list_invite_codes(PREFIX, 1, 100)
    for item in listed["items"]:
        if is_run_name(item["batch_name"]):
            await InviteCodeService.delete_invite_code(item["id"])
    return []


async def _sweep_oauth2_clients():
    runtime = await build_oauth2_runtime()
    rows, _ = await runtime.clients.list_clients(keyword=PREFIX, page=1, page_size=100)
    for row in rows:
        if is_run_name(row.client_id):
            await runtime.clients.delete_client(row.client_id)
    return []


async def _sweep_brand_assets():
    service = BrandService()
    for option in await service.list_asset_options(BRAND_CATEGORY):
        # Stored as <dir>/<uuid hex>_<uploaded file name>.
        if is_run_name(PurePosixPath(option.relative_path or "").name.partition("_")[2]):
            await service.delete_asset(BRAND_CATEGORY, option.relative_path)
    return []


async def _sweep_approvals():
    """Withdraw menu requests the bot left pending; the rows themselves cannot be deleted."""
    bot_id = await bot_user_id()
    if bot_id is None:
        return []
    for instance in await ApprovalQueryRepository.list_instances_by_applicant(1, bot_id):
        if instance.status == "pending":
            await ApprovalCenterService.withdraw_instance(instance_id=instance.id, operator_user_id=bot_id)
    return []


Cleanup.add_sweeper("department", _sweep_departments)
Cleanup.add_sweeper("user_group", _sweep_groups)
Cleanup.add_sweeper("role", _sweep_roles)
Cleanup.add_sweeper("invite_code", _sweep_invite_codes)
Cleanup.add_sweeper("oauth2_client", _sweep_oauth2_clients)
Cleanup.add_sweeper("brand_asset", _sweep_brand_assets)
Cleanup.add_sweeper("approval_instance", _sweep_approvals)
