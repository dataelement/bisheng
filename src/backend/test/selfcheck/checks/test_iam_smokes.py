"""F001 T015: IAM checks that write data, and their cleanup (AC-27..AC-30).

Services are in-memory fakes. Besides pass/fail/disabled, the tests pin that every
created object registers a cleanup, that cleanups undo what the check did, and that
approval requests are withdrawn rather than approved (AC-30).
"""

from types import SimpleNamespace

import pytest

from bisheng.selfcheck.domain.checks.iam import smokes as sm
from bisheng.user.domain.schemas.password_identity import PasswordLoginIdentity

BOT_ID = 42
ADMIN = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1)


class Ctx:
    def __init__(self, bot=True):
        self.run_id, self.run_no = 7, "20261210000000ab01"
        self.prefix = f"selfcheck_{self.run_no}"
        self.bot = (
            SimpleNamespace(user_id=BOT_ID, user_name="selfcheck_bot", tenant_id=1, user_role=[2]) if bot else None
        )
        self.cleanups: list[tuple[str, str, object]] = []

    def register_cleanup(self, kind, ref, fn):
        self.cleanups.append((kind, ref, fn))

    async def cleanup(self):
        return [await fn() for _, _, fn in reversed(self.cleanups)]


def status(outcome):
    return "pass" if outcome is None else outcome.status


@pytest.fixture(autouse=True)
def as_admin(monkeypatch):
    async def run_admin(ctx):
        return ADMIN

    monkeypatch.setattr(sm, "run_admin", run_admin)


def menus(monkeypatch, *sequence):
    """web_menu returns each list in turn (before / after a change)."""
    calls = iter(sequence)
    last = {}

    async def web_menu(user_id):
        last["v"] = next(calls, last.get("v"))
        return [2], list(last["v"])

    monkeypatch.setattr(sm, "web_menu", web_menu)


async def test_smokes_fail_plainly_without_the_bot():
    outcome = await sm.department_with_admin(Ctx(bot=False))
    assert outcome.status == "fail" and "selfcheck_bot" in outcome.reason


# ---- IAM-016 ---------------------------------------------------------------


async def test_iam016_bot_has_default_menus(monkeypatch):
    menus(monkeypatch, ["workstation", "home"])
    assert (await sm.new_user_gets_default_menus(Ctx())).status == "pass"


async def test_iam016_fails_without_workbench_or_default_role(monkeypatch):
    menus(monkeypatch, ["home"])
    assert (await sm.new_user_gets_default_menus(Ctx())).status == "fail"
    ctx = Ctx()
    ctx.bot.user_role = [9]
    assert (await sm.new_user_gets_default_menus(ctx)).status == "fail"


# ---- IAM-014 / IAM-017 login and password ---------------------------------


