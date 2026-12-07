# 资源授权部门租户隔离修复（2026-12-07）

**基线**：`88af8cf01d`，`feat/3.1.0`。按用户要求，资源授权部门树只提供目标资源所属业务租户的部门，并在提交端拒绝外租户部门。此为既有“普通 Grant 不跨租户”合同的单文件逻辑热修，按权限风险执行七维审查。

## 原因与处理

挂载租户保留原组织树的物理父子和存储租户。原 `GrantDepartmentRepository` 仅检查根指针、存储 `tenant_id` 和路径前缀；Root 或父租户会查询到其路径下再次挂载的其他租户部门。该仓储也被提交端的 `canonical_source` 复用，因此直接提交外租户部门 ID 同样可能通过。

本次在已验证租户根的范围内一次读取嵌套挂载根的排除路径，再将 `NOT LIKE <mount-path>%` 应用于同一仓储条件。保留目标租户自己的挂载根，排除其下再次挂载的租户整棵子树；挂载路径不合法时关闭候选。停用租户和归档挂载的后代不会重新归入父租户。

共享条件覆盖：

- 资源授权树的根节点与逐层展开、关键字搜索、路径定位和 `has_children`。
- 知识空间及频道创建阶段的部门候选。
- 普通成员和超管的部门 ADD 校验；外租户部门在权限投影前返回既有 25022。
- 同一部门的“含下级”开启/关闭都使用当前边界。

两套前端已使用资源范围的候选接口，HTTP 字段与 UI 接线无需修改。保留 `manage_permission`、目标资源校验及原授权投影流程，无新增表、迁移、依赖或错误码。

原按 assignee ID 撤销的入口不要求主体仍为新候选，现有外租户授权仍可通过原协议撤销。本次不自动修改存量 Grant 或组织数据。

## 回归结果

使用 Python 3.11、真实 SQLite 表和实际候选/主体规范化仓储。HTTP 层仅替换已授权资源及身份边界，SQL 过滤与 Grant API 主体校验保留真实实现；权限投影为测试替身。全部 ID 与组织结构为合成数据。

| 检查 | 结果 |
|---|---|
| 修改前既有六文件选择 | 82 passed / 8 failed：4 项旧测试替身缺少 `manageable_model_keys`，4 项创建身份/配额测试既有失败 |
| 新测试首次复现、未改生产源码 | 33 failed / 61 passed，确认父租户可见、可定位和可提交嵌套外租户部门；最终测试又补充 HTTP 与异常路径覆盖 |
| 最终定向选择 | **136 passed，0 failed** |
| 原生产源码 + 同一组最终扩展测试 | 190 passed / 44 failed |
| 修复源码 + 同一组最终扩展测试 | **229 passed / 5 failed** |
| JUnit 差异核对 | **无新增失败**；5 项剩余失败名称与错误信息与基线完全一致；39 个新增/更新行为断言在修复后通过 |
| Ruff format/check | 两个修改 Python 文件通过 |
| arch-guard / git diff --check | 无违规、无警告，空白检查通过 |

直接涉及的 Grant API 正常提交测试补齐当前运行时已有的 `manageable_model_keys` 测试替身，使同租户成功用例实际跑通；未改权限运行时生产逻辑。

关键覆盖：Root、子租户和嵌套子租户的候选集合；超管 Home=Root 而目标为子租户；普通资源管理者仍需 `manage_permission`；外租户部门及后代的搜索、定位、展开与直接 ADD 拒绝；部门空间绑定指向嵌套租户时关闭；归档/停用的嵌套挂载、非法挂载路径、撤销旧授权；大型搜索保持有界批量，回归要求至多 10 次 SELECT、每批至多 100 个部门 ID（加范围参数）。

定向命令（`src/backend`）：

```bash
python -m pytest \
  test/tenant/test_grant_department_scope.py \
  test/tenant/test_grant_subject_search_repository.py \
  test/permission/test_f048_grant_subjects.py \
  test/permission/test_f048_skill_grant_subjects.py -q
```

扩展命令：

```bash
python -m pytest \
  test/tenant/test_grant_department_scope.py \
  test/tenant/test_grant_subject_search_repository.py \
  test/permission/test_f048_grant_subjects.py \
  test/permission/test_f048_skill_grant_subjects.py \
  test/permission/test_f048_resource_api.py \
  test/permission/test_f048_permission_service.py \
  test/department/test_management_directory_scope.py \
  test/department/test_permission_context.py \
  test/permission/test_department_contextual_authorization.py \
  test/permission/test_check_permission_tenant_admin.py \
  test/permission/test_management_target_boundary.py \
  test/permission/test_management_target_batch_filtering.py \
  test/knowledge/test_creation_permission_context_api.py \
  test/channel/test_creation_permission_context_api.py -q
```

剩余 5 项基线失败：

- `test/permission/test_department_contextual_authorization.py::test_root_member_grant_uses_fresh_tenant_context`：`KeyError: contextual_tuples`。
- `test/knowledge/test_creation_permission_context_api.py` 中 `test_creation_context_and_candidates_use_server_tenant_and_same_shape`、`test_creation_qualification_fails_closed_before_permission_directory`：`RolePolicyUnavailableError`。
- `test/channel/test_creation_permission_context_api.py` 中 `test_creation_context_and_candidates_use_server_tenant_and_same_shape`、`test_channel_quota_fails_closed_before_permission_directory`：旧测试身份对象缺少 `is_admin`。

基线在独立临时工作区运行，仅复制同一最终测试文件，生产源码保持 `88af8cf01d`；配置由 pytest 生成。本轮未连接真实 MySQL/DM8 或 OpenFGA 进行联合验收，数据库语法仅使用现有 ORM 的绑定参数和 LIKE/NOT LIKE；真实双数据库验收由集中回归承担。未部署到 116，未修改线上组织或授权。

## 七维审查

| 维度 | High | Medium | Low | 结果 |
|---|---:|---:|---:|---|
| 边界条件 | 0 | 0 | 0 | PASS：租户根/绑定交集沿用原验证；无效挂载路径关闭，空结果形状保持 |
| 权限与认证 | 0 | 0 | 0 | PASS：以目标资源业务租户为准，超管无主体跨租户例外；提交复用同一检查 |
| 并发安全 | 0 | 0 | 0 | PASS：只读候选修复，提交重新建立当前主体边界，原投影台账及资源版本围栏保留 |
| 信息泄漏 | 0 | 0 | 0 | PASS：所有树读取及计数在范围内过滤，不向前端返回排除路径 |
| 测试覆盖 | 0 | 1 | 0 | PASS_WITH_WARNINGS：定向全绿、扩展无新增失败，保留 5 项基线失败与真实中间件验收边界 |
| 代码风格 | 0 | 0 | 0 | PASS：一个共享仓储修复，沿用组织目录的挂载排除方式，无新抽象 |
| 文档同步 | 0 | 0 | 0 | PASS：F048 设计增加决策 15、已知坑 37、内部边界字段及修订记录 |

**Overall: PASS_WITH_WARNINGS**。本次部门候选及提交隔离回归通过，扩展失败均与修复前一致。
