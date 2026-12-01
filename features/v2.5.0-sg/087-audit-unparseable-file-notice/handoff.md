# F087 研发交接 · 2026-12-01

对应 [需求 v3](requirements.md)、[设计 v1.2](design.md)、[开发用例](test-cases.md)、[状态](state.md)。代码位于当前工作区 `dev/2.5.0-sg-lkk1`，基线 `871cbf1d66`；未提交、未构建、未部署，独立验收未执行。

## 交付范围

1. **审计异常文件预览提示**：平台「审计管理 → 异常文件」点击加密／结构损坏／格式不支持／内容违规的文件名，预览弹窗标题下显示：
   - 解析类：「此文件因{加密／文件结构损坏／当前格式不支持}，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。」
   - 违规类：「此文件因内容违规，无法使用。平台将于1个工作日后自动删除文件，请上传合规文档。」
   - 正文可用时照常展示；预览失败时提示不消失；提示不含原始异常、堆栈、路径或命中词。
2. **失败原因规范化**：空间源文件解析失败后做保守结构分类，加密／损坏写 10958＋`data.reason`；解析服务 HTTP 415 写 10914；既有业务错误与内容违规不被覆盖。历史记录不回溯。
3. **违规不可重新解析（全入口）**：
   - 审计页单条禁用、批量过滤并反馈跳过数量。
   - 门户空间详情单条／批量／文件夹批量／带配置重试不再处理违规文件。
   - 服务端审计单条返回 18057；批量计为未解析；空间批量、带配置重试与平台通用空间重试过滤违规；均不派发、不改状态、不清空原因。
4. **文案与本地化**：新增键已写入 zh-Hans／en-US／ja；违规列表原因的建议语改为「请上传合规文档」。

## 代码入口

| 区域 | 文件 |
|---|---|
| 结构分类 | `src/backend/bisheng/knowledge/domain/services/knowledge_source_file_validation.py` |
| 失败钩子 | `src/backend/bisheng/knowledge/rag/base_file_pipeline.py`、`knowledge_file_pipeline.py` |
| 空间源文件启用 | `src/backend/bisheng/api/services/knowledge_imp.py`（含 415 规范化） |
| 审计重试 | `src/backend/bisheng/knowledge/domain/services/abnormal_upload_service.py`、错误码 18057 |
| 门户重试 | `knowledge_space_service.py`、`knowledge_service.py` |
| 审计前端 | `LogPage/abnormalUpload/{remark.ts,AbnormalPreviewDialog.tsx,AbnormalFilesTab.tsx}` |
| 门户前端 | `pages/knowledge/knowledgeUtils.ts` |
| 文案 | `platform/public/locales/{zh-Hans,en-US,ja}/bs.json` |

**接口契约不变**：审计列表已有 `status`、`remark`；预览 GET 不变；新增错误码 18057 仅用于违规重试拒绝。无数据库迁移、无配置键、无新依赖。

## 开发验证

证据指纹（变更源文件、测试文件按路径排序后逐个 SHA-256，再对清单摘要）：`939aca4bc0287202095fc9a435e2314b83be809779d872009fd25cdf18d8c455`。

| 运行 | 命令／范围 | 结果 | 真实／替身边界 |
|---|---|---|---|
| 后端分类与回归 | `pytest test/knowledge/test_parse_failure_classification.py test/knowledge/test_abnormal_upload_retry_batch.py test/knowledge/test_space_violation_retry.py test/knowledge/test_source_file_validation.py test/knowledge/test_unreadable_sync_file_cleanup.py test/knowledge/test_etl_failure_remark.py` | 60 passed | 真实加密 PDF、合成加密 OLE、损坏 ZIP、有效文件；服务层与 SQLite／替身；未连真实 MySQL／MinIO／ES／Milvus |
| 后端 415 映射 | 包含在上述运行中 | 3 passed（该文件） | 纯错误码映射 |
| 平台前端 | `vitest run test/abnormalTerminalNotice.test.tsx test/abnormalPreviewLifecycle.test.ts test/abnormalFilePreview.test.ts test/abnormalUploadAccess.test.ts` | 67 passed | 需 `NODE_OPTIONS=--localstorage-file=...`（Node 26）；组件／函数层，不执行浏览器 UI |
| 客户端 helper | `jest src/pages/knowledge/knowledgeUtils.retryable.test.ts` | 4 passed | 纯函数 |
| 客户端门户入口 | `jest PortalKnowledgeWorkbench.test.tsx -t "reparse action"` | 1 passed | 仅定向用例；同文件其余用例在本机 Node 26 下有基线同样失败 |
| 静态 | `ruff check`／`ruff format --check` 变更文件、`git diff --check`、`scripts/arch-guard.sh` | 通过 | 平台 tsc 仅余既有 `TS2802` |

