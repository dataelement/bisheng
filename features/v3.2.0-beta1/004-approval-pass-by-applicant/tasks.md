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
| 原版 | 已部署到 116 | 2026-12-12 已合 beta1（1a9124d965）与 release（PR #2960 / 3d25d1c99d）。12 月 13 日发布 E2E 通过；后续浏览器验收发现内置普通用户免审漏检。 |
| AC-08/09 修复 | 定向验收通过，未部署 | 2026-12-14 修复版 Platform 对接 116，后端使用隔离测试环境。见 [T007 验收清单](./e2e-checklist.md)。 |
| 原版代码审查 | ✅ PASS_WITH_WARNINGS | `/task-review` PASS_WITH_NOTES；2026-12-12 `/sdd-code-review`：补 AC-13 执行侧测试、design 修订历史。AC-10 真实上线已验证；选人框若列出外租户用户，后端以 18121 拦截。 |
| T007 修复审查 | PASS_WITH_WARNINGS | 2026-12-14：管理端新增与局部更新、网关、异常重试使用同一免审判据。未发现新增阻断项。单 worker 回归无新增失败；既有测试和静态检查问题见 T007。 |

---

## 自检影响

- **受影响的验收用例和检查项**：无。T007 只收紧应用发布免审条件，不改预置场景、审批人配置、异常查询或正常发布流程。`validate.py --affected` 未命中，已复核 IAM-002、IAM-006、APP-010、APP-030。
- **新增的检查项**：无。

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
  **测试**: `src/test/approvalRouteGuard.test.tsx` 验证账号、真实角色选项及旧条件回显；platform 类型检查
  **覆盖 AC**: AC-01、AC-02、AC-04、AC-07、AC-08、AC-15
  **依赖**: T001（接口字段）

### Wave 3

- [x] **T005**: 文档与 skill 同步
  **文件**: `features/v3.0.0/release-contract.md`，`features/v3.0.0/055-app-publish-pipeline/spec.md`，`features/v3.2.0-beta1/release-contract.md`，`.claude/skills/approval-module/SKILL.md`
  **逻辑**: design §5。
  **覆盖 AC**: AC-16、AC-17
  **依赖**: T001～T004

- [x] **T006**: 回归与 API E2E
  **逻辑**: 116 跑 `test/approval test/app_publish` 对比基线；前端测试；`/e2e-test` 验白名单免审发布与名单外账号仍需审批。
  **依赖**: T005
  - 2026-12-12：116 回归基线 350 例失败，功能分支 338 例失败。仅功能分支失败的 2 例所在文件在本机复跑时，两侧失败集合相同，远程差异原因未确定。首次免审发布停在待上线（16228，宿主隔离状态不可用）。
  - 2026-12-13：本机运行 `test/e2e/test_e2e_f004_approval_pass.py` 访问 116，1 passed（184.55 秒）。AC-04/05/07/08：空名单、无效账号、无条件免审、`regular_user` 身份免审及编辑清空条件均被拒。AC-10/11：实例 521 无待办，outbox 成功，应用已上线。AC-14：实例 522 生成 10 条待办，不含申请人。撤回后无待办，测试应用、免审分支和服务账号均已清理。
  - AC-12：`/audit` 不返回原始元数据。E2E 按应用和版本精确匹配唯一的 `app.release.auto_approved` 记录；另用只读查询确认该记录包含实例 521 和分支 `e2e-f004-whitelist`，并保留 `approval.route.pass` 记录。

- [x] **T007**: 修复应用发布免审条件并复验（[逐项记录](./e2e-checklist.md)）
  **依赖**: T001、T002、T004、T006
  **覆盖 AC**: AC-01、AC-02、AC-04、AC-07、AC-08、AC-09、AC-15
  **文件**: `approval_gate.py`、`approval_center_schema.py`（注释）、`RouteDialog.tsx`、`test_pass_route_condition.py`、`approvalRouteGuard.test.tsx`、`test_e2e_f004_approval_pass.py`、`design.md`、`e2e-checklist.md`、`approval-module`。
  - 初验：116 的内置「普通用户」为 `role_2`，T006 只覆盖 `regular_user`。旧版页面、管理服务和网关均漏检。隔离 API 另复现了空身份可保存。
  - 修复：按 design §3.2 只接受合规的申请人条件。管理端、网关和异常重试复用同一规则。不改变角色匹配、普通审批流程或其它场景的免审资格。发布 E2E 改为核对整个实例的任务、对应版本的免审审计及名单外真实待办。
  - 2026-12-14：本机修复版 Platform 连接 116，完成两轮浏览器复验。普通用户在新增和编辑时均禁止保存；账号搜索、跨搜索多选、单人保存、停用后的四人摘要与刷新回显通过。已删除分支 107、108，两个场景的完整配置未变。
  - 本机与 116 独立容器的后端定向测试各 44 项通过。另用隔离 FastAPI + SQLite 验证新增和局部编辑返回 18119、拒绝后不落库、普通账号无管理权限、三个其它场景仍接受免审。未对 116 在线服务提交普通用户免审。
  - 116 双模块回归（4 worker）：基线 880 通过、319 失败；修复版 891 通过、322 失败。差异 3 项均在 `test_f114_preview_lifecycle.py`。本机未改动基线仅按顺序运行 `test_managed_tenant_labels.py` 和该预览文件，即复现这 3 项及另 1 项已有失败（`ctx_tid=1`、预览数据租户 3）。两侧同序组合均失败这 4 项。修复版只组合 F004 与预览文件则 49 项通过。
  - 116 双模块回归（单 worker，先基线后修复版）：基线 877 通过、322 失败；修复版 891 通过、322 失败。逐项对比，失败集合完全一致，均含上述 4 项预览测试。新增 14 项全部通过，两次均无 worker 崩溃。
  - 前端定向 15 项通过（含免审用例 8 项），改动文件 ESLint 和 `check-i18n` 通过。同一基线 `08336ead62` 与修复版的旧组合测试各有 6 项找不到「审批管理」文本，页面现通过页头 `aria-label` 提供标题。全量 lint 的 LogPage 两处报错、typecheck 的 `knowledgeModelRerank.test.tsx:26` 和后端 schema 的 Ruff UP042 均在基线复现。
