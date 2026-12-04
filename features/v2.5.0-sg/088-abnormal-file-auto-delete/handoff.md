# F088 研发交接 · 2026-12-03

> 2026-12-04 增补在本文第 7 节。自动删除仍以第 1～5 节为准。171 已通过的删除复测不含这次展示改动。

对应 [需求 v2](requirements.md)、[设计](design.md)、[开发用例](test-cases.md)、[状态](state.md)、[验收交接](acceptance-handoff.md)。代码位于分支 `feat/2.5.0-sg-088-abnormal-auto-delete`，基线 `origin/feat/2.5.0-sg` `35b6eebced`，展示改动仍在工作区未提交。

## 交付范围

1. **到期自动删除进回收站**：知识空间异常源文件中，加密／结构损坏／格式不支持／内容违规／归属已更新记录，终态满自然 24 小时后由 hourly 任务删除。
2. **历史保护**：迁移给上线时已有的状态 3/6/7 记录写 `abnormal_auto_delete_exempt=1`，并显式写回原 `update_time`；永不自动删除；只处理上线后新终态记录。
3. **删除链**：先原子认领（`abnormal_auto_delete_claimed_at`，15 分钟 TTL），再复用现有 `KnowledgeSpaceService.delete_file`（版本/分发/收藏/纠错保护），文件移入回收站；物理清理由回收站保留期到期后的现有任务处理。
4. **提示一致**：归属已更新记录增加 1 个工作日删除说明；历史豁免记录不展示删除说明；列表响应新增 `auto_delete_exempt`；不可重试记录「重新解析」按钮悬停显示原因、删除说明和上传要求。
5. **审计与日志**：每次删除写 `abnormal_upload.auto_delete` 审计；任务记录 scanned/deleted/skipped/failed。

## 代码入口

| 区域 | 文件 |
|---|---|
| 豁免/认领列与迁移 | `knowledge/domain/models/knowledge_file.py`、`alembic/versions/v2_6_0_f125_abnormal_auto_delete.py`、`v2_6_0_f126_abnormal_auto_delete_claim.py` |
| 候选/版本检查 | `knowledge_file_repository_impl.py`、`knowledge_file_repository.py` |
| 类别与删除服务 | `knowledge/domain/services/abnormal_auto_delete_service.py` |
| 回收站语义 | 现有 `knowledge_recycle_service`（本特性不立即 purge） |
| Beat/任务 | `worker/knowledge/abnormal_auto_delete.py`、`worker/__init__.py`、`core/config/settings.py` |
| 前端提示 | `AbnormalFilesTab.tsx`、`AbnormalPreviewDialog.tsx`、`abnormal_failure_display.py`、三语 `bs.json`、`API/abnormalUpload.ts`。`remark.ts` 已删除 |

## 发布顺序与配置

1. 先执行 Alembic `f125` 加列并豁免历史异常；确认 `knowledgefile.abnormal_auto_delete_exempt` 存在。
2. 再发布后端/Worker/Beat 与平台前端；Beat 条目 `abnormal_auto_delete_hourly`（每小时 :15）需默认 worker 在线。
3. 无新增配置键；无手动开关。任务首轮先看日志计数与失败原因。

## 开发验证

| 范围 | 结果 | 边界 |
|---|---|---|
| 后端 `test_abnormal_auto_delete.py`、既有异常/回收测试 | 70 passed | 服务层替身、SQLite；真实加密/损坏/违规类别；未连真实 MySQL/DM8 |
| 平台 `abnormalTerminalNotice` 等 3 文件 | 73 passed | 需 Node 26 `--localstorage-file` 工作区；不执行浏览器 |
| 静态 | `ruff` 新文件、`git diff --check`、`arch-guard.sh` 通过 | settings 仅既有 RULE-7 警告；平台 tsc 仅既有 TS2802 |

## 171 独立验收重点

1. **迁移**：加列成功；上线前状态 3/6/7 记录 `abnormal_auto_delete_exempt=1`。
2. **到期前/后**：造新终态记录（加密/损坏/违规/归属已更新），24h 前任务保留；24h 后任务移入回收站；异常列表/预览不可访问、审计存在、可按现有回收站规则恢复。
3. **历史豁免**：历史违规（当前 11 条）与历史失败保持，不删；其提示不展示删除说明。
4. **排除项**：超时、连接失败、通用失败、成功、非源文件不删。
5. **关系保护**：带版本链/分发入口记录跳过并记日志，不误删；写冻结/删除拒绝不产生半删。
6. **多租户**：两个租户只删各自到期记录。
7. **幂等**：两个任务并发处理同一文件时只有一个原子认领成功，只产生一批回收和一条审计；重复运行不再删除。
8. **提示**：四类＋归属已更新显示 1 个工作日说明；历史豁免不显示。

