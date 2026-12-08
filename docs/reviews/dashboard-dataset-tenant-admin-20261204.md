# 子租户管理员编辑看板的数据集权限修复

日期：2026-12-04。基线：`feat/3.1.0@43bf9128b8`。按单文件逻辑、无接口或数据库契约变化的 hotfix 处理。

## 原因与修复

用户报告子租户管理员编辑看板时，`GET /api/v1/telemetry/dashboard/dataset/list` 提示无权限。源码中的 `DashboardService._require_dataset_access` 仅接受个人 BOARD 菜单授权，没有采用看板创建已有的当前租户管理员准入。因此管理员可以创建、进入编辑页，但没有单独的个人菜单授权时无法加载数据集。`GET /api/v1/telemetry/dashboard/dataset/field/enums` 调用相同方法，也受影响。

本地真实 FastAPI 路由配合实际 `PermissionActor` 和业务鉴权，复现两个接口均抛出 `UnAuthorizedError`。修复在原身份与范围围栏之后复用 `is_current_tenant_administrator`；当前租户的完整数据范围管理员无需额外个人 BOARD 菜单授权，普通用户仍按原菜单规则。

- 保留自然人身份、完整数据范围、当前上下文租户与 actor 租户一致的先行检查；管理员身份来自 permission application，不读取前端标志或用普通角色替代。
- 保留字段白名单、索引白名单、分页限制及商业版数据集范围；字段枚举仍仅查询当前租户有效成员，空成员集不回退全局。
- 看板保存、组件编辑等具体资源动作仍经既有 F048；不补成员或 Grant，不修改创建者、归属或数据库数据。
- 将原创建方法的同一个身份 helper 导入移到模块级，创建行为不变。无前端、Gateway、接口、schema 或依赖变更。

## 验证

组合命令（`src/backend`）：

```bash
python -m pytest -q test/security/test_upload_telemetry_authorization.py test/telemetry_search test/permission/test_f048_dashboard_permissions.py test/permission/test_f048_preset_dashboard_bootstrap.py
```

- 修改前同组合：**91 passed / 1 failed / 5 skipped**。
- 两个新增 HTTP 正例在修改逻辑前均因数据集业务鉴权抛出 `UnAuthorizedError` 失败，复现用户报告的路径。
- 修改后：**99 passed / 1 failed / 5 skipped**；新增 8 项全部通过。唯一失败 ID 与基线一致：`test_dashboard_startup_uses_root_tenant_and_restores_context`，初始化未切换 Root 的已有问题；本轮未改变启动逻辑。跳过项均保留原状态，未算作通过。
- 两个 HTTP 正例验证没有个人菜单授权的子租户管理员取得有效数据集和字段枚举；枚举检查当前租户成员条件。新增 6 项反例涵盖普通用户、外租户管理员、其他租户管理资格、收窄租户管理员、收窄超管和服务账号，拒绝发生在数据库及 ES 查询之前。
- 既有未登录、合法普通菜单用户、索引/字段/分页拒绝、空租户及嵌套枚举过滤回归同时执行；创建/复制的真实 SQLite 和 F048 生命周期回归包含在同一组合中。
- 修改的两个 Python 文件 Ruff format/check、架构守卫及 `git diff --check` 通过。

HTTP 测试覆盖实际路由和鉴权判断，仅隔离登录身份注入、身份来源以及 SQL/ES 传输。不把这些结果描述为 Gateway/OpenFGA/MySQL/DM8 或 116 实机验收。未改前端，不运行前端构建。

## 七维审查

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS：原身份/上下文/索引/字段/分页围栏保留 |
| Permission & Auth | 0 | 0 | 0 | PASS：复用可信当前租户管理员判据；普通菜单及具体资源 F048 不变；拒绝路径有回归 |
| Concurrency Safety | 0 | 0 | 0 | PASS：只读入口，无新写入、缓存或事务协议 |
| Information Leakage | 0 | 0 | 0 | PASS：枚举保留租户有效成员过滤，未新增现场数据或凭据 |
| Test Coverage | 0 | 0 | 0 | PASS：两个新增 HTTP 正例先红后绿，六个拒绝正反边界、现有组合和基线均核对 |
| Code Style | 0 | 0 | 0 | PASS：单文件逻辑复用现有 helper，无新封装、依赖或 schema |
| Docs Sync | 0 | 0 | 0 | PASS：hotfix 原因、边界、测试与未验收范围记录于本文，无新 spec/design/tasks |

**Overall: PASS。** 未连接或部署 116，未改现场权限或业务数据。部署后需由子租户管理员重新进入编辑页，检查数据集选择、枚举筛选及原有保存流程。
