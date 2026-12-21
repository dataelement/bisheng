# Tasks: 云端工作台 —— 管理后台工作台表格与详情页（F007）

## 状态

- 分支：`feat/3.1.0-007-plugin-workbench-admin-ui`，叠在 F006 之后。
- 2026-11-27 01:20：立项。
- 2026-11-27 01:45：Wave A / B / C 代码完成；本机 `verify_f007.py` 14 / 14；顺带修了 F005 漏掉的 `app.kind` 写入。

## Tasks

### Wave A 服务端

- [x] A1 `AppAuthorizationService`：`kind=workbench` 的动作映射（绑定工作台 `manage_permission → edit/publish/unpublish/manage_permission`，`delete → delete`，与自身动作并集）；`GRANT_MANAGE` 拒绝。覆盖 AC-05 / AC-06
- [x] A2 `AppQueryService`：`kind`、`workbench` 块；工作台 / 插件视图 `publisher_name`；工作台列表 `source` 过滤。覆盖 AC-01 / AC-07

### Wave B 表格

- [x] B1 `MarketOriginCells.tsx`（来源 / 状态单元格）；工作台表加列 + 来源筛选 + 云端行「详情」跳详情页；插件表加列；三语。覆盖 AC-01 / AC-02

### Wave C 详情页

- [x] C1 路由与 `CloudWorkbenchDetailPage`；`HostedAppDetail` 接受 `appId` / `cloudWorkbench`；`Header` 云端标签与返回。覆盖 AC-02
- [x] C2 `PublishTab` 云端模式（无二维码 / 打开、停用 / 启用、工作台包卡片）；`VisibilityScopeSection` → 使用权限；`DangerZoneCard` 删除走企业工作台。覆盖 AC-03 / AC-04

### 验证

- [x] E1（2026-11-27 01:45）后端：`test_workbench_app_authorization.py` 5 条、`test_f048_resource_api.py` +1、`test_desktop_publish.py` +1、dsh_market 列表过滤 / 发布人名字测试；选集（app_publish / dsh_market / dsh / cloud_workbench / app_runtime / open_api）与基线对比新增失败 0（kind 修复后的复跑见提交说明）。前端：tsc-strict、eslint、check-i18n 过；全量 vitest 与基线按失败文件对比新增 0（`dshMarket.test.tsx` 按新列与路由更新）；`PublishTab.test.tsx` +2、`WorkbenchMarketSection.permission.test.tsx` +1。本机接口验收 `tools/f002-local/verify_f007.py` 14 / 14：来源筛选与发布人名字、发布人 / 管理者 / 查看者读详情接口的放行与动作集、应用自身授权上下文 `can_manage_permission=false`、管理者停用、所有者删除。**发现并修复**：发布路径从未写入 `app.kind`（一直是 `app`），F005 的列表排除和 F007 的详情都依赖它；现在 `create_draft` 带 kind，更新时清单 kind 不符报 16202。**未验到**：详情页浏览器走查（后台 45030 可点开 `/build/plugins/workbenches/:id`，未截图）、运行日志（本机 `service_identity_not_configured`）、版本记录「工作台包版本」列（范围外）。