class Login:
    """Fake password store + login + platform session service."""

    def __init__(self, monkeypatch, captcha=False):
        self.password = "md5(x)"
        self.bodies, self.logged_out, self.fail_login = [], [], False
        user = SimpleNamespace(user_id=BOT_ID, user_name="selfcheck_bot", password=None, password_update_time=None)

        async def aget_user(user_id):
            user.password = self.password
            return user

        async def aupdate_user(changed):
            self.password = changed.password
            return changed

        async def clear(user_id):
            return None

        async def encrypt(plain):
            return f"rsa({plain})"

        def strict(cipher):
            plain = cipher[4:-1]
            assert sm.UserService.password_meets_policy(plain)
            return f"md5({plain})"

        async def aget_from_db(key):
            return captcha if key == "use_captcha" else None

        async def get_redis():
            return SimpleNamespace(aset=self._aset)

        async def validate(body, request, response):
            self.bodies.append(body)
            if self.fail_login or f"md5({body['password'][4:-1]})" != self.password:
                return SimpleNamespace(status_code=10600, status_message="密码错误")
            return PasswordLoginIdentity(
                user=user, tenant_id=1, role_ids=(2,), is_department_admin=False, token_version=1
            )

        async def issue(identity, request, service, body):
            assert body.client_id == "bisheng-desktop"
            return {"access_token": f"tok{len(self.bodies)}", "session_id": f"sid{len(self.bodies)}"}

        login = self

        class Service:
            async def inspect(self, token):
                return {"user": {"id": BOT_ID}}

            async def logout(self, token):
                login.logged_out.append(token)

        monkeypatch.setattr(sm.UserDao, "aget_user", aget_user)
        monkeypatch.setattr(sm.UserDao, "aupdate_user", aupdate_user)
        monkeypatch.setattr(sm.UserService, "clear_error_password_key", clear)
        monkeypatch.setattr(sm.UserService, "decrypt_md5_password_strict", strict)
        monkeypatch.setattr(sm.UserService, "decrypt_md5_password", lambda cipher: f"md5({cipher[4:-1]})")
        monkeypatch.setattr(sm, "_encrypt", encrypt)
        monkeypatch.setattr(sm, "settings", SimpleNamespace(aget_from_db=aget_from_db))
        monkeypatch.setattr(sm, "get_redis_client", get_redis)
        monkeypatch.setattr(sm, "validate_password_identity", validate)
        monkeypatch.setattr(sm, "issue_password_session", issue)
        monkeypatch.setattr(sm, "platform_auth_service", Service)
        self.captchas = {}

    async def _aset(self, key, value, expiration=None):
        self.captchas[key] = value


async def test_iam014_logs_in_and_revokes_the_session_at_cleanup(monkeypatch):
    login = Login(monkeypatch)
    ctx = Ctx()
    assert status(await sm.password_login_session(ctx)) == "pass"
    assert [kind for kind, _, _ in ctx.cleanups] == ["login_session"]
    await ctx.cleanup()
    assert login.logged_out == ["tok1"]


async def test_iam014_fills_the_captcha_when_it_is_on(monkeypatch):
    login = Login(monkeypatch, captcha=True)
    assert status(await sm.password_login_session(Ctx())) == "pass"
    body = login.bodies[0]
    assert login.captchas[body["captcha_key"]] == body["captcha"]


async def test_iam014_reports_the_login_error(monkeypatch):
    login = Login(monkeypatch)
    login.fail_login = True
    outcome = await sm.password_login_session(Ctx())
    assert outcome.status == "fail" and "10600" in outcome.reason and outcome.failed_step == "密码登录"


async def test_iam017_reset_then_change_then_login(monkeypatch):
    login = Login(monkeypatch)
    ctx = Ctx()
    assert status(await sm.reset_and_change_password(ctx)) == "pass"
    assert len(login.bodies) == 2 and login.bodies[0]["password"] != login.bodies[1]["password"]
    assert [k for k, _, _ in ctx.cleanups] == ["login_session", "login_session"]


async def test_iam017_fails_when_the_new_password_does_not_log_in(monkeypatch):
    login = Login(monkeypatch)
    login.fail_login = True
    outcome = await sm.reset_and_change_password(Ctx())
    assert outcome.status == "fail" and outcome.failed_step == "用重置后的密码登录"


# ---- IAM-018 department ----------------------------------------------------


class Departments:
    def __init__(self, monkeypatch, roots=True, admins_stick=True):
        self.calls = []
        self.admins: set[int] = set()

        async def children(login_user, parent_id, include_archived):
            return [{"id": 1, "dept_id": "BS@root"}] if roots else []

        async def create(data, login_user):
            self.calls.append(("create", data.name, data.parent_id))
            return SimpleNamespace(dept_id="BS@x", name=data.name)

        async def add_members(dept_id, data, login_user):
            self.calls.append(("add_member", data.user_ids))

        async def set_admins(dept_id, user_ids, login_user):
            self.calls.append(("set_admins", list(user_ids)))
            if admins_stick:
                self.admins = set(user_ids)

        async def get_admins(dept_id, login_user):
            return [{"user_id": u} for u in self.admins]

        def recorder(name):
            async def fn(dept_id, *args):
                self.calls.append((name, dept_id))

            return fn

        svc = sm.DepartmentService
        monkeypatch.setattr(svc, "aget_children_layer", children)
        monkeypatch.setattr(svc, "acreate_department", create)
        monkeypatch.setattr(svc, "aadd_members", add_members)
        monkeypatch.setattr(svc, "aset_admins", set_admins)
        monkeypatch.setattr(svc, "aget_admins", get_admins)
        monkeypatch.setattr(svc, "aremove_member", recorder("remove_member"))
        monkeypatch.setattr(svc, "adelete_department", recorder("delete"))
        monkeypatch.setattr(svc, "apurge_department", recorder("purge"))


