# Tasks: 数据源管理与智能问数（F017）

**关联规格**: [spec.md](./spec.md)
**版本**: v3.2.0-beta2

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-23 用户确认 |
| design.md | ✅ 已评审 | 2026-12-23 用户确认 |
| tasks.md | ✅ 已拆解 | 按检查清单自查 |
| 实现 | 🔲 待验收 | 23 / 24 完成，T008 缺 Oracle、达梦的真实库验证 |

---

## 自检影响

- **受影响的检查项**：`selfcheck/domain/checks/iam/common.py` 和 `smokes.py` 引用了 `dataset` 菜单权限，由 T020 修改。
- **新增的检查项**：无。检查清单只收录部署配置出错时容易坏的项目，数据源没有部署配置，授权模型状态已有检查项覆盖。
- **受影响的验收用例**：E2E-010 和 E2E-092 的步骤引用了「数据集」菜单，已改为新位置，需告知测试工程师。

---

## 开发模式

后端测试先行。前端在 114 手动验证。没有 Celery 任务，查询在请求或工作进程内执行，租户由现有上下文提供。后端路径省略前缀 `src/backend/bisheng/`，前端路径省略前缀 `src/frontend/`。

---

## Tasks

### Wave 1：基础

- [x] **T001**: 平台数据表与迁移
  **文件**: `data_source/domain/models/`、`core/database/alembic/versions/v3_2_0b2_f017_data_source_selection.py`
  **逻辑**: 按 design §4.2 建五张表；`assistant.data_source_config`、`linsight_session_version.data_source_id` 两个可空列；为已有 `knowledge` 菜单的角色补 `create_data_source`。回滚：删除新表和新列，菜单记录保留（无法区分来源）
  **依赖**: 无

- [x] **T002**: 错误码
  **文件**: `common/errcode/data_source.py` 及三种语言文案
  **逻辑**: 模块编码 283
  **依赖**: 无

- [x] **T003**: 授权资源类型与菜单权限
  **文件**: `core/openfga/authorization_model_f048.py`、`permission/domain/services/catalog_policy.py`、`role_access.py`、`user/domain/services/auth.py`
  **逻辑**: 新增 `data_source`，只提供 viewer、manager；新增 `create_data_source`；移除 `dataset`，数据集接口改用 `get_finetune_user`。影响共享的授权模型，升级前必须先发布模型
  **依赖**: T001

### Wave 2：查询核心（测试先行）

- [x] **T004**: SQL 检查与改写的测试
  **文件**: `test/data_source/test_sql_guard.py`
  **逻辑**: 25 个原型用例，加隐藏、脱敏、取值转义、表范围
  **覆盖 AC**: AC-18, AC-19, AC-22, AC-23, AC-25, AC-26, AC-27, AC-28, AC-31, AC-32, AC-33, AC-66
  **依赖**: 无

- [x] **T005**: SQL 检查与改写
  **文件**: `data_source/domain/services/sql_guard.py`
  **逻辑**: 复用 `is_read_only_query`；按位置替换表名；通过 T004
  **依赖**: T004

- [x] **T006**: 生效身份与规则匹配的测试
  **文件**: `test/data_source/test_identity.py`
  **逻辑**: 覆盖 design §4.4 每一格及属性取值
  **覆盖 AC**: AC-17, AC-20, AC-24, AC-38, AC-39, AC-40, AC-44, AC-71
  **依赖**: T001

- [x] **T007**: 生效身份与规则匹配
  **文件**: `data_source/domain/services/identity.py`
  **逻辑**: 先判断 `subject_type`；通过 T006
  **依赖**: T006

- [ ] **T008**: 连接器与真实库测试
  **文件**: `data_source/infrastructure/connectors.py`、`test/data_source/test_live_databases.py`
  **逻辑**: 建连、读表结构、只读事务、超时、地址限制；真实库用例由环境变量提供连接，缺失时跳过
  **覆盖 AC**: AC-03, AC-04, AC-09, AC-35, AC-36
  **依赖**: T005

