# Design: 云端工作台 —— 员工导入插件 / 工作台走审批（F008）

## 1. 目标与非目标

- 目标：员工导入进企业市场要经管理员审批，通过后员工是所有者；管理员导入不变。
- 非目标：专用审批详情面板、客户端。

## 2. 关键约束

- 审批中心是通用模块：场景以预设登记（`ApprovalRegistry.with_default_presets`）、处理器由 `approval_runtime_handler_factory.build_runtime_handler` 按场景码构造（API、worker、撤回三处共用），业务代码只在 `dsh_market` 里。
- C2 双库：`review_reason` 新列走 Alembic，`server_default` 空。
- 不登记就不可见：F003 的可见性全靠 F048 登记，`pending` 记录不登记即对所有员工（含导入人）不可见；导入人在**管理表**里看到自己的，靠 `publisher_user_id == 本人` 这一条补进管理者列表。

## 3. 方案对比与选定

### 决策 1：审批单挂在什么上

- 业务对象是市场记录（插件 / 工作台 id），`business_key` 用导入任务 id（一次导入一单），`business_resource_type` 为 `dsh_market_plugin` / `dsh_market_workbench`。payload 带 `resource_type` / `resource_id` / `version_id` / `name` / `version` / `importer_user_id` / `permissions`（插件清单的权限声明）/ `warnings`（工作台校验告警）。

### 决策 2：pending 的记录长什么样

- 记录与版本照常写入（`current_version_id` 指向新版本），只是 `review_state=pending`、`publisher_user_id=导入人`、`review_instance_id=单号`。员工端查询（插件 `_list_clauses(employee=True)`、`policies`；工作台 `_listed(include_disabled=False)`）加 `review_state == approved`。管理表（管理员全部；持有者 `_manager_page`）对持有者多放行 `publisher_user_id == 本人` 的记录。
- 为什么不把 `current_version_id` 留空：已上线记录的新版本也要走审批，留空会把老版本一起下线。代价是「审批中的新版本已经是 current」——员工端被 `review_state` 挡住，所以不会下载到。

### 决策 3：通过 / 驳回做什么

- `on_approved`：`review_state=approved`，`ensure_owned_registered(resource_type, tenant, id, owner=导入人)`（已是所有者时幂等）。
- `on_rejected` / `on_withdrawn` / `on_cancelled`：`review_state=rejected`，`review_reason=理由`（撤回 / 取消写固定文案）。再次导入清空理由、重新 `pending`。
- 闸门返回 `PASS`（管理员把路由配成免审）时等同通过，立即登记。

### 决策 4：管理后台与网页

- 导入对话框按 `is_admin` 切换按钮文案与说明；导入完成后员工看到「已提交审批」。
- 网页通知文案映射 `APPROVAL_TASK_SCENARIO_TEXT_KEYS` 加新场景；审批详情用通用栅格（payload 顶层放 `name` / `kind_text` / `version` 便于阅读）。

## 4. 系统现状（接手必读）

- 审批：`approval/domain/services/approval_registry.py`、`approval_seed_service.py`（`_SCENARIO_SEEDS`）、`approval_gate.py`（`request_or_pass`）、`approval_runtime_handler_factory.py`、`approver_resolver.resolve_approvers_from_sources`；范本 `app_publish/domain/services/app_publish_scenario_handler.py` + `publish_approval_service.submit`。
- 市场：`dsh_market/api/endpoints.py`（`registered_import`）、`domain/permission.py`（`ensure_import_registered`、`_manager_page`）、`domain/repository.py` / `workbench_repository.py`（`finish_import`、`_list_clauses` / `_listed`、`_permission_records`）。
- 网页：`client/src/components/messageApproval/notificationContent.ts`。

## 5. 已知坑

- 场景处理器每次新建实例（引用 F055 D7 的理由）。
- `with_default_presets` 是预设的唯一来源，审批中心后台的场景列表与可配审批人来源都读它。

## 6. 测试

- 后端：处理器（标题 / 详情 / 审批人跳过申请人 / 通过登记 / 驳回记理由）、导入接口（员工 pending + 单据，管理员不变）、员工端排除、持有者管理表含自己 pending 的、再次导入复用；预设 / 播种契约测试。
- 前端：导入对话框文案；通知映射。
- 本机：`verify_f008.py`（员工导入 → 管理表审批中 → 员工端不可见 → 管理员通过 → 可见并可授权；驳回路径）。
