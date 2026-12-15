# Tasks: 插件和工作台 —— 管理后台位置调整与菜单权限（F002）

## 状态

- 分支：`feat/3.1.0-002-plugin-workbench-admin`（基于 `origin/feat/3.1.0` ae9583cb8d，2026-11-26）
- 进度：代码与测试已完成，等真实环境走查与 PR。

## 开发模式

轻量 SDD：方案 v1.4 已由 Callum 与同事评审通过，spec / design 为其摘录；按 tasks 分波实现，测试与干净基线对比。

## Tasks

### 基础设施（无测试配对）

- [x] T01 建 worktree 与分支；SDD 文档 4 份；`release-contract.md` 登记领域对象。

### 后端 Domain Service（Test-First 配对）

- [x] T02 `WebMenuResource` 新增 `PLUGIN_WORKBENCH` / `PLUGIN_WORKBENCH_CLOUD`。覆盖 AC: AC-04, AC-10
- [x] T03 `auth.py`：两清单加键、`_ROLE_UI_CHILD_DEPENDENTS` 剔除孤儿子项、租户管理员补两键、新增 `effective_web_menu_contains`。覆盖 AC: AC-10
- [x] T04 `UserMenuAccessService._PARENT_DEPENDENCIES` 加两键（测试 `test_plugin_workbench_menu_keys_expand_to_admin_and_parent`）。覆盖 AC: AC-11

### 后端 API 层（Test-First 配对）

- [x] T05 `dsh_market/api/auth.py`：`MarketActor.admin`、`market_admin` 放开菜单持有者、新增 `market_tenant_admin`（测试 `test_admin_scope_opens_to_plugin_workbench_menu_holders_without_policy_rights`）。覆盖 AC: AC-06, AC-07, AC-08
- [x] T06 `endpoints.py`：安装设置两接口改用 `market_tenant_admin`；`/admin/context` 返回 `install_policy_editable`（测试 `test_install_policy_and_context_expose_admin_only_editing`）。覆盖 AC: AC-08, AC-09

### 前端 Platform（手动验证）

- [x] T07 `roleMenuSelection.ts` / `Roles.tsx`：新菜单项与子开关（测试 `roleMenuSelection.test.ts`）。覆盖 AC: AC-04
- [x] T08 `routes/index.tsx`：`/build/plugins`、重定向、子租户管理员权限、着陆页（测试 `resolveRoutePermissions.test.ts`）。覆盖 AC: AC-02, AC-05
- [x] T09 `HeaderMenu.tsx` / `MainLayout.tsx` / `userContext.tsx` / `approvalMetadata.ts`：页签、侧栏入口、403 映射、可申请菜单（测试 `headerMenuChildAdmin.test.tsx`）。覆盖 AC: AC-01, AC-05, AC-11
- [x] T10 `DshPage`：去掉企业插件分区，`?tab=plugins` 重定向（测试 `dshPageNavigation.test.tsx`）。覆盖 AC: AC-01, AC-02
- [x] T11 `PluginMarketPage` / `WorkbenchMarketSection` / `InstallPolicySettings` / `permissions.ts` / `PluginWorkbenchPage`：门禁换成菜单判断，安装设置按页拆分并只对管理员显示（测试 `PluginMarketPage.test.tsx`）。覆盖 AC: AC-06–AC-09
- [x] T12 三语文案：新菜单名、「工作台」→「前台」约 20 条、插件市场提示。覆盖 AC: AC-03
- [x] T13 真实环境走查（本机 `feat/3.1.0` 环境，2026-11-26 20:30）：TC-01、TC-03、TC-04、TC-05、TC-06、TC-08 通过；TC-02 只核对了「构建 → 前台」页签和角色编辑文案；TC-07 只验证了 pending-check 接口接受新菜单键，未走审批流 UI。116 未验证。

## 实际偏差记录

- 方案 §3.3 写「有菜单的员工只看自己的」，本期按 2026-11-24 口径做成管本租户全部（design.md 决策 1），F022 迁入时收窄。
- 图标：图标库没有 Puzzle / Plug，页签用 `Outlined.Layer`。

## 验证记录（2026-11-26）

- 后端：`test/dsh_market test/approval/test_menu_access_approval.py test/user/test_menu_approval_scope.py`，本分支 47 失败 / 185 通过，干净 `feat/3.1.0`（`/tmp/bs-310-base`，同一 venv）47 失败 / 182 通过，失败集合完全一致（都是无数据库 / 既有问题），新增失败 0。
- 管理后台全量 vitest：本分支 25 个文件失败，基线 25 个，集合一致，新增失败 0。
- 本机真实环境（`tools/f002-local/`，新库 `bisheng_f002`）：接口级 `verify_f002.py` 18 / 18 通过（管理员 context 可改安装设置；持有者有效菜单、has_admin_console、能列插件 / 工作台 / 导入任务、安装设置 26204；只有构建的员工 26204；只勾子项的角色子项被剔除；菜单审批 pending-check 接受新键）。浏览器（Playwright）：管理员「构建」页签 应用 / 工具与技能 / 插件和工作台 / 前台，点「插件和工作台」落到 `/build/plugins`，插件页只有「允许安装第三方插件」、工作台页只有「允许安装第三方工作台」，`/dsh?tab=plugins` 与 `/build/dsh` 都跳到 `/build/plugins`，「客户端」页没有企业插件页签；角色编辑新建角色默认不勾「插件和工作台」，勾上后出现「使用云端服务」，关掉即消失；持有者登录着陆 `/build/plugins`，侧栏只有「构建」，只有一个页签，无安装设置，有导入按钮，访问 `/build/apps`、`/dsh` 均 403；只有「构建」的员工访问 `/build/plugins` 403，构建页只有 应用 / 工具与技能。
- 前端：`pnpm typecheck`（platform）通过；`pnpm check-i18n` 通过；`pnpm --filter bisheng lint` 0 错误 1 条既有警告（`BatchTagDraftDialog.tsx`，与本特性无关）；相关 6 个测试文件中 5 个通过，`WorkbenchMarketSection.preview.test.tsx` 6 条在干净基线上同样失败。