async def test_iam018_creates_prefixed_department_and_cleans_it_up(monkeypatch):
    depts = Departments(monkeypatch)
    ctx = Ctx()
    assert status(await sm.department_with_admin(ctx)) == "pass"
    assert depts.calls[0] == ("create", "selfcheck_20261210000000ab01_dept", 1)
    depts.calls.clear()
    await ctx.cleanup()
    assert [c[0] for c in depts.calls] == ["set_admins", "remove_member", "delete", "purge"]


async def test_iam018_fails_when_admin_relation_is_missing(monkeypatch):
    Departments(monkeypatch, admins_stick=False)
    ctx = Ctx()
    outcome = await sm.department_with_admin(ctx)
    assert outcome.status == "fail" and outcome.failed_step == "设置部门管理员"
    assert ctx.cleanups  # created data is still cleaned up


async def test_iam018_fails_without_root_department(monkeypatch):
    Departments(monkeypatch, roots=False)
    assert (await sm.department_with_admin(Ctx())).status == "fail"


# ---- IAM-019 user group ---------------------------------------------------


def groups(monkeypatch, members=(BOT_ID,), fga=True):
    calls = []

    async def create(data, login_user):
        calls.append(("create", data.group_name))
        return {"id": 5, "group_name": data.group_name}

    async def add(group_id, user_ids, login_user):
        calls.append(("add", user_ids))

    async def get_members(group_id, page, limit, keyword, login_user):
        return {"data": [{"user_id": u} for u in members]}

    async def delete(group_id, login_user):
        calls.append(("delete", group_id))

    class Api:
        async def check(self, *, subject, relation, resource):
            return fga

    async def api():
        return Api()

    monkeypatch.setattr(sm.UserGroupService, "acreate_group", create)
    monkeypatch.setattr(sm.UserGroupService, "aadd_members", add)
    monkeypatch.setattr(sm.UserGroupService, "aget_members", get_members)
    monkeypatch.setattr(sm.UserGroupService, "adelete_group", delete)
    monkeypatch.setattr(sm, "get_permission_relation_api", api)
    return calls


async def test_iam019_pass_and_cleanup(monkeypatch):
    calls = groups(monkeypatch)
    ctx = Ctx()
    assert status(await sm.user_group_members(ctx)) == "pass"
    assert calls[0] == ("create", "selfcheck_20261210000000ab01_group")
    await ctx.cleanup()
    assert calls[-1] == ("delete", 5)


async def test_iam019_fails_on_missing_member_or_relation(monkeypatch):
    groups(monkeypatch, members=())
    assert (await sm.user_group_members(Ctx())).status == "fail"
    groups(monkeypatch, fga=False)
    outcome = await sm.user_group_members(Ctx())
    assert outcome.status == "fail" and "权限服务" in outcome.reason


# ---- IAM-020 role ---------------------------------------------------------


def roles(monkeypatch):
    calls = []

    async def create(req, login_user):
        calls.append(("create", req.role_name, req.menu_ids))
        return SimpleNamespace(id=77, role_name=req.role_name)

    async def delete(role_id, login_user):
        calls.append(("delete", role_id))

    async def grant(run_id, role_ids):
        calls.append(("grant", role_ids))

    monkeypatch.setattr(sm.RoleService, "create_role_with_menu", create)
    monkeypatch.setattr(sm.RoleService, "delete_role", delete)
    monkeypatch.setattr(sm.BotAccount, "grant_roles", grant)
    return calls


