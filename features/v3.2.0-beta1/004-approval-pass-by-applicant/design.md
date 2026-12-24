# Design: 审批分支按申请人账号匹配，应用发布可配置免审

> 对应 [spec.md](spec.md)。本文只写 How。路径相对 `src/backend/bisheng/`（前端路径相对 `src/frontend/platform/src/`）。

## 1. 结论

改动分三块，互相独立，可以按顺序落地：

| 块 | 改什么 | 对应 AC |
|---|---|---|
| D1 申请人账号条件 | 网关匹配 + 管理端校验 + 前端选人 | AC-01～06 |
| D2 免审须带条件 | preset 字段替换、18119 改义、网关兜底同判据、前端放开选项 | AC-07～09、AC-15 |
| D3 应用发布免审延后投递 | 网关可选不投递 + 发布流程写完版本后再投递 + 审计 | AC-10～14 |

无新表、无 schema 变更、无数据迁移（AC-16）。`match_config` 是 JSON 列，新格式直接写入。

---

## 2. D1 申请人账号条件

### 2.1 配置格式

```json
{"field": "applicant_user", "user_ids": [701, 702], "user_names": ["张三", "李四"]}
```

`user_names` 只用于前端展示，网关不读。格式与节点 `direct_user` 来源一致。旧格式 `{"field", "value"}` 不变。

### 2.2 网关匹配

`approval/domain/services/approval_gate.py::_match_first_route()` 在 `applicant_role` 分支之前加：

```python
if field == "applicant_user":
    ids = {int(v) for v in match_config.get("user_ids") or [] if str(v).isdigit()}
    if req.applicant_user_id in ids:
        return route
    continue
```

空名单自然不命中（AC-04）。必须显式 `continue`，否则会落到下面的「payload 字段等值」分支。

### 2.3 管理端校验

`approval_scenario_admin_service.py` 新增 `_normalize_match_config(tenant_id, match_config)`，在 `create_route` 和 `update_route` 写入前调用：

- `field == "applicant_user"`：`user_ids` 去重后不能为空；用 `approval/domain/repositories/app_candidate_repository.py::AppCandidateRepository.eligible_ids(tenant_id, user_ids)` 校验，返回集合必须等于输入集合（有效用户 + 唯一有效主属租户等于当前租户）。任一不满足报 `ApprovalRouteConditionInvalidError`（新错误码 **18121**，文案「申请人账号条件需要选择当前租户的有效用户」）。
- 其它字段原样保存。

`eligible_ids` 是应用发布候选校验已经在用的查询，口径（停用、多主属、外租户都排除）与「当前租户的有效用户」一致，不新写查询。

### 2.4 前端

- `pages/ApprovalPage/approvalMetadata.ts`：`CONDITION_FIELD_META` 加 `applicant_user`（无枚举值）；`conditionLabel()` 的入参类型加 `user_names`，`applicant_user` 时显示前 3 个名字，多于 3 个追加「等 N 人」。
- `pages/ApprovalPage/useApprovalController.ts`：`ALWAYS_INCLUDED` 改为 `["applicant_role", "applicant_user"]`。
- `pages/ApprovalPage/RouteDialog.tsx`：`condField === "applicant_user"` 时显示已选人数和「选择用户」按钮，点开 `components/ApproverUserPicker`（不传 `exceptionId`，走普通用户搜索，与节点选人相同）。名单为空时沿用 `conditionValueWarning` 提示并禁用保存。`onConfirm` 输出 `{field, user_ids, user_names}`。
- `controllers/API/approval.ts`：`match_config` 类型加 `user_ids?: number[]; user_names?: string[]`。

---

## 3. D2 免审须带条件

### 3.1 preset 字段

`approval/domain/schemas/approval_center_schema.py::ApprovalScenarioPreset`：删除 `mandatory_approval`，新增

```python
#: Require an applicant list or an eligible applicant identity for auto-approval.
pass_requires_condition: bool = False
```

`approval_registry.py` 里 `app_publish_request` 改为 `pass_requires_condition=True`。`list_presets` 响应随之返回新字段；前端只有 `useApprovalController.ts` 一处读旧字段，同步改掉，不保留兼容字段（前后端同版本发布）。

### 3.2 统一判据

管理端、网关和异常重试共用 `approval_gate.py` 的判据。`regular_user` 是每个人都有的身份，`role_2` 是内置普通用户角色（`database.constants.DefaultRole`）。前者匹配所有人，后者只匹配持有该角色的人；两者都不能作为应用发布免审条件。判断基于稳定的角色 ID，不依赖可改名、可翻译的显示名。正常审批分支和其它场景不改变匹配逻辑。

`pass_route_is_unconditional()` 判断分支是否缺少合规的申请人条件。只接受两类条件：