- [x] **T009**: 查询服务的测试
  **文件**: `test/data_source/test_query_service.py`
  **逻辑**: 权限、停用、撤权、错误归类、记录
  **覆盖 AC**: AC-08, AC-14, AC-15, AC-30, AC-34, AC-59, AC-75
  **依赖**: T005, T007

- [x] **T010**: 查询服务
  **文件**: `data_source/domain/services/data_query_service.py`
  **逻辑**: design §4.1 的七个步骤；通过 T009
  **依赖**: T008, T009

### Wave 3：管理接口

- [x] **T011**: 管理服务与接口的测试
  **文件**: `test/data_source/test_data_source_api.py`
  **逻辑**: 连接、表、规则、试查、引用、查询记录
  **覆盖 AC**: AC-01, AC-02, AC-05, AC-06, AC-07, AC-10, AC-11, AC-12, AC-13, AC-16, AC-21, AC-29, AC-60, AC-61, AC-62, AC-63, AC-80
  **依赖**: T003, T010

- [x] **T012**: 管理服务与接口
  **文件**: `data_source/domain/services/data_source_service.py`、`data_source/api/`
  **逻辑**: design §6.1 的接口；通过 T011
  **依赖**: T011

### Wave 4：问数入口

- [x] **T013**: 工具与四个入口的测试
  **文件**: `test/data_source/test_tools.py`、`test_entry_config.py`
  **逻辑**: 工具输出、装配条件、子代理分配、提示词、保存校验、复制、存量节点
  **覆盖 AC**: AC-37, AC-42, AC-43, AC-47, AC-50, AC-51, AC-53, AC-54, AC-55, AC-56, AC-57, AC-58, AC-64, AC-65, AC-67, AC-68, AC-70, AC-72, AC-73, AC-74, AC-76
  **依赖**: T010

- [x] **T014**: 助手与助手节点接入
  **文件**: `data_source/tools.py`、`api/services/assistant_agent.py`、`workflow/nodes/agent/agent.py`、`api/services/flow.py`、`api/services/assistant.py`
  **逻辑**: 追加工具；后端校验查询身份；维护引用表
  **依赖**: T013

- [x] **T015**: 日常模式与深度研究接入
  **文件**: `linsight/domain/services/tool_assembly.py`、`agent_factory.py`、`workstation/`
  **逻辑**: 请求带 `data_source_id`；调研子代理不提供；改写委派提示词
  **依赖**: T013

### Wave 5：前端 Platform（手动验证）

- [x] **T016**: 数据源管理页
  **文件**: `platform/src/pages/KnowledgePage/`、`platform/src/pages/DataSourcePage/`
  **逻辑**: 「数据源」页签；详情页三个页签和两个弹窗；手动验证 TC-DSQ-001 至 013
  **依赖**: T012

- [x] **T017**: 助手与助手节点的配置
  **文件**: `platform/src/pages/BuildPage/`
  **逻辑**: 两种连接方式、表范围、查询身份和提示；手动验证 TC-DSQ-017 至 023、027
  **覆盖 AC**: AC-41, AC-45, AC-46, AC-48, AC-49, AC-52
  **依赖**: T014

- [x] **T018**: 菜单与角色
  **文件**: `HeaderMenu.tsx`、`MainLayout.tsx`、`routes/index.tsx`、`roleMenuSelection.ts`、`RolesView.tsx`
  **逻辑**: 数据集移入模型微调；角色页增减菜单项；手动验证 TC-DSQ-008、031
  **覆盖 AC**: AC-77, AC-78, AC-79
  **依赖**: T003

### Wave 6：前端 Client（手动验证）

- [x] **T019**: 输入框选择数据源
  **文件**: `client/src/components/Chat/`
  **逻辑**: 添加菜单、已选显示、会话内保留；手动验证 TC-DSQ-028、029
  **覆盖 AC**: AC-69
  **依赖**: T015