async def test_iam020_grants_a_missing_menu_through_a_role(monkeypatch):
    calls = roles(monkeypatch)
    menus(monkeypatch, ["workstation", "dataset"], ["workstation", "dataset", "admin", "evaluation"])
    ctx = Ctx()
    assert status(await sm.role_menu_grant(ctx)) == "pass"
    assert calls[0] == ("create", "selfcheck_20261210000000ab01_role", ["admin", "evaluation"])
    assert calls[1] == ("grant", [77])
    await ctx.cleanup()
    assert calls[-1] == ("delete", 77)


async def test_iam020_fails_when_the_menu_does_not_show_up(monkeypatch):
    roles(monkeypatch)
    menus(monkeypatch, ["workstation"], ["workstation"])
    assert (await sm.role_menu_grant(Ctx())).status == "fail"


# ---- IAM-025 menu access request: pending then withdraw (AC-30) ------------


def menu_apply(monkeypatch, *, enabled=True, mode=True, decision="pending", visible=True):
    calls = []
    instance = SimpleNamespace(id=900, status="pending")

    async def scenario(tenant_id, code):
        return SimpleNamespace(enabled=enabled) if enabled is not None else None

    async def get_user(user_id):
        return SimpleNamespace(user_id=user_id)

    async def approval_mode(user, key):
        return mode

    async def apply(*, login_user, menu_key, menu_name, reason):
        calls.append(("apply", menu_key))
        task_ids = [31] if decision == "pending" else []
        return {"decision": decision, "instance_id": 900, "task_ids": task_ids, "exception_type": None}

    async def list_tasks(instance_id):
        return [SimpleNamespace(id=31, tenant_id=1, approver_user_id=1)]

    async def todo(tenant_id, approver_user_id):
        return [SimpleNamespace(id=31)] if visible else []

    async def get_instance(instance_id):
        return instance

    async def withdraw(*, instance_id, operator_user_id, operator_user_name=None, reason=None):
        calls.append(("withdraw", instance_id, operator_user_id))
        instance.status = "withdrawn"

    async def revoke(*, grant_instance_id, user_id, revoked_by_user_id, menu_key, **kwargs):
        assert user_id == revoked_by_user_id == BOT_ID
        assert menu_key == "knowledge_space"
        calls.append(("revoke", grant_instance_id))
        return [menu_key]

    async def decide(*args, **kwargs):
        raise AssertionError("self-check must never approve (AC-30)")

    monkeypatch.setattr(sm.ApprovalScenarioRepository, "get_scenario_by_code", scenario)
    monkeypatch.setattr(sm.UserDao, "aget_user", get_user)
    monkeypatch.setattr(sm.UserPayload, "compute_menu_approval_mode_for_menu", approval_mode)
    monkeypatch.setattr(sm.ApprovalCenterService, "apply_menu_access_request", apply)
    monkeypatch.setattr(sm.ApprovalCenterService, "withdraw_instance", withdraw)
    monkeypatch.setattr(sm.UserMenuAccessService, "revoke_menu_access", revoke)
    monkeypatch.setattr(sm.ApprovalCenterService, "decide_task", decide, raising=False)
    monkeypatch.setattr(sm.ApprovalInstanceRepository, "list_tasks", list_tasks)
    monkeypatch.setattr(sm.ApprovalInstanceRepository, "get_instance", get_instance)
    monkeypatch.setattr(sm.ApprovalQueryRepository, "list_tasks_by_approver", todo)
    menus(monkeypatch, ["workstation", "home"])
    return calls


async def test_iam025_disabled_without_scenario_or_apply_mode(monkeypatch):
    menu_apply(monkeypatch, enabled=False)
    assert (await sm.menu_access_request_pending(Ctx())).status == "disabled"
    menu_apply(monkeypatch, mode=False)
    assert (await sm.menu_access_request_pending(Ctx())).status == "disabled"


