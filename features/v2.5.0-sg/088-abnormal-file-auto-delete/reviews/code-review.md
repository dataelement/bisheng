# F088 代码审核记录

- 日期：2026-12-03
- 范围：F088 工作区改动（豁免迁移、候选查询、自动删除进回收站、Beat、前端提示）
- 依据：[需求 v1](../requirements.md)、[设计 v1](../design.md)、[用例](../test-cases.md)
- 方式：作者自查＋独立评审 fork（只读复核破坏性路径，分两轮）。2026-12-03 用户将删除语义改为「进回收站」，立即 purge 路径已整体移除，`knowledge_recycle_service.py` 与 `KnowledgeSpaceService.delete_file` 回退到基线；此前针对 purge 的 R-01～R-03 在当前代码中不再存在

## 结论

当前回收站路径**无剩余阻塞发现**。删除只调用现有 `delete_file`，不再立即 purge；真实迁移、24h 任务窗口与回收站恢复/保留期仍待 171 独立验收。

## 独立复核发现与修复

| ID | 级别 | 发现 | 修复 | 复核 |
|---|---|---|---|---|
| R-01～R-03 | 阻塞（已随语义变更移除） | 评审期间发现立即 purge 的错误批次、失败阻塞全局、跨租户重试问题 | 用户改为进回收站后，立即 purge 与相关修改整体回退；当前代码不含这些路径，问题不再适用 | 不适用 |

## 171 首轮验收发现与修复

| ID | 级别 | 发现 | 修复 | 复核 |
|---|---|---|---|---|
| R-04 | 阻塞 | 两个任务并发处理同一记录；行锁在删除前提交，两个都删除成功，产生两批回收/两条审计 | 新增 `abnormal_auto_delete_claimed_at` 与迁移 f126；删除前原子认领（15 分钟 TTL），失败/跳过后释放；并发服务测试与仓库 claim 测试 | 171 复测通过 |
| R-05 | 阻塞 | f125 的 UPDATE 触发 `ON UPDATE CURRENT_TIMESTAMP`，把历史异常行 `update_time` 改成部署时间 | f125 显式写回 `update_time=update_time`；全新 MySQL 8.0 验证通过。171 已执行旧版 f125 的原值无备份时不可恢复，历史行已豁免仅影响展示/排序 | 通过（全新库） |

## 作者自查

- 豁免迁移只标记上线时状态 3/6/7；历史记录永不自动删除。
- 候选查询在 SQL 中排除 `reference_document_id`、`entry_type` 与版本链，避免受保护老记录占满批次；服务层仍二次复核。
- 24h 边界、强制 `require_statuses={3,7}`、删除失败无半删、审计、`auto_delete_exempt` 提示抑制均有测试；删除仅调用现有 `delete_file` 进入回收站。
- 前端三语文案与豁免提示测试通过。

## 验证

- 后端 70 passed（含 F088 16 项、既有异常/回收回归）。
- 平台 72 passed。
- `ruff` 新文件通过、`git diff --check`、`arch-guard.sh` 通过；仅既有 settings RULE-7 警告与旧文件 lint/TS2802。

## 未验证

- MySQL/DM8 实库迁移、真实 24h 任务窗口、回收站恢复/保留期与后续物理清理、多租户实库、版本/分发入口拒绝。
- 独立评审为只读代码复核，不是测试工程师验收签字。

## 2026-12-04 展示改动

作者自查，不是独立评审。对照需求第 8 节：列表三字段、六类拒绝、415 留正文、前端不再映射，与当前代码一致。删除分类和门户不在这次 diff 里。

没有阻塞缺陷。平台 `abnormalTerminalNotice.test.tsx` 已改，本工作区没有 `node_modules`，Vitest 未跑，记为未验证。后端 `test_abnormal_failure_display.py`、`test_abnormal_upload_retry_batch.py`、`test_etl_failure_remark.py` 于 2026-12-04 为 18 passed。

## 2026-12-04 写入时归类

作者自查，不是独立评审。对照需求第 9 节：新失败把句子写入已有 `remark`，旧记录打开列表时用同一函数补，前端没有映射。六类不可重试和自动删除分类没有改。

没有阻塞缺陷。`text_knowledge` 仍写截断后的纯文本，列表打开时归类，写入时没有 `failure_reason`。`remark` 接近 4096 时，多写一句有可能被数据库截断成坏 JSON；本次没有改列长度。后端上述三个测试文件于同日重跑为 20 passed。未连共享 MySQL，未开页面。
