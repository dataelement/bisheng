# Tasks: 云端工作台 —— 服务端发布与使用鉴权（F005）

## 状态

- 分支（待开）：`feat/3.1.0-005-cloud-workbench-publish`，叠在 F004 之后。
- 2026-11-26 22:55：立项。
- 2026-11-26 23:10：Wave A 完成（清单字段 + 四张表新列 + 迁移）。
- 2026-11-26 23:30：Wave B 完成（按人还原身份并挂来源、发布门槛、来源与类型进审批单）。
- 2026-11-26 23:50：Wave C 完成（工作台包校验与分离打包、审批通过后登记企业工作台）。
- 2026-11-26 23:55：Wave D1–D3 完成（列表排除、员工端视图、入口等级头）；D4 停用联动待做。
- 2026-11-27 00:30：Wave D4 完成（停用 / 启用路由与托管应用联动、删除前置、管理端含停用记录）。
- 2026-11-27 00:45：E1 本机验收 31 / 31（混合链路，见下）；顺带修了 F004 丢掉的 `DesktopAppRepository.get`。

## Tasks

### Wave A 清单与数据（Test-First）

- [x] A1 `app_manifest.py`：`kind`（`app` / `workbench`，默认 `app`）、`WorkbenchSection(package, service)`，`kind=workbench` 时必填；单元测试。覆盖 AC-01
- [x] A2 Alembic（`v3_1_0_f005_cloud_workbench_publish.py`，revision `f005_cloud_workbench_publish_columns`；本机 MySQL 升级 → 回滚 → 再升级演练通过，达梦未验）：`app.kind`、`app_deployment.source`、`dsh_market_workbench.{source,app_id,publisher_user_id,disabled,review_state,review_instance_id}`、`dsh_market_plugin.{publisher_user_id,review_state,review_instance_id}`，down_revision = 当前 head；模型同步。覆盖 AC-12

### Wave B 自然人提交修复

- [x] B1 `runtime_identity.resolve_desktop_runtime_identity`：按人核对（`current_runtime_person`，不再校验当时的客户端会话）、还原后挂回同一份 `_runtime_credential_reference`（单测 `test_runtime_identity.py`）。集成测试「客户端提交 → 审批通过 → 上线」待本机环境走通后补。覆盖 AC-04
- [x] B2 `desktop_publish_service.cloud_workbench_gate`（经 `PublishPipelineService.accept(manifest_gate=…)` 在清单校验后、建草稿前执行）：云端工作台首次发布查 `plugin_workbench_cloud`（16234），更新查绑定企业工作台的管理者以上（16235，`WorkbenchRepository.permission_record_for_app` + F003 `_actionable_ids`），管理员直通；`AppDeployment.source` 取自提交身份（desktop / cli）。覆盖 AC-02, AC-03, AC-06
- [~] B3 核对：`bring_online` 的资格失败、停放、迭代失败、结构迁移失败都已回写 `app_deployment.failure`，`get_deployment_status` 返回 `failure`；仅「授权来源无效」这一类因 B1 修复不再发生。真实链路待本机验证。覆盖 AC-05
- [x] B4 审批 payload 的 `source` 改取发布记录（原先写死 `cli`），新增 `kind`；标题云端工作台带「云端工作台」字样；网页端审批详情来源显示「客户端发布」（新增三语 `com_approval_app_publish_source_desktop`）。覆盖 AC-06

### Wave C 流水线与登记

- [x] C1 `cloud_workbench_project.py`：`inspect_project` 定位两个目录、把工作台目录打成 `package/…` 的 tgz 过 `validate_workbench_bundle`（失败 16202 带 reason），存到 `apps/{app}/versions/{v}/workbench.tgz`；`repack_service` 把清单 + `service/` 重打成快照，异步构建与源码浏览只见服务（测试 `test_cloud_workbench_project.py`）。覆盖 AC-01
- [x] C2 `dsh_market/domain/cloud_workbench_publish.register_release`：审批通过（`on_approved`，非 app_deleted）后取工作台包，按包名查冲突（管理员导入的同名 → 冲突；另一个应用的 → 冲突），走企业工作台导入事务（同记录加版本、低版本拒绝），`bind_cloud` 写 `source=cloud` / `app_id` / `publisher_user_id`，以发布人为所有者登记（测试 `test_cloud_workbench_publish.py`）。覆盖 AC-07

### Wave D 列表与入口

- [x] D1 `flow.py` 托管应用联合查询（构建页、应用广场、最近使用共用）和 `/dsh/apps` 目录排除 `kind=workbench`。覆盖 AC-08
- [x] D2 `WorkbenchRepository._listed` 排除 `disabled`；`_view` 增加 `source` / `publisher_user_id` / `disabled` / `review_state` / `cloud {app_id, slug, state}`（员工端与管理端同一视图）。覆盖 AC-09
- [x] D3 `entry_authz_service.authorize_entry`：`kind=workbench` 时查绑定的企业工作台（无绑定或已停用 → 不存在），可见按 `dsh_market_workbench` 判，放行头多一个 `X-BiSheng-Access-Level`（delete → owner，manage_permission → manager，否则 viewer；超管 / 租户管理员 → manager）（测试 `test_entry_cloud_workbench.py`）。覆盖 AC-10
- [x] D4 `POST /admin/workbenches/{id}/transition {revision, action: disable|enable}`（持有者按 `unpublish` / `publish` 判权，管理员直通）；`cloud_workbench_transition.transition`：先翻 `disabled` 再 `AppStateService.stop`（管理员以本人、持有者以应用所有者身份经 `resolve_preview_person` 操作），启用先 `resume`（容量不足或应用状态不对 → 26210，记录保持停用）；云端来源删除前须停用（26209）；`_listed(include_disabled)` 拆分：员工端排除、管理端 / 详情 / 删除包含；平台前端 `transitionMarketWorkbench` + 云端 / 已停用标签 + 停用 / 启用按钮（`publish` / `unpublish` 动作）+ 三语；测试 `test_cloud_workbench_transition.py`（7 条）。覆盖 AC-11

### 验证

- [x] E1（2026-11-27 00:45）基线对比：后端选集新增失败 0（见各波提交说明）。本机环境 `tools/f002-local/verify_f005.py` 31 / 31：桌面 PKCE 登录 → 无「使用云端服务」菜单的持有者提交 16234 → 有菜单的发布人提交成功（工作台包校验 WB-08 / WB-09 生效、`source=desktop`）→ Celery worker 跑流水线、本机无运行时在 `precheck_build` 失败回写 16121 并能从桌面进度接口读到（修了 F004 丢掉的 `DesktopAppRepository.get`）→ 用 `f005_register.py` 进程内按审批通过后的逻辑登记 → 企业市场记录（source=cloud、发布人、cloud{slug,state}）→ 所有者可见、他人不可见、`/dsh/apps` 不列 → 可授模板只有查看者 / 管理者、授权后可见 → 启用中不能删 26209、查看者不能停用、管理者停用联动应用、停用后员工不见管理端仍有、启用失败记录保持停用、所有者停用后能删。**未验到**：审批单标题 / 来源（走不到审批）、真实上线与 `register_release` 在 `on_approved` 里的触发（单测覆盖）、入口访问等级头（本机入口返回 `unavailable / runtime_maintenance`；未授权员工返回 `forbidden` 证明走到了工作台分支）、达梦。
