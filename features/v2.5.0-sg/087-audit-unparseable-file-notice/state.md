# F087 接续状态

- Feature ID：`F087-audit-unparseable-file-notice`
- 更新：2026-12-01
- 当前阶段：**研发完成；171 独立验收按已验收范围通过（含未验证项）**
- 目标版本：未定（`target_release: null`）；当前分支 `dev/2.5.0-sg-lkk1`，基线 `871cbf1d66`

## 产物

| 产物 | 路径 | 状态 |
|---|---|---|
| 需求 | [requirements.md](requirements.md) | v3，需求已闭环（v2 用户确认；v3 按 D-09 扩展） |
| 设计 | [design.md](design.md) | v1.2，用户已确认 v1；v1.1／v1.2 为实施自查补充 |
| 开发用例 | [test-cases.md](test-cases.md) | 定义完成，已执行部分见下 |
| 任务 | [tasks.md](tasks.md) | 计划就绪，实施中 |
| 交接 | [handoff.md](handoff.md) | 已生成 |
| 代码审核 | [reviews/code-review.md](reviews/code-review.md) | 作者自查完成，独立性受限 |
| 独立验收 | [acceptance.md](acceptance.md) | 171 通过（已验收范围），未验证项已列明 |

## 已确认决定

- D-01 提示位置：平台审计页异常文件预览弹窗。
- D-02 删除：本期只展示文案，不实现自动删除。
- D-03 范围：终态异常（加密、结构损坏、格式不支持、内容违规）。
- D-04 原因来源：后端规范化既有错误码，前端按码展示；历史不回溯。
- D-05 触发：终态类别即提示，与正文是否可预览无关。
- D-06/D-08：违规纳入提示，单条／批量不可重新解析；失败／超时重试不变。
- D-07：违规使用「无法使用」措辞。
- D-09：违规不可重试覆盖全部既有入口（审计页和门户空间详情）。

## 已实施

- 后端：失败后结构分类（PDF／现代／老式 Office 的加密与损坏），10958+reason；ETL／PaddleOCR HTTP 415 → 10914；`BaseFilePipeline` 失败钩子在临时目录清理前运行；仅空间源文件启用。
- 后端：审计单条重试违规返回 18057；批量计为未解析；空间批量、带配置重试、平台通用空间重试过滤违规。
- 平台前端：`terminalFailureReason` 类别 helper；预览弹窗提示；违规单条禁用、批量过滤与跳过反馈；三语言文案；违规原因列建议语改为「请上传合规文档」。
- 客户端前端：`isKnowledgeFileReparseRetryable` 排除违规；门户单条／批量／卡片入口随之收敛。

## 验证（2026-12-01）

| 层级 | 命令／范围 | 结果 | 边界 |
|---|---|---|---|
| 后端 | `pytest test/knowledge/test_parse_failure_classification.py test/knowledge/test_abnormal_upload_retry_batch.py test/knowledge/test_space_violation_retry.py test/knowledge/test_source_file_validation.py test/knowledge/test_unreadable_sync_file_cleanup.py test/knowledge/test_etl_failure_remark.py` | 60 passed | 真实加密 PDF／合成加密 OLE／损坏 ZIP；服务层替身；未连真实 MySQL／MinIO／ES／Milvus |
| 平台前端 | `vitest run test/abnormalTerminalNotice.test.tsx test/abnormalPreviewLifecycle.test.ts test/abnormalFilePreview.test.ts test/abnormalUploadAccess.test.ts` | 67 passed | 需 `NODE_OPTIONS=--localstorage-file=...`；不执行浏览器 UI |
| 客户端前端 | `jest src/pages/knowledge/knowledgeUtils.retryable.test.ts` | 4 passed | 纯 helper |
| 客户端前端 | `jest PortalKnowledgeWorkbench.test.tsx -t "reparse action"` | 1 passed | 仅定向用例；该文件其余用例在本机 Node 26 下有基线同样失败 |
| 静态 | `ruff check` / `ruff format --check` 变更文件；`git diff --check`；`arch-guard.sh` | 通过 | 平台 tsc 仅剩既有 TS2802 |

**未执行：** `test_abnormal_upload_flow.py`、`test_abnormal_upload_filter_flow.py`（需 worktree 内不存在的 `config.yaml` 与真实 MySQL）；平台生产构建；真实页面／权限／对象存储。

## 已知缺口与开放事项

- R1：提示承诺「1 个工作日后自动删除」，本期无删除任务（D-02）。交付前必须向业务/测试岗位说明。
- 文件夹重试统计无法区分违规子文件；服务端跳过，界面可能仍显示文件夹重试。
- 老式 doc／ppt 损坏、txt／csv／媒体损坏无可靠结构判定，保持通用失败。
- 普通知识库（非空间）的重试策略未变。
- 平台通用知识库页面与 `process_rebuild_file` 不属于“重新解析”入口，未纳入本次禁用。
- 历史状态 7 若缺少 `sensitive_check` 原因，不显示提示但仍禁用重试。

## 审核与验收

- 代码审核：[reviews/code-review.md](reviews/code-review.md)。无阻塞发现；3 项提醒和 R1 已知缺口。独立评审子代理未在合理时间内返回并被停止，本次为作者自查，独立性受限。
- 提测：[handoff.md](handoff.md)，含证据指纹、运行边界、待验收场景与风险。
- 171 独立验收：[acceptance.md](acceptance.md)。QA 结论为按已验收范围通过、未发现缺陷；AC-01 完整上传链路因 171 解析基础设施问题未执行，预览弹窗最终渲染与删除／筛选／分页／勾选 UI 回归未亲眼确认。
- 自动删除仍为展示缺口（R1），不因验收通过而变为已实现。

## 下一步

- 无待修复缺陷；如预览弹窗点击问题在正常浏览器可复现，由测试岗位复测，研发按证据排查。
- 不自动合并 PR；合并按用户授权处理。