| 条件 | 允许值 |
|---|---|
| `applicant_user` | 非空账号名单。管理端另按 §2.3 校验账号资格，名单错误报 18121。 |
| `applicant_role` | `admin`、`tenant_admin`、`dept_admin`，或 `role_` 加正整数 ID（排除 `DefaultRole`）。是否持有角色仍由网关按实际标签判断。 |

空身份、未知身份及业务字段均不符合要求。即使业务字段能匹配申请快照，也不能用它决定应用发布免审。

- 管理端 `_assert_route_type_allowed(scenario_id, route_type, match_config)`：`route_type == "pass"` 且 preset `pass_requires_condition` 且 `pass_route_is_unconditional(...)` → 18119。`update_route` 要用合并后的值判断（payload 里没传的字段取库里原值），否则「先改条件为空、类型不动」能绕过。
- 网关 `_forbids_pass(scenario_code, route)`：同一判据；命中则按 `route_missing` 处理（AC-09），保留现有 warning 日志。
- 管理员异常重试（`approval_exception_service.py` 重新匹配路由处）：使用带默认 preset 的网关，命中不符合申请人条件的 pass 时按「无可用分支」答 18113。三处共用一条判据。

### 3.3 错误码文案

`common/errcode/approval.py`：`ApprovalScenarioForbidsPassRouteError.Msg` 改为「该审批场景的免审分支必须指定申请人账号或身份」。三语文案在 `src/frontend/packages/locales/src/api_errors/` 同步改 18119、新增 18121。

### 3.4 前端

- `useApprovalController.ts`：`allowPassRoute` 恒为 true；新增 `passRequiresCondition` 读 preset 新字段，传给 `RouteDialog`。
- `RouteDialog.tsx`：`passRequiresCondition && type === "pass"` 时按 §3.2 判断。条件不合规就禁用保存，并显示 `routeTypePassNeedsCondition` 提示。固定身份复用 `FIXED_ROLE_VALUES`，内置普通用户按 ID 排除。

---

## 4. D3 应用发布免审延后投递

### 4.1 问题

网关 PASS 分支在 `request_or_pass()` 内立刻 `_dispatch_outbox_task()`。应用发布的调用方 `app_publish/domain/services/version_service.py::record_version()` 是两阶段：先 gate，再 INSERT 版本并回填 `deployment.approval_instance_id`。上线前校验 `app_publish/domain/services/release_tenancy_service.py::qualify_approved_release()` 要求版本行和 `approval_instance_id` 都已存在。worker 抢在第二阶段提交之前执行，就会落 `execute_failed`。

### 4.2 网关：可选延后投递

- `ApprovalGateRequest` 加 `defer_dispatch: bool = False`。
- `ApprovalGateResult` 加 `outbox_id: int | None = None`，PASS 分支始终填。
- PASS 分支：`defer_dispatch` 为 True 时不调 `_dispatch_outbox_task`，其余（建实例、建 outbox、`approval.route.pass` 审计）不变。

### 4.3 审批模块公共入口

`approval/application/app_publish.py`（已是应用发布专用的审批端口文件）新增：

```python
def dispatch_approved_outbox(outbox_id: int) -> None:
    ApprovalCenterService._dispatch_outbox(outbox_id)
```

投递失败抛异常，不吞：调用方会记日志并保留 pending outbox，按现有运维口径重投原 outbox（approval-module skill §6）。

### 4.4 发布流程

- `app_publish/domain/services/publish_approval_service.py::submit()`：构造 `ApprovalGateRequest` 时传 `defer_dispatch=True`。
- `version_service.py::record_version()`：第二阶段提交（`aadvance_stage` commit）之后，若 `decision == PASS`：
  1. 写发布审计 `AppReleaseAuditAction.AUTO_APPROVED = "app.release.auto_approved"`，metadata `{approval_instance_id, route_name}`（AC-12）。route 名从网关结果取：`ApprovalGateResult` 再加 `route_name: str | None`，仅 PASS 填。
  2. 经 `ApprovalPort.dispatch(outbox_id)` 投递：`version_service` 不直接导入审批模块（模块文档的既有约定），由 `publish_approval_service.dispatch()` 转调 `dispatch_approved_outbox`。失败时 `logger.exception` 后继续返回版本（版本和审批单都已一致落库，只差投递；不能因此回滚）。
  - 现有的 `APPROVAL_CREATED` 审计在 PASS 时不写，改写 `AUTO_APPROVED`，避免审计里出现「已创建审批」但没有待办。
