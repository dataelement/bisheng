# 五处管理租户问题修复与回归（2026-12-04）

基线：`982618c1a8`（`feat/3.1.0`）。用户批准修复已分析的五处问题，并要求回归通过后合并、推送；本轮不部署 116，不修改现场数据。采用既有租户合同的热修流程，按权限和存储风险执行七维审查。

## 修复结果

| 问题 | 原因 | 修复 |
|---|---|---|
| 私有自动标签库被写到 Root | 编辑子租户空间时把操作者 Home 传给私有库 upsert，已有行还允许改租户 | 使用已授权空间的实际租户；已有私有库租户不一致即拒绝，保留原作者 |
| 公共标签库创建报错并留下 Root 记录 | 显式写操作者 Home，commit 后 refresh 才因目标租户过滤报错 | 使用当前准入目标；公共库创建/更新及私有库 upsert 均先 flush/refresh 再 commit，异常回滚 |
| Root 无法编辑子租户报表 | 签发时切回 Home 并清除管理目标，回调又把目标租户当作编辑者 Home | 签发保留请求目标；授权分别绑定真实 Home 与报表目标；回调实时解析身份、超管资格及工作流 edit，检查 Home 和目标租户均有效 |
| Root 管理子租户工作流不能上传附件 | 工作流动作检查通过后，又要求请求目标等于 Home | 移除该等式，保留目标有效性和原 visible/edit 校验；对象及预览凭证绑定目标租户、真实用户 |
| Root 获取子租户看板数据集被拒绝 | 元数据前置检查仍要求权限 actor 的 Home 等于请求目标 | 仅完整数据范围的已验证全局超管例外；普通成员、租户管理员、服务账号、受限身份保持原门禁；枚举仍按目标租户有效用户过滤 |

报表还覆盖模板编辑签发路径。回调不继承浏览器 cookie 的权限 actor；旧授权缺少 `home_tenant_id` 时按 Home=target 兼容。跨租户编辑者失去超管资格、用户失效、目标租户停用、父工作流删除/改租户或 key 失效均拒绝；身份基础设施故障向上传递，不下载或保存文档。原不可变对象写入及行锁/key 校验保留。

未变更模型配置、worker、积分、个人审批或旧知识库创建的 Home 合同。无数据库迁移、新依赖或新错误码。

## 回归证据

同一 Python 3.11 环境；外部 Redis、MinIO 和 FGA transport 使用测试替身，保留真实权限动作入口、目标归属围栏及权限决策运行时。标签写入和报表查询/保存使用本地 SQLite 与原生 ORM 租户 hook。所有数字 ID 均为合成数据。

| 检查 | 结果 |
|---|---|
| 修改前既有定向测试 | 171 passed |
| 最终定向测试（含新增及更新用例） | **246 passed，0 failed** |
| 相同最终扩展选择、原生产代码基线 | 301 passed，45 failed，5 skipped |
| 相同最终扩展选择、修复后 | **337 passed，9 failed，5 skipped** |
| JUnit 对比 | 无新增失败；剩余 9 项失败的名称和错误信息与基线完全相同；36 个基线失败的新行为/协议断言修复后通过 |
| Ruff format/check | 全部 12 个变更 Python 文件通过 |
| arch-guard | 无 VIOLATION；两个既有测试文件的固定测试值触发 RULE-7 WARNING，未新增生产密钥 |
| git diff --check | 通过 |

本次新增/更新的验证重点：

- Root Home=1 管理 target=60、Root 本租户及子租户正常用户的公共标签库创建/更新/隔离。
- 已有与新建私有标签库保留空间租户、原库 ID 和已有作者；拒绝错租户重写及无权限空间编辑。
- 公共库创建/更新、私有库创建/更新在 refresh 故障后均无提交残留。
- 报表打开 → 服务器授权 → 签名回调 → 真实 SQL 保存全过程，父资源跨租户/删除、角色撤销、停用、旧 key 及真实 Home 变化拒绝；兼容同租户旧授权。
- 工作流附件经过真实业务动作入口和目标围栏，预览/对象所有权不可被另一用户或另一目标复用；无权限/外租户/已删除工作流与无权服务账号不触达对象存储。
- 看板两个 HTTP 元数据接口在 Root 切换子租户时成功，普通人员、外租户管理员、受限超管及服务账号仍拒绝，枚举保留目标租户过滤。

定向命令（在 `src/backend`，使用项目 Python 环境）：

```bash
python -m pytest \
  test/security/test_upload_telemetry_authorization.py \
  test/api/test_report_callback_security.py \
  test/api/test_report_template_ownership.py \
  test/knowledge/test_knowledge_space_private_library.py \
  test/knowledge/test_knowledge_space_tag_library_api.py \
  test/permission/test_tenant_admin_business_visibility.py \
  test/permission/test_management_target_batch_filtering.py \
  test/knowledge/test_managed_tenant_tag_libraries.py \
  test/api/test_managed_tenant_report_upload.py \
  test/api/test_office_editor_sources.py -q
```

扩展命令：

