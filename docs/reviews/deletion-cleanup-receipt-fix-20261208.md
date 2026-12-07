# 3.1.0 删除任务权限清理修复

## 原因与现场证据

基线：`origin/feat/3.1.0`，`a5e6d86ebb548fda0f9761c1e1cbf48b10427295`。按已有删除协议修复，采用高风险 hotfix 检查：针对性回归、arch-guard、七维审查。

165 的 API/Worker 使用 `v3.1.0-amd64`；现场删除应用、清理应用和 Worker 三处源码与 `v3.1.0` 一致。当前 Catalog 和原删除回执的 Store/model 相同，Catalog 未写入封锁，OpenFGA 健康检查正常。这次错误属于代码的身份及版本衔接问题。

1. `KnowledgeSpaceDeleteJob.applicant_user_id` 是业务归属/审计用户，不一定是权限主体。服务账号执行删除时，原回执的 operator 是服务账号 ID，清理阶段却以 applicant 构造自然人 actor。只读快照的 96 个目标都在此处不匹配。不能通过改写原 operator、applicant 或回执摘要修复。
2. 后续只读快照中，27 个目标的当前权限版本还被合法的服务账号撤权推进。示例：`knowledge_space:8145` 的原删除回执 `88315` 到版本 3，撤权回执 `88316` 到版本 4。修正身份后，旧实现仍要求版本 3，继续阻断。回执幂等键前缀不能用作授权证据。

实施后的只读核对重新读取了这 27 条后继回执：请求及 before/after 摘要可重建、提交摘要存在、同 scope/pin、版本连续、全部为 DELETE，均符合本次恢复条件。只进行了 SELECT 和内存校验，没有调用清理入口。

任务数是调查时的快照；Worker 持续重试会使数量变化。以上不是现场恢复完成的证明。

## 修复方案

1. 删除业务切换完成后，从 job 与原 plan 已互验的冻结 `actor_reference` 读取 typed subject。复用 `processing_actor_subject` 校验租户、归属用户、源空间、动作和结构；构造仅含主体及执行租户的 actor。已删除的业务行不重新查询归属，也不为物理清理恢复过期凭证或原管理员权限。
2. 原始 `RESOURCE_DELETE` 必须仍为 FINALIZED，完整请求重建、目标、operator、Store/model 必须精确相符。
3. 当前 fence 变化时，逐版本读取至多两条 FINALIZED 后继，拒绝缺口及歧义。每步必须是同租户/资源/Store/model、可校验请求摘要、版本严格加一且仅含 DELETE 的 `GRANT_MUTATION`。新增权限、其他操作、未完成回执或配置漂移均拒绝。
4. 残留关系通过原生 `RESOURCE_DELETE_PURGE` 清理。新计划绑定已证明的最新版本；已有计划重放其冻结版本和键，不按剩余关系重建。保留真实 COMMIT 键、STAGE 分批、原生不确定提交恢复和 CAS。FGA 已空时不伪造空投影，以原始删除证明及已验证的最新 fence 锁行清理 SQL 镜像。
5. SQL 删除仍显式约束目标租户；mode 的 operation/version/CURRENT 必须与已证明的 fence 一致。原删除和撤权 operation/tuple、业务审计均保留。业务状态未切换、并发权限变化或未知关系继续阻断。

本次不新增表、迁移、配置、HTTP 入口或前端文案；错误来自后台清理接缝。

## 验证与审查

### 回归结果

