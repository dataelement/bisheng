# Tasks: 审批分支按申请人账号匹配，应用发布可配置免审

**关联规格**: [spec.md](./spec.md) · [design.md](./design.md)
**版本**: v3.2.0-beta1

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-11 用户确认 |
| design.md | ✅ 已评审 | 2026-12-12 用户确认 |
| tasks.md | ✅ 已拆解 | |
| 实现 | ✅ 完成（E2E 部分） | 116 回归：基线 350 失败 → 本分支 338，差异 2 例为 xdist 不稳定（本机两侧同集合）。2026-12-12 已合 beta1（1a9124d965）与 release（PR #2960 / 3d25d1c99d），116 已部署。E2E：AC-04/05/07/08 通过；AC-10/11/12 首轮通过审批侧（approval=executed、无待办），上线因 116 宿主隔离证明瞬时不可用停在「待上线」(16228)；之后 116 负载过高（milvus 反复重启、OpenFGA 超时）未能跑完 AC-14，待环境恢复后重跑 `test/e2e/test_e2e_f004_approval_pass.py` |
| 代码审查 | ✅ PASS_WITH_WARNINGS | `/task-review` PASS_WITH_NOTES；2026-12-12 `/sdd-code-review`：补 AC-13 执行侧测试、design 修订历史；剩 MEDIUM：AC-10 真实上线待 E2E，选人框列出外租户用户时靠 18121 拦截 |

---

## 开发模式

- 按 Wave 组织，同一 Wave 内的任务互不依赖。
- 后端测试放在 `src/backend/test/<module>/`，在 116 上用 `~/.claude/scripts/bisheng-remote-pytest.sh` 跑，一次只跑一个 run，以改动前同一组测试为基线比较差异。
- 设计理由见 design.md，本文不重复。

---

## Tasks

### Wave 1（互不依赖）

- [x] **T001**: 网关支持 `applicant_user` 条件、`defer_dispatch`、免审判据
  **文件**: `approval/domain/services/approval_gate.py`，`approval/domain/schemas/approval_center_schema.py`，`approval/domain/services/approval_registry.py`
  **逻辑**:
  - `_match_first_route()` 加 `applicant_user` 分支（design §2.2）。
  - 模块级 `pass_route_is_unconditional()`（design §3.2）；`_forbids_pass(scenario_code, route)` 改用 `pass_requires_condition` + 该判据。
  - preset `mandatory_approval` → `pass_requires_condition`；`app_publish_request` 置 True；`condition_fields` 仍为空（前端对所有场景固定提供 `applicant_role`、`applicant_user`）。
  - `ApprovalGateRequest.defer_dispatch`；`ApprovalGateResult.outbox_id`、`route_name`，PASS 分支填写；`defer_dispatch=True` 时不投递。
  **测试**: `test/approval/test_applicant_user_route.py`（网关部分）、`test/approval/test_pass_route_condition.py`（网关兜底 + `defer_dispatch` 两种情况）
  **附带**: 管理员异常重试（`approval_exception_service.py`）匹配路由时同样跳过无条件 pass，三处共用一条判据
  **覆盖 AC**: AC-02、AC-03、AC-04、AC-09、AC-15
  **依赖**: 无

- [x] **T002**: 管理端校验
  **文件**: `approval/domain/services/approval_scenario_admin_service.py`，`common/errcode/approval.py`，`src/frontend/packages/locales/src/api_errors/*`
  **逻辑**:
  - `_normalize_match_config()` 校验 `applicant_user` 名单非空且全部 `eligible_ids` 合格，否则 18121。
  - `_assert_route_type_allowed()` 改按合并后的 `route_type` + `match_config` 判断，create/update 两处。
  - 18119 改文案，新增 18121，三语同步。
  **测试**: `test/approval/test_applicant_user_route.py`（管理端部分）、`test/approval/test_pass_route_condition.py`（管理端部分，含 update 只改条件绕过）
  **覆盖 AC**: AC-04、AC-05、AC-07、AC-08、AC-15
  **依赖**: T001（共用判据）

### Wave 2

- [x] **T003**: 应用发布免审延后投递与审计
  **文件**: `approval/application/app_publish.py`，`app_publish/domain/services/publish_approval_service.py`，`app_publish/domain/services/version_service.py`，`app_publish/domain/constants.py`
  **逻辑**: design §4.3～4.4。
  **测试**: `test/app_publish/test_auto_approved_release.py`、`test_publish_approval_service.py::test_submit_asks_the_gate_to_hold_a_pass_outbox`
  **附带**: 审计白名单（`database/models/audit_log.py`、前端 `controllers/API/log.ts`）登记 `app.release.auto_approved`
  **覆盖 AC**: AC-10、AC-11、AC-12、AC-13、AC-14
  **依赖**: T001

- [x] **T004**: 前端
  **文件**: `pages/ApprovalPage/{RouteDialog.tsx,approvalMetadata.ts,useApprovalController.ts}`，`controllers/API/approval.ts`，platform 三语 locale
  **逻辑**: design §2.4、§3.4。
  **测试**: `src/test/approvalRouteGuard.test.tsx` 改写为免审须带条件的 4 个用例；platform 类型检查
  **覆盖 AC**: AC-01、AC-02、AC-04、AC-07
  **依赖**: T001（接口字段）

### Wave 3

- [x] **T005**: 文档与 skill 同步
  **文件**: `features/v3.0.0/release-contract.md`，`features/v3.0.0/055-app-publish-pipeline/spec.md`，`features/v3.2.0-beta1/release-contract.md`，`.claude/skills/approval-module/SKILL.md`
  **逻辑**: design §5。
  **覆盖 AC**: AC-16、AC-17
  **依赖**: T001～T004

- [~] **T006**: 回归与 E2E
  **逻辑**: 116 跑 `test/approval test/app_publish` 对比基线；前端测试；`/e2e-test` 验白名单免审发布与名单外账号仍需审批。
  **依赖**: T005