## 已知限制与风险

- **移入回收站可恢复；保留期到期后的物理清理不可逆**；代码回滚不改变已移入回收站的记录，处理依赖迁移豁免、关系保护与审计。
- 版本链/分发入口记录按用户确认“跳过并记日志”，不会自动删除，需人工处理。
- 物理清理由回收站保留期到期后的现有任务处理，不在 24h 任务内立即 purge。
- 历史豁免记录永不自动删（包括再次终态）；提示已隐藏删除说明。
- 用户选择自然 24 小时，不跳过周末/节假日；界面仍按需求文案显示「1个工作日」，实际到期以 24 小时为准。
- 真实 MySQL/DM8 迁移、查询计划、任务窗口、租户隔离与清理链未在开发期验证。
- 171 已执行旧版 f125 的环境，历史异常行 `update_time` 已被改成部署时间；原值无备份时不可恢复（历史行已豁免，仅展示/排序受影响）。

## 7. 2026-12-04 待验收：失败原因与重新解析

待测版本是当前工作区，不是仅 HEAD `a5752ed32c`。无新迁移。

页面：平台「审计管理 → 异常文件」。接口：列表、单条重试、批量重试。新字段 `failure_reason`、`error_message`、`retryable`。拒绝码 18057、18058、18059。

开发侧：2026-12-04 `uv run pytest test/knowledge/test_abnormal_failure_display.py test/knowledge/test_abnormal_upload_retry_batch.py test/knowledge/test_etl_failure_remark.py`，18 passed。未连共享 MySQL，没开页面。平台组件测试未跑。

请按需求第 8 节和用例第 6 节看这些事：

1. 不能再归类的解析服务响应：失败原因「解析服务报错。」，错误信息是原文，按钮可点。
2. 超时、连不上分别写明，不写「解析服务报错。」。
3. 加密、损坏、格式不支持、违规、归属已更新、没有可用文字：按钮灰，悬停是失败原因。直接调重试得到对应错误码，记录不变。
4. 没有可用文字的记录到期后也不要被自动删除。
5. 批量混合时只派发可重试的。
6. 门户空间文件列表与改动前一致。
7. 新的解析服务 415 仍显示格式不支持，错误信息能看到响应正文。

## 8. 2026-12-04 待验收：写入时记下失败原因

第 7 节的页面验收已经通过，不要重测成未测，也不要把本节写进那次通过记录。本节没有新迁移，前端没有改。

开发侧：2026-12-04 `uv run pytest test/knowledge/test_abnormal_failure_display.py test/knowledge/test_abnormal_upload_retry_batch.py test/knowledge/test_etl_failure_remark.py`，20 passed。未连共享 MySQL，没开页面。

请按需求第 9 节和用例第 7 节看这些事：

1. 新的解析失败在 `remark.data.failure_reason` 留下业务句子，`data.exception` 仍是程序原文。
2. 向量库连不上、向量库字段不一致、解析服务连不上、模型欠费、模型配置不可用，各自有对应中文，按钮可点。
3. 没见过的程序错误写「解析过程出现了还没归类的程序错误。」，错误信息是全文。空记录仍是「解析失败。」。
4. 旧记录没有 `failure_reason` 时，打开列表用同一套规则补出，数据库里的 `remark` 不变。
5. 六类不可重试和自动删除范围与第 7 节一致。门户文件列表不读这句。

## 交接结论

171 复测通过两处阻塞（并发只一批回收/一条审计；全新 MySQL f125 保留 update_time）；其余上一轮通过项本轮未重跑。详见 [acceptance.md](acceptance.md)。

实现、定向开发验证与代码审核完成；独立复核曾针对立即 purge 提出的 3 项阻塞已随“改为回收站”移除相关路径，当前回收站路径无阻塞。测试岗位在 171 按上述场景独立验收，不以研发替身结果代替验收结论。未自动合并、部署或发起验收。