- 第二阶段失败（AC-13）：沿用现有 `approval.cancel()` → `cancel_instance_by_business()`。该函数接受 APPROVED 实例并置 CANCELLED；outbox 未投递，且 `claim_outbox` 只认领 approved 实例，即使被运维误投也不会执行。测试覆盖这一点。
- 新审计动作 `app.release.auto_approved` 同时登记到审计白名单：后端 `database/models/audit_log.py`、前端 `controllers/API/log.ts`，否则审计页查不到。
- `deployment.status` 在 PASS 时仍先置 `WAITING_APPROVAL`，随后由 `bring_online` 推进，与审批通过后的路径一致，不另加状态。

### 4.5 通知

免审不发「审批通过」站内信（网关 PASS 路径本来就不发）。owner 收到的是上线结果通知（上线成功 / 待上线），由 `bring_online` 现有逻辑发出，AC-10 的三种结果不变。

---

## 5. 文档与契约同步

- `features/v3.0.0/release-contract.md` INV-34：标注「2026-12-11 由 v3.2.0-beta1 F004 修订」，改写为「发布默认经审批；免审分支必须指定申请人账号或身份（不含普通用户），不存在无条件免审」。
- `features/v3.0.0/055-app-publish-pipeline/spec.md` AC-23 加修订注。
- `features/v3.2.0-beta1/release-contract.md`：变更历史登记 F004；表 3 加 F004；模块编码不新增（沿用 181）。
- `.claude/skills/approval-module/SKILL.md`：§2「必审场景」段、§4.4、§7 18119/18121、§10 条件格式、§12 测试文件名。

---

## 6. 测试

| 文件 | 覆盖 |
|---|---|
| `test/approval/test_applicant_user_route.py`（新） | 名单命中 / 不命中 / 空名单不命中且不当 catch-all；管理端空名单、外租户用户报 18121；三场景配 `applicant_user` 均可保存 |
| `test/approval/test_pass_route_condition.py` | 应用发布拒绝无条件、`regular_user`、`role_2`、空身份、非法角色格式和非申请人字段；更新覆盖只改条件和只改分支类型。账号、三种管理员和 `role_20` 可保存。验证网关异常、通知与重试，以及菜单权限免审不变。 |
| `test/approval/test_decision_security.py`（补） | 已通过但尚未投递的审批单被取消后，outbox 不再执行（AC-13 的执行侧） |
| `test/app_publish/test_auto_approved_release.py`（新） | `record_version` 提交后才投递、写 `auto_approved` 审计、不写 `approval_created`；第二阶段失败 → 调用取消、不投递（取消后 outbox 不再被认领，沿用既有 `claim_outbox` 只认领 approved 实例的测试）；投递失败不回滚版本 |
| `test/approval/test_pass_route_condition.py`（同上文件） | `defer_dispatch=True` 不投递并带回 `outbox_id`/`route_name`；`defer_dispatch=False` 时 PASS 仍立即投递（其它场景不变） |
| `test/app_publish/test_publish_approval_service.py`（补） | `submit` 传 `defer_dispatch=True` |
| 前端 `src/test/approvalRouteGuard.test.tsx`（改写，原「必审」用例） | 实际选择内置角色、编辑旧值和无条件免审均禁用保存；账号名单 pass 输出 `{field, user_ids, user_names}`；其它场景无条件 pass 可保存 |

运行：后端在 116 用 `~/.claude/scripts/bisheng-remote-pytest.sh` 跑 `test/approval test/app_publish`，先取改动前基线再对比。E2E 用 `/e2e-test`，在 test 116 以非 admin 负责人账号验证白名单免审发布与名单外账号仍需审批。

## 7. 风险

- **普通用户有两个不同的值。** 只检查通用身份 `regular_user`，会遗漏下拉框中的内置角色 `role_2`。`RouteDialog` 和 `approval_gate.py` 按 §3.2 判断免审资格；不要改动所有申请人的角色标签。
- **白名单扩大了无人审批的发布面。** 由 18119「须带条件」+ 审计 `auto_approved` 控制；是否收紧由管理员配置决定（用户已拍板）。
- **延后投递引入「审批已通过但 outbox 未投递」的窗口。** 该窗口只在进程于第二阶段提交与投递之间崩溃时残留，表现为 pending outbox，按现有运维重投口径处理，与其它场景投递失败的处理一致。

---

## 修订历史

| 日期 | 改动 | 原因 |
|---|---|---|
| 2026-12-11 | 初稿 | F004 立项 |
| 2026-12-12 | 补：异常重试共用免审判据、投递经 ApprovalPort.dispatch、审计白名单、测试文件实际落点 | 实现与 /task-review |
| 2026-12-14 | 只接受申请人名单、管理员身份或非默认系统角色 | 116 的下拉框返回 `role_2` 而非 `regular_user`。隔离接口复验还发现空身份可保存。非申请人字段即使命中快照也不符合 AC-08/09。 |
