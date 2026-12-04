# F087 + F088 验收交接（供验收 bot / 测试岗位）

- 更新：2026-12-03
- 适用：171 测试环境；平台管理端「审计管理 → 异常文件」
- 范围：F087 不可解析/违规提示与违规重试禁用；F088 到期自动移入回收站
- 依据：[F087 需求](../087-audit-unparseable-file-notice/requirements.md)、[F088 需求](requirements.md)、[F088 设计](design.md)、[F088 用例](test-cases.md)、[F088 交接](handoff.md)
- 结论口径：只有测试岗位在 171 实际执行并回传证据后才算验收完成；研发本地结果不得代替

## 1. 待测版本

| 项 | 值 |
|---|---|
| F087 | 已合入 `feat/2.5.0-sg`（PR #2831，提交 `ff8c296aaf`）；171 曾按已验收范围通过，仍有未验证项 |
| F088 | PR #2877，分支 `feat/2.5.0-sg-088-abnormal-auto-delete`；并发认领与迁移修复见 PR 最新 commit |
| 迁移 | `v2_6_0_f125_abnormal_auto_delete`＋`v2_6_0_f126_abnormal_auto_delete_claim`（必须先于应用执行） |
| 前端 | 平台管理端构建（异常文件列表/预览弹窗/三语文案） |
| Worker/Beat | 新增 `abnormal_auto_delete_hourly`（每小时 :15）；默认 worker 需在线 |

> 修复已推送到 PR #2877；请在最新 commit 上复测并发重复回收与迁移 update_time 两处。

## 2. 环境与前置检查

1. 迁移已执行，确认列存在：
   `SHOW COLUMNS FROM knowledgefile LIKE 'abnormal_auto_delete_exempt';`
2. 历史豁免已写入：
   `SELECT status, COUNT(*) FROM knowledgefile WHERE deleted_at IS NULL AND status IN (3,6,7) GROUP BY status;`
   抽查这些记录 `abnormal_auto_delete_exempt=1`。
3. 默认 worker 与 Beat 已加载新任务：
   `celery -A bisheng.worker.main inspect registered | grep abnormal_auto_delete`
4. 准备一个可测试知识空间、平台管理员/审计账号；如需多租户，再准备第二个租户。

## 3. 测试数据

- **新终态记录**：测试空间上传加密 PDF、损坏 PDF、内容违规文件；如需“归属已更新”，按测试环境脚本制造 stale membership 记录。
- **时间推进**：为避免真实等待 24h，可在测试库把目标记录 `update_time` 改为 `NOW() - INTERVAL 25 HOUR`；这是测试造数，不是产品行为。
- **历史记录**：取上线前已存在、`abnormal_auto_delete_exempt=1` 的记录，同样把 `update_time` 改老。
- **排除记录**：超时、连接失败、通用 10953、成功文件各一条。
- **保护记录**：带版本链或 MANAGER/分发入口的记录一条（若环境可造）。

## 4. 触发任务

等待 Beat，或手动调用（会把该租户任务投递到 `celery` 队列）：

```bash
celery -A bisheng.worker.main call \
  bisheng.worker.knowledge.abnormal_auto_delete.auto_delete_abnormal_files \
  --kwargs='{"tenant_id":1}'
```

多租户时分别对每个 tenant_id 执行。也可调用根 fanout 验证租户分发：

```bash
celery -A bisheng.worker.main call \
  bisheng.worker.knowledge.abnormal_auto_delete.fanout_abnormal_auto_delete
```

## 5. 验收场景与断言

