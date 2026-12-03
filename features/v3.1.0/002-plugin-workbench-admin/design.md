# Design: 插件和工作台 —— 管理后台位置调整与菜单权限（F002）

> How 的唯一真相。接手必读。

## 1. 目标与非目标

- 目标：把企业插件 / 工作台的管理页挪到「构建」，用一个独立菜单项控制谁能管理；「前台」改名；安装设置管理员独占。
- 非目标：资源级授权等级、员工导入审批、云端工作台详情页、「使用云端服务」的业务消费（后续特性）。

## 2. 关键约束

- 菜单权限模型沿用 `WebMenuResource`（`role_access` 表 `type=99`）+ 个人菜单授权（菜单审批）合并出的有效菜单（`LoginUser.get_roles_web_menu`）。
- 管理接口鉴权沿用 `dsh_market/api/auth.py` 的 `market_actor → market_admin` 两级依赖；前端页面只做显隐，服务端是最终裁决。
- 不改数据库结构：新菜单项只是枚举值，角色保存时写入 `role_access`。

## 3. 方案对比与选定

### 决策 1：有菜单的员工能管什么范围

- A（选定）：本期和管理员一样管本租户全部（2026-11-24 Callum 口径；方案 §3.3「只看自己的」依赖 F022 迁入后的所有者登记，本期没有归属人字段）。
- B：本期后端仍只认管理员，菜单项只占位。否决：员工进页面接口 26204，体验割裂。

### 决策 2：安装设置管理员独占怎么实现

- 在 `MarketActor` 加 `admin: bool`，由 `market_admin` 标记；新增依赖 `market_tenant_admin` 复用 `market_admin` 再校验 `admin`。`/admin/context` 返回 `install_policy_editable` 让前端决定是否渲染卡片。

### 决策 3：菜单项是否依赖「构建」

- 独立（方案 §3.3 第 3 条）：`plugin_workbench` 不进 `build` 的依赖链；`plugin_workbench_cloud` 依赖 `plugin_workbench`（写法同 `create_app` 依赖 `build`）。

### 决策 4：路由

- 新路由 `/build/plugins`（`permission: 'plugin_workbench'`）直接复用 `PluginMarketPage`；`/build/dsh` 与 `/dsh?tab=plugins` 都重定向到它。「客户端」页去掉 `plugins` 分区。

## 4. 系统现状（接手必读）

### 4.1 数据流

登录 → `get_roles_web_menu`（角色菜单 ∪ 个人授权 ∪ 管理员补全 → 剔除孤儿子项）→ 前端 `userContext` 拿 `web_menu` → `resolveRoutePermissions` / `HeaderMenu` / `MainLayout` 决定显隐与着陆 → 页面调 `/api/v1/dsh/market/admin/context`，再按 `install_policy_editable` 渲染安装设置。

### 4.2 关键字段约定

| 键 | 含义 | 出现位置 |
|---|---|---|
| `plugin_workbench` | 管理后台菜单「插件和工作台」 | `WebMenuResource`、`roleMenuSelection.ts`、`Roles.tsx`、路由 permission、`APPROVAL_MENUS`、`MENU_KEY_VALUES` |
| `plugin_workbench_cloud` | 子开关「使用云端服务」 | 同上；`CHILD_DEPENDENTS` / `_ROLE_UI_CHILD_DEPENDENTS` / `_PARENT_DEPENDENCIES` |
| `MarketActor.admin` | 是否管理员（非菜单持有者） | `dsh_market/api/auth.py` |
| `install_policy_editable` | `/admin/context` 返回 | `controllers/API/dshMarket.ts`、`PluginMarketPage`、`WorkbenchMarketSection` |

### 4.3 关键模块职责

- 后端：`database/models/role_access.py`（枚举）、`user/domain/services/auth.py`（有效菜单清单、`effective_web_menu_contains`）、`approval/domain/services/user_menu_access_service.py`（菜单申请的父依赖）、`dsh_market/api/{auth,endpoints}.py`（两级鉴权、安装设置、context）。
- 前端：`layout/HeaderMenu.tsx`、`layout/MainLayout.tsx`、`routes/index.tsx`、`contexts/userContext.tsx`、`pages/DshPage/{index.tsx,sections.ts}`、`pages/BuildPage/dsh/{PluginWorkbenchPage,PluginMarketPage,WorkbenchMarketSection,InstallPolicySettings,permissions}.tsx`、`pages/SystemPage/components/{Roles.tsx,roleMenuSelection.ts}`、`pages/ApprovalPage/approvalMetadata.ts`、三语 `bs.json` / `dshMarket.json`。

## 5. 已知坑 / 反直觉事实

- `role === "admin"` 的超管后端直接返回全部 `WebMenuResource` 值；租户管理员靠 `get_roles_web_menu` 补 `build` / `create_app`，本期一并补两项新菜单。
- 前端 `canManageWorkbenchConfig(user)` 是「管理员」判断（超管 / `role=admin` / `is_child_admin`），不是「工作台」权限；`PluginMarketPage` 原先用它做门禁，现在换成 `canManagePluginWorkbench`。
- `DshPage` 在测试里不包在 `<Route>` 里，重定向后仍会渲染，只能断言 location。
- `WorkbenchMarketSection.preview.test.tsx` 在干净 `feat/3.1.0` 上就失败（6 条，`@bisheng/ui` mock 缺 `LoadingIndicatorProvider`），与本特性无关。

## 6. 对外契约与依赖

### 6.1 Outgoing

- `GET /api/v1/dsh/market/admin/context` 新增字段 `install_policy_editable: bool`（向后兼容，旧前端忽略）。
- `GET/PATCH /api/v1/dsh/market/admin/install-policy` 鉴权收紧：菜单持有者 26204（原来本就只有管理员能到这里，行为对管理员不变）。
- 其余 `/admin/*` 接口放开给 `plugin_workbench` 持有者。

### 6.2 Incoming

- 依赖 `LoginUser.get_roles_web_menu`、`UserMenuAccessService`、`check_tenant_admin`、`tenant_is_active`。

## 7. 测试与可观测

- 后端：`test/dsh_market/test_market.py`（新增两条：菜单持有者可管 / 不能改安装设置；context 字段）、`test/approval/test_menu_access_approval.py`（依赖展开）。
- 前端：`roleMenuSelection.test.ts`、`resolveRoutePermissions.test.ts`、`headerMenuChildAdmin.test.tsx`、`dshPageNavigation.test.tsx`、`PluginMarketPage.test.tsx`。
- 对比基线：干净 `feat/3.1.0`（`/tmp/bs-310-base`）同一选集，新增失败 0（记录见 tasks.md「验证记录」）。

## 8. 后续改进 / 不打算做的事

- F022 迁入后：`market_admin` 的菜单持有者分支按所有者 / 管理者过滤列表与操作；`MarketActor.admin` 继续区分管理员。
- 「使用云端服务」的消费在服务端发布接口与客户端做（方案 §3.6、§4.3）。

## 修订历史

- 2026-11-26 v1：首版，基于方案 v1.4。