环境说明：后端使用主 checkout 的 Python 3.10 虚拟环境（worktree 的 `uv` 会尝试 3.14 且 `onnxruntime` 无 wheel）；前端临时软链主 checkout 的同版本 `node_modules`，验证后移除。详见 tasks.md 实际偏差记录。

**未执行：** `test_abnormal_upload_flow.py`／`test_abnormal_upload_filter_flow.py`（需 worktree 内不存在的 `config.yaml` 与真实 MySQL）、平台／客户端生产构建、真实页面与真实对象存储。

## 测试岗位待验收场景

1. 真实上传加密 PDF、加密 Office、损坏 PDF／Office、当前不支持格式；审计页出现对应提示，原因与文案正确；正文可读时同时显示。
2. 超时、解析服务异常、未知异常、空正文、历史未归类记录：不出现本提示；失败／超时仍可重试。
3. 内容违规：审计页提示「无法使用」；单条重试不可用；批量跳过并反馈；门户空间详情单条／批量／文件夹批量均无可用的违规重试；直接调用接口无派发、原原因与状态不变。
4. 三种语言文案；无正文权限时提示与正文的边界；打开／关闭／切换同名文件不串提示。
5. 删除按钮、筛选、分页、勾选与 F086 预览行为不变。
6. **未实现删除**：不要在验收中期待文件在 1 个工作日后被自动删除；该文案是已确认的展示项，R1 缺口由业务确认。

## 已知风险与缺口

- **R1**：提示承诺「1 个工作日后自动删除」，平台无对应任务；本期按用户决定只展示文案。
- 文件夹重试统计无法区分违规子文件；服务端跳过，界面可能仍显示入口（设计 Q2）。
- 老式 doc／ppt 损坏、txt／csv／媒体损坏无可靠结构判定，保持通用失败（设计 Q3）。
- 历史状态 7 若缺 `sensitive_check` 原因，不显示提示但仍禁用重试（设计 Q4）。
- 普通知识库（非空间）重试策略不变；`process_rebuild_file` 与纠错派发不属于“重新解析”入口，未纳入禁用（设计 Q5 边界）。
- 平台前端 tsc 的既有 `TS2802` 未在本次修复。

## 独立验收结果（171，2026-12-01）

QA 结论：**按已验收范围通过，未发现缺陷**。已验证 AC-05 违规重试禁用、AC-01 分类器 live、AC-07 三语文案、AC-09 无自动删除、helper 与数据／页面渲染。未验证：AC-01 完整上传链路（171 解析基础设施 ES cluster_block、模型密钥问题）、预览弹窗最终渲染与删除／筛选／分页／勾选 UI 回归（自动化点击未弹出弹窗，疑为点击目标问题）。详见 [acceptance.md](acceptance.md)。

## 交接结论

研发实现、定向开发验证、静态检查与代码审核（作者自查）完成；无阻塞发现，R1 为已接受的高影响业务缺口。独立评审子代理未在合理时间内返回并被停止，审核独立性受限，已在[审核记录](reviews/code-review.md)说明。研发入口以「研发完成，待独立验收」结束。测试岗位按上述场景在独立验收工程补充 UI／真实环境用例，不使用本研发测试或替身冒充验收。