- 当前代码核心回归 **26 passed**：`test_kn_delete_projection.py`、`test_delete_cleanup_revocation.py`。覆盖 Web/服务账号归属用户不同、切换后凭证不可再恢复、0/180 条残留、历史副本失败、连续一/两次真实撤权、空图、SQL 失败、提交成功但 ACK 丢失且读中断、重放、重新出现关系、权限新增、回执篡改/未完成/歧义、跨租户及并发 CAS 拒绝。SQL 投影及授权来源变更使用真实应用/仓库/编译器，仅隔离外部传输和凭证读取。
- 隔离 `a5e6d86ebb` 原版工作区只覆盖新增测试文件，不修改业务代码；`-k 'service_account or real_post_delete'` 得到 **8 failed, 15 deselected**，失败分别为原 operator 不匹配和原版本 ownership 不匹配，证明用例捕获原缺陷。
- 扩展 21 个测试模块 **314 passed, 3 failed**，覆盖删除计划/租约/Schema、删除与移动、处理身份/取消、原生删除、历史准备/删除恢复/迁移围栏、权限投影/SQL runtime/Grant 策略及服务账号生命周期。该次运行早于新增的 3 个摘要篡改用例；最后核心 26 项运行包含它们。
- 上述 3 项失败在隔离原版各自按完整 nodeid 重跑，同样 **3 failed**，异常及位置相同：`test_service_account_service.py::test_global_super_without_scope_cannot_create_from_owner`、`::test_the_same_name_is_free_in_another_tenant` 均为已有 owner 校验与 fixture 不匹配；`test_space_delete_worker.py::test_recovery_schedule_and_queue_preserve_existing_configuration` 的 mock 缺少 `audit_state_scan_interval_seconds`。本次没有顺带修改它们。
- 全部 5 个变更 Python 文件的 Ruff format/check、逐文件 arch-guard 及 `git diff --check` 通过。

核心命令（cwd 为 `src/backend`）：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m pytest \
  test/knowledge_unification/test_kn_delete_projection.py \
  test/knowledge_unification/test_delete_cleanup_revocation.py \
  -q --tb=short -p no:cacheprovider
```

本机执行使用既有 `works/bisheng/src/backend/.venv`。最终证据：`/private/tmp/bisheng-delete-final-core-20261208.xml`；扩展：`/private/tmp/bisheng-delete-regression-20261208.xml`；原版缺陷复现：`/private/tmp/bisheng-delete-before-20261208.xml`；既有失败核对：`/private/tmp/bisheng-delete-existing-baseline-20261208.xml`。未运行真实 MySQL/DM8 或完整 OpenFGA/MinIO/ES/Milvus 端到端验收。

### SDD Code Review

对照目标分支及既有 F118 删除接缝、constitution C1/C2/C3/C4，审查实现、调用方和失败恢复链。

| 维度 | High | Medium | Low | 结论与证据 |
| --- | --- | --- | --- | --- |
| 边界条件 | 0 | 0 | 0 | PASS：空图不造假 COMMIT；版本回退/缺口/歧义及不完整回执均拒绝 |
| 权限与认证 | 0 | 0 | 0 | PASS：业务 cutover 后使用冻结 typed subject；原证明及 pin 必需；DELETE-only 链不授予新权限；跨租户拒绝且 SQL 保留外租户镜像 |
| 并发安全 | 0 | 0 | 0 | PASS：原生 journal、version CAS、锁行 purge 与 COMMIT_UNKNOWN 恢复实测；并发新版本仍拒绝而非覆盖 |
| 信息泄漏 | 0 | 0 | 0 | PASS：无新 HTTP 返回、密钥、配置或敏感日志 |
| 测试覆盖 | 0 | 0 | 0 | PASS：核心 26 项通过且原版复现；扩展 3 项既有失败已独立核对，不记为修复通过 |
| 代码风格 | 0 | 0 | 0 | PASS：复用主体解析/原生计划重建；ORM 仅仓库、查询限制两条；无新依赖；Ruff/arch-guard 通过 |
| 文档同步 | 0 | 0 | 0 | PASS：F118 design 删除接缝与本方案同步，明确已验证和未部署边界 |

**Overall：PASS（本次变更）。** 已有基线失败、未做真实数据库/外部服务 E2E 和现场收敛验证是交付限制，不能由本地结果推定通过。

## 交付与现场恢复边界

代码合入 `feat/3.1.0` 后，需要另行构建和部署 API/Worker 镜像。已有已切换业务的任务由现有 Beat 按原 job 重试，不需要直接修改历史任务或回执。现场仍须复核任务收敛、对象/索引清理和跨租户隔离；有其他业务/权限漂移的任务仍会拒绝。

本次不部署 165、不主动运行现场清理、不改现场账本，不移动已发布的 `v3.1.0` tag。
