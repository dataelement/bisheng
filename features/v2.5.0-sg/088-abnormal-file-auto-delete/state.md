# F088 接续状态

- Feature ID：`F088-abnormal-file-auto-delete`
- 更新：2026-12-04
- 阶段：自动删除和第 8 节展示已在 171 验收。第 9 节写入时归类已实现，研发完成，待独立验收。第 9 节不改写已通过的 171 记录。
- 基线：`origin/feat/2.5.0-sg`，`35b6eebced`；分支 `feat/2.5.0-sg-088-abnormal-auto-delete`

## 产物

| 产物 | 路径 | 状态 |
|---|---|---|
| 需求 | requirements.md | v3。第 8 节已验收；第 9 节为写入时归类 |
| 设计 | design.md | 第 12 节为写入时归类。删除设计和第 11 节仍有效 |
| 开发用例 | test-cases.md | 第 7 节已在本地执行；页面未跑 |
| 任务 | tasks.md | 实施完成 |
| 交接 | [handoff.md](handoff.md) | 已生成 |
| 验收交接 | [acceptance-handoff.md](acceptance-handoff.md) | 已生成（供验收 bot） |
| 独立验收 | [acceptance.md](acceptance.md) | 171 复测通过；另有未验证项 |
| 审核 | [reviews/code-review.md](reviews/code-review.md) | 完成（回收站路径无阻塞；purge 相关发现已随语义变更移除） |

## 已确认决定

- D-01 软删除进回收站（复用现有删除/恢复链），不立即物理清理。
- D-02 四类删除提示记录＋归属已更新记录。
- D-03 自然 24 小时，不跳过周末/节假日。
- D-04 只处理上线后新产生的终态记录；上线前异常记录豁免。
- 关系保护：版本链/分发入口记录跳过并记日志。

## 已实施

- `knowledgefile.abnormal_auto_delete_exempt` 列＋迁移 `f125`＋`f126`；上线时状态 3/6/7 全部豁免。
- 候选查询：源文件、状态 3/7、未豁免、到期、非分发/版本链。
- 删除服务：类别识别、原子认领、行锁复核、现有 delete_file、移入回收站、释放认领、审计。
- Beat：hourly 根 fanout ＋ 租户任务；`celery` 队列。
- 前端：归属已更新提示＋删除说明；历史豁免记录不展示删除说明；列表 API 增加 `auto_delete_exempt`。

## 验证

| 范围 | 命令 | 结果 |
|---|---|---|
| 后端 | `pytest test/knowledge/test_abnormal_auto_delete.py test/knowledge/test_abnormal_upload_retry_batch.py test/knowledge/test_knowledge_recycle_bin.py test/knowledge/test_source_file_validation.py test/knowledge/test_unreadable_sync_file_cleanup.py` | 70 passed |
| 平台 | `vitest run test/abnormalTerminalNotice.test.tsx test/abnormalPreviewLifecycle.test.ts test/abnormalFilePreview.test.ts` | 73 passed |
| 静态 | `ruff` 新文件、`git diff --check`、`arch-guard.sh` | 通过（仅既有 settings RULE-7 警告） |
| 第 9 节 | `pytest test/knowledge/test_abnormal_failure_display.py test/knowledge/test_abnormal_upload_retry_batch.py test/knowledge/test_etl_failure_remark.py` | 20 passed。未连共享 MySQL，未开页面 |

**未验证：** DM8、回收站保留期到期后的物理删除、上一轮其余通过项本轮未重跑、171 旧 f125 覆盖的时间不可恢复。

## 风险与开放

- 版本链/分发入口记录被跳过，不会自动删除；人工处理。
- 物理清理由回收站保留期到期后的现有任务处理，不在 24h 任务内 purge。
- 上线前异常记录永不自动删；其提示已隐藏删除说明。
- 真实迁移、任务窗口、清理链需 171 独立验收。
- 代码审核完成。171 首轮验收发现并发重复回收和 f125 覆盖历史 update_time；已用原子认领/f126 与 f125 写回修复，复测通过。

## 下一步

1. 测试岗位按 handoff 第 8 节验收写入时归类。已通过的自动删除和第 7 节展示不用重写成未测。
2. 不自动合并或部署。
