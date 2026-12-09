# Design: 云端工作台 —— 服务端发布与使用鉴权（F005）

## 1. 目标与非目标

- 目标：让 `kind: workbench` 的项目能从客户端（自然人提交）或命令行进同一条审批管线，上线后登记为企业工作台并按 F003 等级授权；修好自然人提交接口。
- 非目标：开发凭据、员工导入审批场景、管理后台页面、客户端。

## 2. 关键约束

- C2 双库：所有新列走 Alembic，带 `server_default`，MySQL / DM8 行为一致；不在迁移里做数据搬运。
- C4：可见与等级判断全部经 F048（`check_business_action` / `batch_check_verified_business_actions`），入口代理不自行判断。
- 清单 `extra='forbid'`，新增字段要同步 CLI（`src/bisheng-cli`）与技能包文档（方案 §4.9.6 由规范特性做）。
- 审批通过后的上线在 Celery / 审批执行里跑，没有登录会话：身份只能按人还原。

## 3. 方案对比与选定

### 决策 1：自然人提交的授权来源

- 现状：`desktop_publish_service.publish_identity` 把 `{"kind": "dsh_session", "principal": …}` 挂为 `_runtime_credential_reference`；审批通过后 `runtime_identity.resolve_desktop_runtime_identity` 还原身份时没有挂回去，`reference_source_owner._management_context` 比对必然不等 → 一定上线失败。
- 选定：还原后挂回同一份来源（和 `user/application/runtime_identity.resolve_web_runtime_identity` 同样写法）；还原改为按人核对（用户在职、在本租户、仍有 `plugin_workbench_cloud` 或是绑定工作台的管理者以上），不再 `sessions.validate(principal)`，因为员工退出登录不应让审批失败。

### 决策 2：提交入口的记录

- `app_deployment.source`（`desktop` / `cli`，默认 `cli`，已有记录即命令行）；审批单 payload 带 `source`，标题 / 详情按 `kind` 与 `source` 显示（审批场景 handler 的 `title` / `summary`）。

### 决策 3：审批执行失败回写

- `PublishOnlineService.bring_online` 已有「资格失败持久化」分支（`eligibility failure`），把执行阶段的失败也统一回写 `app_deployment.status=failed` + `failure_reason`（新列或复用现有 `error` 字段，实现时以表为准），`get_deployment_status` 返回。

### 决策 4：`kind` 落在哪

- `app.kind` 新列（默认 `app`）；清单 `AppManifest.kind` + `WorkbenchSection(package, service)`；流水线解包时按 `workbench.package` 目录打成 tgz 交 `validate_workbench_bundle`，失败即预检失败；构建只送 `workbench.service` 目录。
- 列表排除：`flow.py` 构建列表 UNION、应用广场、最近使用、`desktop_apps_service.workbench_page` 加 `kind != 'workbench'`。

### 决策 5：上线后登记企业工作台

- 在 `on_approved → bring_online` 成功后调用 `dsh_market` 的新服务 `cloud_workbench_publish.register(app, version, package_bytes, publisher_user_id)`：复用 `WorkbenchRepository` 的导入事务（同包名 → 同记录 + 新版本，版本递增校验），`source=cloud`、`app_id`、`publisher_user_id`；登记走 F003 的 `ensure_owned_registered`（发布人所有者，无全员授权）。同包名已是 `source=import` → 冲突错误。

### 决策 6：入口鉴权与等级头

- `entry_authz_service.authorize_entry`：`app.kind == "workbench"` 时，用绑定的 `dsh_market_workbench` 作 F048 目标判 `visible`，并查 `manage_permission` / `delete` 推出等级（owner > manager > viewer；管理员 manager）；`disabled` 记录直接拒绝。注入 `X-BiSheng-Access-Level`（和其他 `x-bisheng-*` 头一样先剥再写）。

### 决策 7：停用 / 启用联动

- 企业工作台新增 `disabled`；管理接口停用时同步托管应用 `online → stopped`（走应用运行时现有的下线 / 重启接口），启用反之；删除要求已停用。

## 4. 系统现状（接手必读）

- 自然人提交：`dsh/api/endpoints/apps.py`（F004 保留）→ `desktop_publish_service.DesktopPublishService.accept` → `PublishPipelineService.accept`；状态 `status`。
- 审批：场景 `app_publish_request`，`app_publish_scenario_handler.on_approved` → `PublishOnlineService.bring_online(instance_id, payload_snapshot)`；身份来源校验在 `app_publish/application/reference_source_owner.py::_management_context`。
- 企业工作台：`dsh_market/domain/{workbench_service,workbench_repository,workbench_bundle,permission}.py`；F003 的等级与登记。
- 入口：`app_runtime/domain/services/entry_authz_service.py`（`ENTRY_ACTION = "visible"`，身份头拼装在 470–490 行附近）。
- 迁移链 head：`v310_merge_f001_f005_heads`（2026-11-26 查）；加列样例 `v3_1_0b2_f005_linsight_skill_auto_enabled.py`。

## 5. 已知坑

- `UserPayload` 上挂 `_runtime_credential_reference` 用 `object.__setattr__` / 与 web 版一致的写法，否则 pydantic 可能拒绝。
- 审批通过的执行跑在 worker 里，`principal_scope` / 租户上下文要自己设。
- `validate_workbench_bundle` 吃的是 tgz 字节，不是目录；解包后要重新打包。

## 7. 测试

- 集成：客户端提交 → 审批通过 → 上线（AC-04），覆盖身份来源与退出登录两种情况。
- 单元：清单解析、预检、列表排除、入口等级头、停用联动、迁移（SQLite 跑不出 DM8 差异，达梦需同事）。

## 修订历史

- 2026-11-26 v1：立项，按方案 v1.4 §4.2–4.4 拆波次。
- 2026-12-09：交付目标改为 `feat/3.2.0-alpha1`。工作台包结构与名称 / 仓库冲突预检前移到创建草稿之前；一个应用保持一个工作台身份，按 app_id 查询既有绑定并在绑定写入时锁定应用行。Desktop 管理接口复用 `AppAuthorizationService.management_actions`，与网页相同地接受绑定工作台的管理员授权。app-proxy 转发后端生成的 `X-BiSheng-Access-Level`，剥除客户端伪造值。迁移合并节点保留两条已发布历史，不改旧 revision。
