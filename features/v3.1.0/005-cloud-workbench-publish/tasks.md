# Tasks: 云端工作台 —— 服务端发布与使用鉴权（F005）

## 状态

- 分支（待开）：`feat/3.1.0-005-cloud-workbench-publish`，叠在 F004 之后。
- 2026-11-26 22:55：立项，代码未动。

## Tasks

### Wave A 清单与数据（Test-First）

- [ ] A1 `app_manifest.py`：`kind`（`app` / `workbench`，默认 `app`）、`WorkbenchSection(package, service)`，`kind=workbench` 时必填；单元测试。覆盖 AC-01
- [ ] A2 Alembic：`app.kind`、`app_deployment.source`、`dsh_market_workbench.{source,app_id,publisher_user_id,disabled,review_state,review_instance_id}`、`dsh_market_plugin.{publisher_user_id,review_state,review_instance_id}`，down_revision = 当前 head；模型同步。覆盖 AC-12

### Wave B 自然人提交修复

- [ ] B1 `runtime_identity.resolve_desktop_runtime_identity`：挂回来源、按人核对；集成测试「客户端提交 → 审批通过 → 上线」。覆盖 AC-04
- [ ] B2 `desktop_publish_service.accept`：首次发布查 `plugin_workbench_cloud`，更新查绑定工作台管理者以上；`source=desktop`。覆盖 AC-02, AC-03, AC-06
- [ ] B3 `PublishOnlineService` 执行失败回写与进度接口返回原因。覆盖 AC-05
- [ ] B4 审批单标题 / 摘要按 `kind` 与 `source`。覆盖 AC-06

### Wave C 流水线与登记

- [ ] C1 解包时校验 `workbench/` 包（复用 `validate_workbench_bundle`），只构建 `service/`。覆盖 AC-01
- [ ] C2 上线后登记企业工作台（`cloud_workbench_publish` 服务），版本递增，冲突处理。覆盖 AC-07

### Wave D 列表与入口

- [ ] D1 四处列表排除 `kind=workbench`。覆盖 AC-08
- [ ] D2 员工端工作台列表带 `cloud`、排除停用。覆盖 AC-09
- [ ] D3 入口鉴权改查企业工作台 + `X-BiSheng-Access-Level`。覆盖 AC-10
- [ ] D4 停用 / 启用联动与删除前置。覆盖 AC-11

### 验证

- [ ] E1 与干净 `feat/3.1.0` 基线对比；本机环境走通「命令行 / 接口提交 → 审批 → 上线 → 企业市场出现记录 → 授权 → 入口头」。