| ID | 场景 | 步骤 | 通过标准 |
|---|---|---|---|
| AC-F088-01 | 到期移入回收站 | 新终态记录 `update_time=now-25h`；运行任务 | 记录从异常列表/空间移除；`knowledge_recycle_item` 有该 root 的新批次；审计 `abnormal_upload.auto_delete` 结果 `deleted_to_recycle`；可按现有回收站规则恢复 |
| AC-F088-02 | 未满 24h 不删 | `update_time=now-23h`；运行任务 | 记录保留，状态/remark 不变；无删除审计 |
| AC-F088-03 | 历史豁免 | 上线前异常记录（exempt=1）`update_time` 改老；运行任务 | 记录保留；异常列表提示不出现“1个工作日自动删除” |
| AC-F088-04 | 排除项 | 超时、连接失败、10953、成功、非源文件 `update_time` 改老；运行任务 | 均不删除；仍按原规则展示/重试 |
| AC-F088-05 | 关系保护 | 版本链/分发入口记录改老；运行任务 | 跳过并记录日志；不误删、无半删、回收站无异常批次 |
| AC-F088-06 | 多租户隔离 | 两租户各一条到期记录；分别运行任务 | 只处理当前租户；另一租户不变 |
| AC-F088-07 | 幂等/并发 | 两个任务并发处理同一记录；再次运行 | 只有一个任务认领并回收；只一批回收、一条审计；重跑不再删除 |
| AC-F088-08 | 提示一致 | 打开四类＋归属已更新记录预览；打开历史豁免记录 | 前者显示 1 个工作日删除说明；后者显示原因/上传建议但不显示删除说明 |
| AC-F087-01 | 不可解析提示 | 加密/损坏/格式不支持文件打开预览 | 显示对应原因与删除说明；正文可用时同时展示 |
| AC-F087-02 | 违规重试禁用 | 审计页/门户对违规记录单条/批量重试 | 无可用的重试入口；直接调用接口返回 18057 或跳过；状态/原因不变 |
| AC-F087-03 | 非终态 | 超时/通用失败 | 不出现删除提示；仍可重试 |
| AC-F088-09 | 禁用重试悬停提示 | 悬停违规/归属已更新/历史豁免记录的禁用重新解析 | 显示对应原因与删除说明；豁免不显示删除说明；其他记录无提示 |

## 6. 证据要求

每条场景记录：

- 环境与构建：171、commit、迁移版本；
- 文件/租户/知识空间 ID、操作账号；
- 操作前后：`knowledgefile.status`、`remark`、`deleted_at`、`abnormal_auto_delete_exempt`；
- 回收站：`knowledge_recycle_item` 的 `recycle_batch_id`、`recycle_root_id`、`expire_at`；
- 审计：`auditlog` 的 `action`、`target_id`、`metadata`；
- 日志：任务 `scanned/deleted/skipped/failed` 与跳过原因；
- 页面截图/预览弹窗文案。

SQL 示例：

```sql
SELECT id, status, update_time, deleted_at, abnormal_auto_delete_exempt
FROM knowledgefile WHERE id = <file_id>;

SELECT id, recycle_batch_id, recycle_root_id, expire_at, deleted_at
FROM knowledge_recycle_item WHERE recycle_root_id = <file_id> ORDER BY id DESC;

SELECT action, target_id, metadata, create_time
FROM auditlog WHERE action = 'abnormal_upload.auto_delete' AND target_id = '<file_id>';
```

## 7. 已知限制（非缺陷）

- 版本链、`reference_document_id`、MANAGER/分发入口记录按用户决定跳过并记日志，不自动回收；需人工处理。
- 到期后是**移入回收站**，不是立即物理删除；物理清理由现有回收站保留期到期后的任务处理。
- “1个工作日”文案下实际按用户选择的自然 24 小时执行，不跳周末/节假日。
- 历史豁免记录永不自动删除（包括再次终态）；提示已隐藏删除说明。
- 171 已执行旧版 f125 的环境，历史异常行 `update_time` 已被改成部署时间；原值无备份时不可恢复，历史行已豁免仅影响展示/排序。f125 的保留修复只对全新迁移生效；171 复测请重点看 f126 认领和并发。
- 复测重点：并发同一记录只产生一批回收/一条审计；迁移前后历史 `update_time` 不被改写。

## 8. 回报格式

```text
用例 ID：
环境/commit：
前置数据（file_id/tenant_id/space_id）：
步骤：
实际结果（状态/回收站/审计/页面）：
预期对比：通过 / 不通过 / 未验证
证据路径：
备注：
```

缺陷请按需求/用例、版本、环境、步骤、预期与实际、证据回研发；研发修复后在对应项目 test/ 补回归并交付新版本，测试岗位定向复测。
