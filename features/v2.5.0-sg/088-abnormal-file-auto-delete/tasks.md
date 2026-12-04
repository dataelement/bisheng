# F088 实施计划与完成记录

- 依据：[需求 v1](requirements.md)、[设计 v1](design.md)、[用例](test-cases.md)
- 状态：**自动删除和 T7 展示已在 171 验收。T8 写入时归类已实现，页面未验收。**
- 基线：`origin/feat/2.5.0-sg`，`35b6eebced`

| ID | 任务 | 依赖 | 验证 | 状态 |
|---|---|---|---|---|
| T1 | 新增豁免/认领列、迁移、模型与测试表结构；候选查询 | 无 | 迁移审查；`knowledgefile` 测试表可插入；既有 recycle 测试 | [x] |
| T2 | 类别 helper、自动删除服务、原子认领、移入回收站、审计 | T1 | `test_abnormal_auto_delete.py` 16 passed | [x] |
| T3 | Beat 根 fanout、租户任务、celery 队列注册；并发认领回归 | T1/T2 | 代码审查；任务导入/编译 | [x] |
| T4 | 归属已更新列表/弹窗提示、三语文案 | 无 | 平台 Vitest 28 passed（合计 72） | [x] |
| T5 | 静态检查、回归、代码审核、提测 | T1～T4 | 见下 | [x] |
| T6 | 不可重试记录「重新解析」悬停提示与三语文案 | T4 | 平台 Vitest 29 passed（合计 73） | [x] |
| T7 | 列表返回失败原因、错误信息、能否重新解析；六类审计重试拒绝；新的 415 保留正文 | 需求第 8 节 | 后端 18 passed。平台 Vitest 未跑 | [x] 171 页面已验收 |
| T8 | 新失败写入 `remark.data.failure_reason`；旧记录按组件和种类补原因 | 需求第 9 节 | 后端 20 passed。未开页面 | [ ] 页面未验收 |

## 完成证据

- 后端：`pytest test/knowledge/test_abnormal_auto_delete.py` 16 passed；含既有异常/回收/源文件校验回归共 70 passed。
- 平台：`vitest run test/abnormalTerminalNotice.test.tsx test/abnormalPreviewLifecycle.test.ts test/abnormalFilePreview.test.ts` 73 passed。
- 静态：`ruff check` 新文件通过；`git diff --check`；`arch-guard.sh` 仅既有 settings RULE-7 警告。
- 未验证：MySQL/DM8 实库迁移、真实 24h 任务窗口、回收站恢复/保留期与后续物理清理、租户隔离实库、版本/分发入口拒绝。
- 代码审核：[reviews/code-review.md](reviews/code-review.md)；171 首轮发现并发重复回收与迁移覆盖 update_time，已修复；171 复测通过（见 acceptance.md）。

## 实际偏差

- 为兼容测试 SQLite 固定表结构，同步在 `test/fixtures/table_definitions.py` 增加豁免列。
- 关系保护记录按用户确认“跳过并记日志”，不扩展服务 DI 强删。
- 本特性只移入回收站；物理清理由现有回收站保留期任务处理，不在 24h 任务内 purge。
