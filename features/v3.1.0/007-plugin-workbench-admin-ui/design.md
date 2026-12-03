# Design: 云端工作台 —— 管理后台工作台表格与详情页（F007）

## 1. 目标与非目标

- 目标：管理后台里云端工作台「看得出、点得进、管得了」——两张表加来源 / 状态，云端工作台用完整详情页，权限按企业工作台的等级。
- 非目标：员工导入审批、版本记录「工作台包版本」列、客户端。

## 2. 关键约束

- C4：应用详情类接口的放行仍经 F048（`batch_check_business_actions`），只是把 `dsh_market_workbench` 的动作**映射**成应用动作，不另做判断。
- 前端只按服务端返回的 `allowed_actions` 显示按钮（F054 既有约定）。
- 单文件 ≤ 600 行；详情页改动以「模式参数」注入，不复制页面。

## 3. 方案对比与选定

### 决策 1：管理者如何进得了托管应用详情接口

- 备选 A：登记时把企业工作台的授权同步成应用授权。两套权限要保持一致，收回 / 变更都要同步 —— 方案 §4.4 明确不要两套。
- **选定 B：读时映射。** `AppAuthorizationService.management_actions` / `authorize_loaded_app` 对 `app.kind == "workbench"` 的应用，先查绑定的企业工作台（`WorkbenchRepository.cloud_binding`），用 F048 查该工作台的 `manage_permission` / `delete`，映射成应用动作：`manage_permission → edit, publish, unpublish, manage_permission`；`delete → delete`；再与应用自身的动作取并集（所有者本来就是应用所有者）。管理员照旧全部。
- `GRANT_MANAGE` 对 `kind=workbench` 一律拒绝（`PermissionDeniedError(reason="use_workbench_permission")`），前端不显示应用自己的「管理权限」。

### 决策 2：详情接口多返回什么

- `AppQueryService._detail_payload` 加 `kind`；`get_detail` 对 workbench 加 `workbench: {id, package_name, workbench_key, legacy_id, version, source, publisher_user_id, publisher_name, disabled, revision}`（来自 `WorkbenchRepository.cloud_binding` + 视图）。
- 列表视图（工作台、插件）加 `publisher_name`（join `user.user_name`，没有发布人为 `None`）。工作台列表 `GET /admin/workbenches?source=import|cloud` 过滤（管理员与持有者两条路径都过）。

### 决策 3：详情页如何复用

- 新路由 `/build/plugins/workbenches/:workbenchId` → `CloudWorkbenchDetailPage`：先 `getMarketWorkbench(id)` 拿 `cloud.app_id`，再渲染 `HostedAppDetail` 并传 `cloudWorkbench`（记录 + revision + reload）。`HostedAppDetail` 从 `useParams` 改为可传 `appId` prop。
- `Header`：`cloud` 模式加「云端」标签，返回 `/build/plugins?tab=workbenches`。
- `PublishTab`：`cloud` 模式隐藏二维码 / 打开，地址下注明「供工作台调用」；动作按钮换成「停用 / 启用」（`transitionMarketWorkbench`，按工作台 `disabled`），并在 `settingsSlot` 前插「工作台包」卡片。
- `VisibilityScopeSection` → `cloud` 模式渲染「使用权限」入口（`PermissionDialog resourceType="dsh_market_workbench"`，`allowAllMembers`）。
- `DangerZoneCard`：`cloud` 模式删除调 `deleteMarketWorkbench`（服务端要求先停用，26209 由错误码文案提示）。

## 4. 系统现状（接手必读）

- 应用授权：`app_runtime/domain/services/app_authorization_service.py`、`schemas/app_authorization.py`（`APP_ACTIONS`、`_REQUIREMENTS`）；详情：`app_query_service.py`。
- 企业工作台绑定：`dsh_market/domain/workbench_repository.py`（`cloud_binding`、`_view`）。
- 详情页：`platform/src/pages/BuildPage/hostedApp/`（`index.tsx`、`Header.tsx`、`tabs/PublishTab.tsx`、`publish/*`）；表格：`pages/BuildPage/dsh/WorkbenchMarketSection.tsx`、`PluginMarketPage.tsx`。

## 5. 已知坑

- `WorkbenchMarketSection.tsx` 已 210 行、`PluginMarketPage.tsx` 492 行，接近 600 行上限：来源 / 状态单元格抽成 `MarketOriginCells.tsx` 共用。
- 详情页按钮以 `allowed_actions` 为准：停用 / 启用用 `unpublish` / `publish`，使用权限用 `manage_permission`，删除用 `delete`。

## 6. 测试

- 后端：`test/app_runtime/test_workbench_app_authorization.py`（映射、GRANT_MANAGE 拒绝、kind=app 不变）、`test_app_query_detail` 的 workbench 块、`test/dsh_market` 列表 `publisher_name` 与 `source` 过滤。
- 前端：`WorkbenchMarketSection.permission.test.tsx` 补来源 / 状态 / 筛选 / 详情跳转；`hostedApp` 的 `PublishTab.test.tsx` 补 cloud 模式；新 `CloudWorkbenchDetailPage.test.tsx`。