async def test_iam025_reaches_pending_then_withdraws(monkeypatch):
    calls = menu_apply(monkeypatch)
    ctx = Ctx()
    outcome = await sm.menu_access_request_pending(ctx)
    assert outcome.status == "pass"
    assert calls == [("apply", "knowledge_space"), ("withdraw", 900, BOT_ID)]
    # The cleanup does not withdraw twice and reports the row it cannot delete.
    assert await ctx.cleanup() == [sm.RETAINED_APPROVAL]
    assert calls.count(("withdraw", 900, BOT_ID)) == 1


async def test_iam025_fails_when_the_approver_cannot_see_the_task(monkeypatch):
    calls = menu_apply(monkeypatch, visible=False)
    ctx = Ctx()
    assert (await sm.menu_access_request_pending(ctx)).status == "fail"
    await ctx.cleanup()
    assert ("withdraw", 900, BOT_ID) in calls


async def test_iam025_auto_pass_branch_is_revoked_at_cleanup(monkeypatch):
    calls = menu_apply(monkeypatch, decision="pass")
    ctx = Ctx()
    assert (await sm.menu_access_request_pending(ctx)).status == "pass"
    await ctx.cleanup()
    assert calls[-1] == ("revoke", 900)


async def test_iam025_fails_on_exception_decision(monkeypatch):
    menu_apply(monkeypatch, decision="exception")
    outcome = await sm.menu_access_request_pending(Ctx())
    assert outcome.status == "fail" and "送到审批人" in outcome.reason


# ---- IAM-026 brand asset --------------------------------------------------


def brand(monkeypatch, content_type="image/png", missing=False):
    calls = []

    class Service:
        async def upload_asset(self, file, category):
            calls.append(("upload", file.filename, category, file.content_type))
            return SimpleNamespace(relative_path=f"brand-assets/favicon/abc_{file.filename}", url="u")

        async def delete_asset(self, category, path):
            calls.append(("delete", path))

    class Client:
        def stat_object(self, bucket, name):
            if missing:
                raise FileNotFoundError(name)
            return SimpleNamespace(content_type=content_type)

    async def storage():
        return SimpleNamespace(minio_client_sync=Client())

    monkeypatch.setattr(sm, "BrandService", Service)
    monkeypatch.setattr(sm, "get_minio_storage", storage)
    monkeypatch.setattr(
        sm, "settings", SimpleNamespace(object_storage=SimpleNamespace(minio=SimpleNamespace(public_bucket="pub")))
    )
    return calls


async def test_iam026_uploads_a_prefixed_png_and_deletes_it(monkeypatch):
    calls = brand(monkeypatch)
    ctx = Ctx()
    assert status(await sm.brand_asset_upload(ctx)) == "pass"
    assert calls[0] == ("upload", "selfcheck_20261210000000ab01.png", "favicon", "image/png")
    await ctx.cleanup()
    assert calls[-1] == ("delete", "brand-assets/favicon/abc_selfcheck_20261210000000ab01.png")


async def test_iam026_fails_on_missing_object_or_wrong_type(monkeypatch):
    brand(monkeypatch, missing=True)
    assert (await sm.brand_asset_upload(Ctx())).status == "fail"
    brand(monkeypatch, content_type="application/octet-stream")
    assert (await sm.brand_asset_upload(Ctx())).status == "fail"


# ---- IAM-031 OAuth2 -------------------------------------------------------


