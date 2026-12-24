# F010 托管应用分享任务

v3.2.0-beta2 · [需求](spec.md) · [设计](design.md) · [QA 参考](test-cases.md)

## 状态

| 步骤 | 状态 | 备注 |
|---|---|---|
| spec.md | ✅ 已评审 | 2026-12-21 用户确认 |
| design.md | ✅ 已评审 | 2026-12-21 用户确认 |
| test-cases.md | ✅ 已生成 | 20 条，八列与 11 项验收标准映射已检查 |
| tasks.md | ✅ 已拆解 | 2026-12-21 评审通过 |
| 实现 | 8 / 9 | AC-08 已修复并通过本机浏览器回归；T007 的完整隔离部署验收待执行，见 [E2E](e2e-checklist.md)。 |

## 自检影响

- 无需增加写操作或新检查项。IAM-021 检查目录及系统判定，APP-023 验证工作流和助手，APP-031 走原正式入口；这些行为不变。升级范围单独由只读 `verify` 核对，不能用管理员有按钮替代。`--affected` 命中 APP-017、APP-020、APP-021、APP-023、WS-024、WS-033。前三项仅同文件，后三项继续使用默认参数、既有列表或对话入口，检查口径不变。

- beta2 将广场入口从 `BishengApps.tsx` 移到 `components/AppCenterIntro.tsx`。同步 `src/frontend/selfcheck-testids.json` 的 E2E-073 文件路径，保留 `apps-explore-link` 和空状态入口的断言。

## Tasks

路径相对 `src/backend/`，客户端相对 `src/frontend/client/src/`。无新增表、错误码、Worker 或 Platform 页面。已有测试夹具直接复用。

### Wave 1：独立测试先行

- [x] **T001 后端权限测试**：`test/permission/test_hosted_app_share_upgrade.py`、`test/app_runtime/test_app_permission_registration.py`、`test/permission/test_knowledge_edit_scope_upgrade.py`、`test/permission/test_knowledge_edit_scope_cli_runtime.py`。复用 `test_knowledge_edit_scope_upgrade.py` 的 `setup_catalog` 和模型求值器，构造仅缺 app 分享范围的旧目录。验证新装、标准与自定义权限、跨租户、停用、摘要、幂等、恢复及规模成本。覆盖 AC: AC-01, AC-02, AC-03, AC-04。依赖: 无。
- [x] **T002 后端卡片与接口测试**：`test/workflow/test_workflow_action_map.py`、`test/app_runtime/test_square_scan_page.py`、`test/app_runtime/test_f114_action_authorization.py`、`test/workflow/test_square_hosted_app_e2e.py`、`test/workstation/test_f040_workbench_cursor.py`。验证默认查可见、显式按页查分享、最近使用、同 ID 不串权、停用和异常、真实端点拒绝、管理资格不变。覆盖 AC: AC-02, AC-04, AC-05, AC-06, AC-11。依赖: 无。
- [x] **T003 Client 测试**：`pages/apps/` 下卡片、`hooks/useLazyAppSharePermission`、`appUtils`、`explore` 和 `hooks/useAppCenter` 的 Jest 用例。模拟权限、触屏、关闭权限或查权失败和剪贴板；验证链接、事件与最近使用记录不变。覆盖 AC: AC-05, AC-06, AC-07, AC-11。依赖: 无。

### Wave 2：实现

- [x] **T004 权限目录与升级**：`bisheng/permission/domain/services/catalog_policy.py`、`bisheng/core/openfga/authorization_model_f048.py` 两份范围同步。复用 `bisheng/permission/application/knowledge_edit_scope_upgrade.py` 与 `scripts/upgrade_knowledge_edit_scopes.py`，新增 `scripts/upgrade_hosted_app_share.py` 固定增量及独立幂等前缀。补 `scripts/README.md`、本目录 `upgrade.md` 的发布、恢复、回退要求。跑 T001 与旧命令回归。依赖: T001。
- [x] **T005 后端 API 与服务**：`bisheng/api/services/workflow.py` 的 `aenrich_apps_can_share` 隔离类型与可选查权异常；在 `bisheng/api/v1/chat.py` 和 `bisheng/workstation/api/endpoints/apps.py` 的游标接口按 `include_hosted_can_share` 补当页托管应用的 `can_share`，保留旧默认值及最近使用。跑 T002；依赖: T002，联调需 T004 的 `app + share` 范围。
- [x] **T006 Client 实现**：`api/{apps,permission}.ts`、`pages/apps/{explore.tsx,BishengApps.tsx,appUtils.ts,components/AgentCard.tsx,hooks/useLazyAppSharePermission.ts,hooks/useAppCenter.ts}`。按设计 §4.2 接入可选参数、桌面查权与正式链接。回归 T003、lint、typecheck，复核自检影响。依赖: T003，联调需 T004、T005。

### Wave 3：验收

- [ ] **T007 集成与端到端测试**：新增 `test/permission/test_hosted_app_share_upgrade_integration.py`，复测 `test/workflow/test_square_hosted_app_e2e.py`、`test/app_runtime/test_entry_authz_service.py`、`src/app-proxy/tests/{test_login_handoff,test_authz_and_fallback}.py`，按 `/e2e-test` 记录 `e2e-checklist.md`。依设计 §7 用隔离账号在 `/workspace/square?type=apps` 和 `/workspace/apps` 复制链接，验证非管理员授权、错误、登录回跳、下线和撤权，复核自检、架构和差异。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11。依赖: T004, T005, T006。

### Wave 4：修复登录回跳（2026-12-21 用户确认）

