# F010 托管应用分享验收

**本机结果：部分通过，AC-08 未登录回跳失败。** 以下记录针对 [规格](spec.md)，不代表已在部署环境验收。

## 2026-12-21 本机验证

| 覆盖 | 本机结果 | 证据与限制 |
|---|---|---|
| AC-01 至 AC-04 | 权限测试与管理入口测试；管理 UI 待验 | `test/permission/test_hosted_app_share_upgrade.py`、`test/app_runtime/test_f114_action_authorization.py`；未连接真实 OpenFGA。 |
| AC-05 至 AC-07 | 通过 | Chromium 在 1240px 鼠标、390px 和 900px 触屏上操作广场、未分类、最近使用；390px 还验证了分类和跨分类搜索。无权限和下线卡不提供分享。触屏无逐卡 HTTP。桌面核对复制成功、失败、无导航、无记录及撤权重载。 |
| AC-08 | **未登录回跳失败**；有会话时通过 | 独立浏览器上下文拿到平台测试会话后，正式入口向上游传入接收人身份，只检查 `visible`。登录页没收到原地址，必须重新打开链接。 |
| AC-09、AC-10 | 本机拒绝和状态页通过 | 模拟无权限、跨租户目标失效和应用状态，真实 `authorize_entry` 与代理分别显示无访问权限、不存在、已停用、删除后不存在，恢复上线后可访问。未验证真实发布切换。 |
| AC-11 | 通过 | Jest 验证工作流、助手链接。Chromium 点「进入应用」后新页 `opener` 为空，原页保留，只发一次使用记录请求。 |

**接口联调通过**：`test/permission/test_hosted_app_share_upgrade_integration.py` 用一份 SQL 目录和模型求值器，运行真实 `POST /api/v1/permissions/check`、`WorkFlowService.aenrich_apps_can_share`、`F048AppPermissionAdapter` 与升级器。同一普通用户升级前单查为 25001、批查为否；升级后查看者和编辑者为否，管理者和所有者为是。跨租户始终为 25022 或批查拒绝。

浏览器加载实际 `ExplorePlaza`、`BishengApps`、卡片、Hook、API 适配器和复制函数。底层请求通过 Playwright 转到 FastAPI 的 ASGI 测试实例与 SQLite，剪贴板写入被拦截；登录、权限判定、历史、运行实例等使用夹具。没有启动正式站点或写入真实数据。

**复现 AC-08**：在无痕窗口打开 `/apps/<slug>/`。代理的 `app_proxy/login_handoff.py::render_login_handoff` 向 `localStorage` 写 `LOGIN_PATHNAME` 及时间，进入 `/admin`。运行 `platform/src/utils/loginReturnTo.ts::getLoginReturnTo()` 得到 `null`。仅将登录落地改为 `/?return_to=<编码后的同源完整入口>` 做对照，函数返回原应用地址。自 `3901f8e605` 起，平台不从其他标签页共享的键恢复登录地址。需另行确认代理兼容调整，不能通过放宽权限或恢复跨标签页跳转处理。

## 隔离部署验收清单（未执行）

准备专用测试租户、无标签且已上线的 `e2e-f010-` 前缀应用、可分享及仅可访问的普通账号、同租户无权账号和跨租户账号。用独立浏览器上下文。禁止在共享站点执行权限变更。

- [ ] **AC-01 至 AC-03**：在新装站点和隔离旧库副本核对管理界面的适用范围及账号权限；按 [升级说明](upgrade.md) 核对预览、标准模型调整、自定义选择、停用项、执行及验证结果。
- [ ] **AC-04**：用只具备访问和分享权的账号搜索构建列表、直接请求详情，确认无法管理或授权。
- [ ] **AC-05 至 AC-07**：在 `/workspace/square?type=apps` 的全部类型、托管应用、搜索结果（覆盖有标签和无标签的应用）和 `/workspace/apps` 上分别用鼠标与触屏操作。检查按钮顺序、窄屏菜单、复制内容、剪贴板拒绝、查询失败和无副作用。撤销分享后刷新列表，应隐藏操作。
- [ ] **AC-08 至 AC-10**：换未登录浏览器打开复制地址，以仅有访问权的账号登录，确认自动回到原应用。再验证无权、撤权、跨租户、下线、重新上线、换版本与删除。只操作测试副本。
- [ ] **AC-11**：复测两类对话应用、托管应用新窗口和原页最近记录，检查控制台错误。清理本次创建的测试数据并恢复副本。

仅在已授权的隔离环境中，配置 `E2E_API_BASE`（含 `/api/v1`）、`F010_E2E_APP_SLUG`、`F010_E2E_APP_NAME` 和 `F010_E2E_{SHARE,VIEW}_USER_{NAME,PASSWORD}`。在 `src/backend` 只选择下列两个参数化用例。它们不改授权；同文件的历史用例会写入授权，不要去掉选择器。

```bash
F056_E2E=1 .venv/bin/python -m pytest -q test/workflow/test_square_hosted_app_e2e.py::test_hosted_app_share_on_both_devices
```