def oauth(monkeypatch, sub=str(BOT_ID)):
    calls = []

    class Clients:
        async def create_client(self, body):
            calls.append(("create", body.client_id, body.require_consent))
            return SimpleNamespace(client=SimpleNamespace(client_id=body.client_id), client_secret="sec")

        async def delete_client(self, client_id):
            calls.append(("delete", client_id))

    class Auth:
        async def start_authorization(self, **kw):
            assert kw["code_challenge_method"] == "S256"
            return "req1", None, {}

        async def approve_request_direct(self, *, request_id, user_id, tenant_id):
            assert user_id == BOT_ID
            return "https://selfcheck.invalid/callback?code=c0de&state=s"

        async def exchange_code(self, **kw):
            calls.append(("exchange", kw["origin"], kw["code"]))
            return SimpleNamespace(access_token="at", refresh_token="rt")

        async def userinfo(self, bearer):
            return SimpleNamespace(sub=sub)

        async def revoke_token(self, *, token, client_id, client_secret):
            calls.append(("revoke", token))

    async def build():
        return SimpleNamespace(clients=Clients(), auth=Auth())

    monkeypatch.setattr(sm, "build_oauth2_runtime", build)
    monkeypatch.setattr(
        sm,
        "settings",
        SimpleNamespace(
            dsh=SimpleNamespace(platform_public_url=None),
            open_api=SimpleNamespace(public_base_url="https://ai.example.com/"),
        ),
    )
    return calls


async def test_iam031_code_flow_and_cleanup(monkeypatch):
    calls = oauth(monkeypatch)
    ctx = Ctx()
    assert status(await sm.oauth2_authorization_code(ctx)) == "pass"
    assert calls[0] == ("create", "selfcheck_20261210000000ab01-client", False)
    assert calls[1] == ("exchange", "https://ai.example.com", "c0de")
    await ctx.cleanup()
    assert calls[-2:] == [("revoke", "rt"), ("delete", "selfcheck_20261210000000ab01-client")]


async def test_iam031_fails_on_wrong_subject(monkeypatch):
    oauth(monkeypatch, sub="1")
    assert (await sm.oauth2_authorization_code(Ctx())).status == "fail"


# ---- IAM-032 invite code ----------------------------------------------------


def invite(monkeypatch, enabled=True, remaining=3):
    calls = []

    async def all_config():
        return {"linsight_invitation_code": enabled}

    async def create(login_user, name, num, limit):
        calls.append(("create", name, num, limit))
        return ["CODE1"]

    async def list_codes(keyword, page, page_size):
        return {"items": [{"id": 3, "code": "CODE1", "batch_name": "selfcheck_20261210000000ab01"}]}

    async def bind(login_user, code):
        calls.append(("bind", login_user.user_id, code))

    async def num(login_user):
        return remaining

    async def delete(code_id):
        calls.append(("delete", code_id))

    monkeypatch.setattr(sm, "settings", SimpleNamespace(aget_all_config=all_config))
    svc = sm.InviteCodeService
    monkeypatch.setattr(svc, "create_batch_invite_codes", create)
    monkeypatch.setattr(svc, "list_invite_codes", list_codes)
    monkeypatch.setattr(svc, "bind_invite_code", bind)
    monkeypatch.setattr(svc, "get_invite_code_num", num)
    monkeypatch.setattr(svc, "delete_invite_code", delete)
    return calls


async def test_iam032_states_and_cleanup(monkeypatch):
    invite(monkeypatch, enabled=False)
    assert (await sm.invite_code_bind(Ctx())).status == "disabled"
    calls = invite(monkeypatch)
    ctx = Ctx()
    assert status(await sm.invite_code_bind(ctx)) == "pass"
    assert calls[:2] == [("create", "selfcheck_20261210000000ab01", 1, 3), ("bind", BOT_ID, "CODE1")]
    await ctx.cleanup()
    assert calls[-1] == ("delete", 3)
    invite(monkeypatch, remaining=2)
    assert (await sm.invite_code_bind(Ctx())).status == "fail"


# ---- sweepers ---------------------------------------------------------------


async def test_sweepers_do_nothing_without_a_running_run(monkeypatch):
    async def no_runs():
        return []

    monkeypatch.setattr(sm.SelfcheckRunDao, "alist_running", no_runs)
    assert await sm._sweep_departments() == []
    assert await sm._sweep_groups() == []
    assert await sm._sweep_roles() == []