- [x] **T008 登录回跳回归**：`src/app-proxy/tests/test_login_handoff.py`。验证默认落地、旧 `/admin` 配置、带前缀路径、查询与片段、存储隔离和同源边界，保留非导航分流。覆盖 AC: AC-08, AC-09。依赖: T005, T006。
- [x] **T009 代理交接页修复**：`src/app-proxy/app_proxy/{config,login_handoff}.py`。按设计 D5 对接平台登录协议。复测代理、客户端与平台回跳契约，并重新验证 T007。依赖: T008。

## 实际偏差记录

- T001/T004：复用旧 CLI 与 SQL 夹具；仅勾选 `share` 的标准模型会改变派生字段，见设计 §5。
- T002/T007：空历史用例补齐 `UserLinkDao` 桩；旧 JWT 用例在夹具中显式启用兼容模式，另测切换后拒绝旧 JWT 及当前平台会话。生产鉴权不变。
- T007：在隔离 Chromium、ASGI、SQLite 上验证，浏览器联调的授权和上游用替身。另用 SQL 目录与模型求值器联调真实单查和批查。未使用共享站点，验收记录见 [E2E](e2e-checklist.md)。
- T008/T009：用户确认修复原方案之外的应用代理登录回跳。同步设计 D5、§5、§6.2 和 `upgrade.md`，复用现有平台协议，不修改鉴权。

## 初次本机审查与验证（2026-12-21，迁入 beta2 前）

L1：T001–T006 文件范围、测试配对与依赖通过。T005 复用了端点和服务层；两个端点原有的 `database/models` 导入仍触发 RULE-3 WARNING，未增加这类依赖。T008、T009 的文件范围、配对和依赖通过。T007 的本机联调已通过，尚未完成完整部署验收。

| 范围 | 结果 |
|---|---|
| 客户端 | Jest 36 套 306 项、lint 通过。默认 typecheck 在共享 file-viewers 缺少 `lucide-react` 解析路径；从 `src/frontend` 指定 `pnpm --filter bishengchat typecheck --typeRoots "$PWD/client/node_modules/@types,$PWD/client/node_modules"` 后 2117 个文件通过。未更改依赖。 |
| 后端 | 同进程串行运行新旧升级器、目录关键契约、卡片、分页、租户、管理及入口：345 通过，需真实中间件的 7 项与站点 E2E 9 项跳过。 |
| 登录回跳 | app-proxy 全量 295 项、Platform 27 项、共享 API 客户端 12 项、工作台 8 项通过。Chromium 在同源和模拟外部 SSO 两条路径均回到原入口。 |
| 升级规模 | 26 项 F010 目录用例含 14 项规模与恢复验证。SQLite 中应用授权由 120 增至 240 时，`apply` SQL 由 290 增至 302，事务由 33 增至 45，模拟 OpenFGA 读写保持 32 / 4。只读 `verify` 及无变化路径未扫描授权。 |
| 扩展回归 | `test/permission/test_f048_schema_contract.py:265` 禁止 MySQL DDL 含 `JSON`，已有 `visibility_only_resource_types` 编译为 `JSON`。在未改动基线 `0e1784a8da` 单独复现；未改表或削弱断言。 |
| 检查 | 定向 Ruff 和格式、`git diff --check` 通过。架构守卫未报 VIOLATION。部署清单 246 项校验通过，无需改检查口径。 |

## beta2 复验（2026-12-22）

| 范围 | 结果 |
|---|---|
| 分享与回跳 | Client 定向 11 套 121 项、app-proxy 全量 289 项、共享 API 客户端 12 项通过。Chromium 在新版广场、最近使用、同源登录和模拟外部 SSO 验证通过。 |
| 后端 | 权限、升级、接口、租户、管理、入口等同进程 381 项通过。需真实中间件和站点的 16 项跳过。 |
| 检查 | Client lint、定向 Ruff 与格式、245 项部署清单校验通过。E2E-073 路径修正后，前端 228 项、后端 `test_ui_round1.py` 44 项通过。架构守卫只有上述两处存量 WARNING。 |
| 扩展回归 | 以下三项在相同依赖、未修改的 beta2 基线均复现。Platform 登录相关 26 项通过，`userAuthStartup.test.tsx:47` 仍断言不存在 `role=status`。Client 扩展回归 229 项通过，`ChatFile.test.tsx` 加载 `react-markdown` 时遇到 `Unexpected token 'export'`。本机 `bisheng-icons` 为 0.2.37，低于锁定的 0.2.41，导致默认头像和类型标签报 8 处 TS2339；未改共享依赖。 |

### L2 复审：PASS_WITH_WARNINGS

发版基线 `feat/3.2.0-beta2@4397966092`，范围为 F010 托管应用分享及代理回跳修复。beta2 广场使用类型筛选；列表切换保留卡片，按请求序号隔离授权结果，见设计 §4.2。

| 维度 | High | Medium | Low | 结论 |
|---|---:|---:|---:|---|
| 边界条件 | 0 | 0 | 0 | PASS |
| 权限与认证 | 0 | 0 | 0 | PASS |
| 并发安全 | 0 | 0 | 0 | PASS |
| 信息泄漏 | 0 | 0 | 0 | PASS |
| 测试覆盖 | 0 | 1 | 0 | 真实站点待验证 |
| 代码风格 | 0 | 0 | 0 | PASS |
| 文档同步 | 0 | 0 | 0 | PASS |

- **已解决，AC-08**：`src/app-proxy/app_proxy/login_handoff.py::render_login_handoff` 已对接平台的登录落地页和 `return_to`，不再跨标签页写入返回目标。回跳后由应用入口按当前身份重新判定。
- **Medium**：尚无获授权的完整隔离部署；发布之前需要按 [清单](e2e-checklist.md) 验收权限管理界面、存量真实数据库、OpenFGA 及真实登录回跳。