### Wave 7：收尾

- [x] **T020**: 自检项与升级说明
  **文件**: `selfcheck/domain/checks/iam/`、`docs/upgrades/v3.2.0-beta2.md`、`docs/architecture/`
  **逻辑**: 移除 `dataset` 菜单项的检查；更新受影响的验收用例；写明授权模型发布步骤和「数据集」权限变化
  **依赖**: T012

- [x] **T021**: 114 端到端验收
  **文件**: `test-cases.md`
  **逻辑**: 执行全部用例，回填结果
  **依赖**: T016, T017, T018, T019, T020

### Wave 8：体验优化

- [x] **T022**: 问数结果的展示
  **文件**: `data_source/domain/services/tools.py`、`client/src/components/Chat/DataAnswer/`
  **逻辑**: 展示参数、结果解析、数字匹配、五种形态、底部来源行；三个入口接入；输入框中点击数据源名称可更换，关闭图标单独移除
  **覆盖 AC**: AC-81, AC-82, AC-83, AC-84, AC-85, AC-86
  **依赖**: T015, T019

- [x] **T023**: 列表计数与查询记录筛选
  **文件**: `data_source/` 的 endpoint、service、repository、`test/data_source/test_data_source_api.py`
  **逻辑**: 列表增加 `open_table_count`、`usage_count`；`query-logs` 增加筛选参数；新增 `query-logs/askers`。无迁移
  **覆盖 AC**: AC-90, AC-91
  **依赖**: T012

- [x] **T024**: 管理界面
  **文件**: `platform/src/pages/DataSourcePage/`、`platform/src/components/bs-comp/dataSource/`
  **逻辑**: 左表右详情、规则与字段对照、一次保存、离开确认、连接表单分组、试查结论、查询记录筛选
  **覆盖 AC**: AC-87, AC-88, AC-89, AC-90, AC-91
  **依赖**: T023

---

## 实际偏差记录

| 任务 | 偏差 | 原因 |
|---|---|---|
| 全部 | 编号由 F016 改为 F017，迁移接在 `v320b2_f016_external_app` 之后 | 发版线先登记并推送了 F016 外部应用；不改会产生两个迁移头 |
| T001 | 修改了 F016 外部应用的迁移：表已存在时跳过 | 启动时 `create_all` 先建表，原迁移执行 `create_table` 报 1050，后续迁移无法执行，启动脚本退出。已在 114 独立库复现并验证 |
| T001 | 迁移只加两列，不建表，不补角色权限 | 新表由 `create_all` 创建；「创建数据源」改为未关闭即开启 |
| T003 | `authorize_created` 从权限版本 0 开始 | 真实 F048 中新资源没有版本记录，原实现创建必定失败 |
| T012 | 新增错误类别 `auth_unsupported` | openGauss 默认认证方式不受现有驱动支持，需要给出明确提示 |
| T014 | 协作者在「按创建者」下不能扩大表范围；副本保存者需要数据源使用权限 | 避免借用创建者的权限查看更多数据 |
| T015 | 开放 API 的日常模式和深度研究不提供数据源 | 该入口的运行用户可能是资源所有者，不是提问人 |
| T016 | 「编辑连接」「使用授权」为弹窗；T024 起页签为「数据表」「查询记录」两个 | 表说明和规则需要放在一起查看 |
| T017 | T024 起，免登录提示与「按创建者」提示合并为选项下的一条说明，可以换行 | 只有搭建者需要看到，不需要警告样式 |
| T019 | 所选数据源按账号和会话保存在浏览器中 | 刷新后仍保留，不增加服务端字段 |
| T020 | 不新增自检项 | 见「自检影响」 |

已知残留：`BaseNode.flow_user_id` 缺失时回退为 `user_id`。现有三个调用点均传入应用创建者。