async def test_department_sweeper_purges_leftovers(monkeypatch):
    depts = Departments(monkeypatch)

    async def running():
        return [SimpleNamespace(id=7, started_by=1)]

    async def run_get(run_id):
        return SimpleNamespace(id=run_id, started_by=1)

    async def get_user(user_id):
        return SimpleNamespace(user_id=user_id, user_name="admin", token_version=1, delete=0)

    async def init_login_user(user_id, user_name, token_version=0, **kw):
        return SimpleNamespace(**vars(ADMIN), token_version=token_version)

    async def leftovers(prefix):
        assert prefix == "selfcheck_"
        return [SimpleNamespace(dept_id="BS@a", status="active"), SimpleNamespace(dept_id="BS@b", status="archived")]

    async def bot_id():
        return BOT_ID

    monkeypatch.setattr(sm.SelfcheckRunDao, "alist_running", running)
    monkeypatch.setattr(sm.SelfcheckRunDao, "aget", run_get)
    monkeypatch.setattr(sm.UserDao, "aget_user", get_user)
    monkeypatch.setattr(sm.UserPayload, "init_login_user", init_login_user)
    monkeypatch.setattr(sm.IamRepository, "departments_named", leftovers)
    monkeypatch.setattr(sm, "bot_user_id", bot_id)
    await sm._sweep_departments()
    assert depts.calls == [
        ("set_admins", []),
        ("remove_member", "BS@a"),
        ("delete", "BS@a"),
        ("purge", "BS@a"),
        ("purge", "BS@b"),
    ]


async def test_approval_sweeper_only_withdraws_pending_bot_requests(monkeypatch):
    calls = []

    async def bot_id():
        return BOT_ID

    async def instances(tenant_id, applicant):
        assert applicant == BOT_ID
        return [SimpleNamespace(id=1, status="pending"), SimpleNamespace(id=2, status="withdrawn")]

    async def withdraw(*, instance_id, operator_user_id, **kw):
        calls.append(instance_id)

    monkeypatch.setattr(sm, "bot_user_id", bot_id)
    monkeypatch.setattr(sm.ApprovalQueryRepository, "list_instances_by_applicant", instances)
    monkeypatch.setattr(sm.ApprovalCenterService, "withdraw_instance", withdraw)
    await sm._sweep_approvals()
    assert calls == [1]


async def test_invite_code_sweeper_matches_the_batch_prefix(monkeypatch):
    deleted = []

    async def list_codes(keyword, page, page_size):
        return {
            "items": [
                {"id": 1, "batch_name": "selfcheck_20261209000000ab01"},
                {"id": 2, "batch_name": "客户批次 selfcheck_ 备注"},
                {"id": 3, "batch_name": "selfcheck_demo"},  # an admin's own batch
            ]
        }

    async def delete(code_id):
        deleted.append(code_id)

    monkeypatch.setattr(sm.InviteCodeService, "list_invite_codes", list_codes)
    monkeypatch.setattr(sm.InviteCodeService, "delete_invite_code", delete)
    await sm._sweep_invite_codes()
    assert deleted == [1]


async def test_brand_asset_sweeper_keeps_files_that_only_share_the_word(monkeypatch):
    deleted = []
    paths = [
        "brand-assets/favicon/abc_selfcheck_20261201000000ab01.png",  # an earlier run's upload
        "brand-assets/favicon/def_selfcheck_demo.png",  # an admin's own file
        "brand-assets/favicon/ghi_logo.png",
    ]

    async def options(self, category):
        return [SimpleNamespace(relative_path=p) for p in paths]

    async def delete(self, category, path):
        deleted.append(path)

    monkeypatch.setattr(sm.BrandService, "list_asset_options", options)
    monkeypatch.setattr(sm.BrandService, "delete_asset", delete)
    await sm._sweep_brand_assets()
    assert deleted == [paths[0]]