```bash
python -m pytest \
  test/security/test_upload_telemetry_authorization.py \
  test/api/test_report_callback_security.py \
  test/api/test_report_template_ownership.py \
  test/knowledge/test_knowledge_space_private_library.py \
  test/knowledge/test_knowledge_space_tag_library_api.py \
  test/permission/test_tenant_admin_business_visibility.py \
  test/permission/test_management_target_batch_filtering.py \
  test/knowledge/test_managed_tenant_tag_libraries.py \
  test/api/test_managed_tenant_report_upload.py \
  test/api/test_office_editor_sources.py \
  test/telemetry_search \
  test/permission/test_f048_dashboard_permissions.py \
  test/permission/test_f048_preset_dashboard_bootstrap.py \
  test/permission/test_management_target_boundary.py \
  test/permission/test_data_scope_enforcement.py \
  test/knowledge/test_generic_upload_object_binding.py \
  test/knowledge/test_upload_owner_contract.py \
  test/knowledge/test_space_upload_source_security.py \
  test/knowledge/test_preview_upload_space_compat.py \
  test/knowledge/test_upload_permission_rollback.py \
  test/knowledge/test_unified_permission_creation.py \
  test/knowledge/test_department_knowledge_space_upload_permission.py \
  test/workflow/test_browser_scope.py -q
```

基线在独立临时工作区 `982618c1a8` 上运行，复制同一组最终测试，生产源文件保持原版本；配置及加密材料由 pytest 自动生成。未借用真实环境身份或中间件。

## 既有失败及环境边界

扩展回归并非全绿，以下 9 项在原生产代码和修复后错误一致，未纳入本次修复：

- `test/telemetry_search/test_dashboard_startup_tenant.py::test_dashboard_startup_uses_root_tenant_and_restores_context`：期望 Root 上下文，实际为 9。
- `test/knowledge/test_unified_permission_creation.py` 的 7 项：`test_legacy_payload_preserves_original_response_and_side_effects`、`test_released_public_space_creation_does_not_sync_public_reader`、`test_new_payload_persists_hash_preserves_auto_tag_and_applies_grants`、`test_owner_failure_propagates_without_attempting_initial_grants`、`test_initial_grant_failure_is_returned_as_partial_success`、`test_initial_target_resolution_failure_is_returned_as_partial_success`、`test_unique_key_race_loads_winner_and_skips_duplicate_side_effects`。均为测试中的角色策略无法验证（RolePolicyUnavailableError）。
- `test/workflow/test_browser_scope.py::test_desktop_scope_marker_is_issued_only_after_credential_validation`：object 缺少 headers。

5 项跳过均来自 `test_model_event_aggregation.py`：未配置 `TELEMETRY_TEST_ES_URL`。本轮没有真实 MySQL/DM8、ES、OnlyOffice/MinIO 联调或浏览器验收；SQL 仅使用现有 ORM、标准 alias/join/事务语义，真实双数据库验证留给集中回归。

本轮未自动恢复已错写到 Root 的标签记录。部署后应先只读核对公共库租户、私有库 owner_knowledge_id 与空间归属及空间绑定，再凭可证明的原归属单独处理存量，避免猜绑或覆盖。

## 七维代码审查

范围：五处修复及直接调用链、失败路径、回归和现有设计。无新增资源授权路径，继续使用 C4 动作入口；数据库隔离遵守 C3。

| 维度 | High | Medium | Low | 结果 |
|---|---:|---:|---:|---|
| 边界条件 | 0 | 0 | 0 | PASS：正整数目标/Home、缺失授权及失效资源关闭 |
| 权限与认证 | 0 | 0 | 0 | PASS：真实 Home、当前超管身份、目标归属先于快捷放行，拒绝路径覆盖 |
| 并发安全 | 0 | 0 | 0 | PASS：标签刷新在提交前；报表原行锁和 key 校验保留 |
| 信息泄漏 | 0 | 0 | 0 | PASS：凭证绑定用户和目标，无新增敏感日志或生产密钥 |
| 测试覆盖 | 0 | 1 | 0 | PASS_WITH_WARNINGS：定向全绿，扩展保留 9 项已核对基线失败与 5 项环境跳过 |
| 代码风格 | 0 | 0 | 0 | PASS：复用现有服务/仓储/身份协议，Ruff 与架构守卫通过 |
| 文档同步 | 0 | 0 | 0 | PASS：管理租户设计同步授权 Home/target、回调与标签事务合同；F118 同步标签归属 |

**Overall: PASS_WITH_WARNINGS**。本次五处修复的定向回归通过，扩展无新增失败；上述基线失败、真实中间件验收和存量修复边界保留。

## 合入复验

修复提交 `6101cdab72` 以远端最新 `a8bc2c5fbf` 为第一父节点自动合并，无冲突，保留其记忆日志页面修改。合并后再次执行上述两组测试：定向 **246 passed**，扩展 **337 passed、9 项同名同错误的基线失败、5 项相同环境跳过**。Ruff 与提交空白检查通过。本记录随合并提交保存；现场部署和存量处理仍未执行。
