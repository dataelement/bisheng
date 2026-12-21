# Tasks: 应用发布按应用免审，审批分支支持多条件

**关联规格**: [spec.md](./spec.md) · [design.md](./design.md)

## 状态

| 步骤 | 状态 | 备注 |
|---|---|---|
| spec.md / design.md | ✅ | 2026-12-18 用户批准方案，并授权后续步骤不再逐项确认 |
| 实现 | ✅ | T001–T004 |
| 合入 `feat/3.2.0-beta1` | ✅ | 2026-12-18 用户授权 |
| 部署、真实环境 E2E | 未做 | 需用户另行授权，步骤见 [e2e-checklist.md](./e2e-checklist.md) |

## 自检影响

- **受影响的验收用例和检查项**：无。`validate.py --affected` 命中 IAM-002、IAM-006、APP-010。三项分别检查异常单积压、场景是否启用且有分支和流程、应用发布是否配置审批人，本次没有改变这些行为、接口或预置数据。
- **新增的检查项**：无。

## Tasks

- [x] **T001** 网关匹配与免审判据
  **文件**: `approval/domain/services/approval_gate.py`、`approval_registry.py`、`approval/domain/schemas/approval_center_schema.py`
  **测试**: `test/approval/test_publish_app_route.py`、`test_pass_route_condition.py`
  **覆盖 AC**: AC-01、AC-03、AC-08、AC-10、AC-12、AC-13、AC-15～AC-18
- [x] **T002** 管理端校验、应用选项接口、18122
  **文件**: `approval/domain/services/approval_scenario_admin_service.py`、`approval/domain/repositories/publish_app_repository.py`、`approval/api/endpoints/approval_admin.py`、`common/errcode/approval.py`、三语错误文案
  **测试**: `test/approval/test_publish_app_route.py`
  **覆盖 AC**: AC-02、AC-04～AC-06、AC-09、AC-12、AC-17
- [x] **T003** 分支弹窗多条件与应用选择
  **文件**: `pages/ApprovalPage/` 下 `RouteDialog.tsx`、`approvalMetadata.ts`、`components/RouteConditionRow.tsx`、`components/PublishAppPicker.tsx`，`controllers/API/approval.ts`，三语文案
  **测试**: `src/test/approvalRouteGuard.test.tsx`
  **覆盖 AC**: AC-01、AC-02、AC-05、AC-07、AC-09、AC-11、AC-12、AC-16
- [x] **T004** 契约与审批模块文档同步

AC-14 的上线流程和审计未改，沿用 F004 的 `test/app_publish/test_auto_approved_release.py`，并在真实环境 E2E 中复验。

## 验证记录

2026-12-18，基线为 `b4b9855d0b`。

| 检查 | 结果 |
|---|---|
| 后端定向测试（3 个文件，本机） | 71 项通过 |
| 116 单 worker 回归 `test/approval test/app_publish` | 基线 947 通过 / 322 失败；本次 982 通过 / 322 失败，失败集合一致 |
| 前端审批相关 6 个测试文件 | 39 项通过 / 6 项失败；基线同样失败这 6 项（`approvalPage.test.tsx`，另有 1 个未处理异常） |
| ESLint、Ruff、arch-guard、check-i18n、部署自检清单校验 | 通过 |
| tsc-strict | 1 个报错（`file-viewers` 找不到 `lucide-react`），基线相同 |
| 弹窗目检 | 单条件、两条件、不可保存三种状态的静态截图；应用搜索使用失败态，未连接真实接口 |

116 使用 4 worker 时，`test_notification_table_acceptance.py` 多出 3 项失败。该文件依赖其它测试先初始化数据库引擎，单独运行时两个版本都有 8 项失败，与本次改动无关。

`/sdd-code-review --base origin/feat/3.2.0-beta1`（2026-12-18，由实现者执行）：**PASS_WITH_WARNINGS**。

- 已修：组合子条件的 `field` 不是字符串时抛异常，现按不命中处理；design 补充「何时重新考虑」和对外契约。两项修改在 116 回归之后，已用定向测试复验。
- 遗留（MEDIUM）：真实环境 E2E 未执行；应用选择器未连接真实接口做过界面验证。
