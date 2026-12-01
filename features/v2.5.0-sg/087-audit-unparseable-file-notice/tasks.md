# F087 实施计划

- Feature ID：`F087-audit-unparseable-file-notice`
- 计划版本：v1（2026-12-01）
- 依据：已确认[需求 v3](requirements.md)、[设计 v1](design.md)、[开发用例](test-cases.md)
- 状态：**实施完成，研发完成待独立验收**
- 终点：编码、开发验证、代码审核、提测材料；“研发完成，待独立验收”后结束，不自动发起验收

## 任务

| ID | 行为目标 | 需求／设计依据 | 依赖 | 修改边界 | 验证与命令 | 状态 |
|---|---|---|---|---|---|---|
| T1 | 空间源文件解析失败后，把加密／结构损坏规范化为 10958+reason；既有业务错误与内容违规不被覆盖 | REQ-01、REQ-04 前置；设计 §4.1、§6.5、§6.6 | 无 | `knowledge_source_file_validation.py`、`base_file_pipeline.py`、`knowledge_file_pipeline.py`、`knowledge_imp.py`；不改变 F079 条件、状态枚举、接口 | 扩展 `test_source_file_validation.py`，新增分类器与钩子测试：`cd src/backend && uv run pytest test/knowledge/test_source_file_validation.py test/knowledge/test_parse_failure_classification.py`；覆盖 TC-BE-01～13 | [x] |
| T2 | 审计单条／批量重试拒绝违规，且无派发、无状态／原因变化 | REQ-04、AC-05；设计 §4.3、§6.4 | 无（可独立于 T1） | `abnormal_upload_service.py`、`common/errcode/knowledge_space.py`；不改列表准入与删除集合 | 扩展 `test_abnormal_upload_retry_batch.py`，新增单条拒绝与批量计数：`cd src/backend && uv run pytest test/knowledge/test_abnormal_upload_retry_batch.py`；覆盖 TC-BE-20、21、25 | [x] |
| T3 | 门户空间单条／批量／带配置重试与平台通用空间重试不再处理违规文件 | REQ-04、AC-05；设计 §4.3、§6.4 | 无 | `knowledge_space_service.py`、`knowledge_service.py`；不改普通知识库行为与既有重试状态判断 | 新增 `test_space_violation_retry.py`：`cd src/backend && uv run pytest test/knowledge/test_space_violation_retry.py`；覆盖 TC-BE-22～26 | [x] |
| T4 | 审计预览弹窗显示终态原因与删除说明；违规单条禁用、批量过滤并反馈；三语言文案完整 | REQ-02、REQ-03、REQ-04、AC-02～08；设计 §4.2、§6.2、§6.3 | T1 的 `remark` 契约、T2 的接口行为 | `remark.ts`、`AbnormalPreviewDialog.tsx`、`AbnormalFilesTab.tsx`、平台三个 `bs.json`；不改 F086 请求与渲染契约 | 新增 `test/abnormalTerminalNotice.test.ts` 等，扩展 `abnormalPreviewLifecycle`：`cd src/frontend/platform && npx vitest run test/abnormalTerminalNotice.test.ts test/abnormalPreviewLifecycle.test.ts`；覆盖 TC-FE-01～10 | [x] |
| T5 | 门户空间详情的单条／批量／文件夹重试入口不再对违规文件可用 | REQ-04、AC-05；设计 §6.4 | T3 的服务端兜底 | `knowledgeUtils.ts`；必要时对应组件测试；不改其他状态判断与删除／预览 | 新增 helper 与组件用例：`cd src/frontend/client && npx jest --ci src/pages/knowledge/knowledgeUtils.retryable.test.ts`；覆盖 TC-FE-20～22 | [x] |
| T6 | 回归、静态检查、代码审核与提测材料；登记已知缺口（文案承诺删除但未实现） | AC-09、R1；工作流交接规则 | T1～T5 | 测试与文档；不改应用范围 | 后端既有 `test_abnormal_upload_*`、`test_unreadable_sync_file_cleanup`、`test_source_file_validation`；平台既有 `abnormalPreview*`、`abnormalUploadAccess`；客户端相关 helper 测试；`ruff format/check`、TypeScript 定向检查；按 sdd-review-code 审核；覆盖 TC-REG-01～03 | [x] |

## 依赖与顺序

- T1、T2、T3 可并行；T4 依赖 T1 契约，界面可在 T2/T3 完成后联调；T5 依赖 T3 的兜底行为。
- T6 依赖全部实施任务与测试完成。

## 验证与证据

- 开发期：真实加密 PDF、合成加密 OLE、损坏 ZIP、有效文件、超时／服务异常替身；服务层 SQLite／替身；平台与客户端 Vitest／Jest；不执行浏览器 UI 与真实全栈。
- 每个任务记录执行命令、结果、真实／替身边界；失败或未执行不得勾选完成。
- 真实环境上传、权限、门户页面与对象存储由测试岗位独立验收，交接材料列出场景与缺口。

## 完成证据

| 任务 | 证据 | 结果 |
|---|---|---|
| T1 | 后端定向用例（分类／钩子／既有同步校验清理） | 通过；真实加密 PDF、合成加密 OLE、损坏 ZIP、有效文件；未知／超时不被归类 |
| T2 | `test_abnormal_upload_retry_batch.py` 新增违规单条／批量用例 | 通过；18057、无派发、状态与原因不变 |
| T3 | `test_space_violation_retry.py` | 通过；空间批量／文件夹／带配置／平台空间重试均过滤违规 |
| T4 | `test/abnormalTerminalNotice.test.tsx` 等 4 文件 | 67 passed；helper、弹窗、重试入口、三语言 |
| T5 | `knowledgeUtils.retryable.test.ts`、门户定向用例 | 4 + 1 passed |
| T6 | [代码审核记录](reviews/code-review.md)、[交接](handoff.md) | 无阻塞；独立复核未完成，独立性受限 |

证据指纹与运行环境见 [handoff.md](handoff.md)。

## 实际偏差记录

- 2026-12-01：worktree 内 `uv run` 自动创建 Python 3.14 虚拟环境，`onnxruntime` 无对应 wheel；改用主 checkout 的 Python 3.10 虚拟环境运行后端测试（项目导入仍指向本 worktree 代码）。
- 2026-12-01：前端 worktree 未安装 `node_modules`；临时软链主 checkout 的同版本依赖（package.json／lockfile 一致）执行 Vitest／Jest，验证后移除软链。
- 2026-12-01：本机 Node 26 默认不提供 `localStorage`，既有平台测试在默认参数下失败；使用 `NODE_OPTIONS=--localstorage-file=...` 后既有预览用例通过，未修改应用代码或测试配置。
- 2026-12-01：实施自查发现 ETL4LM／PaddleOCR 返回 HTTP 415 时仍写 10953，无法覆盖“格式不支持”。补充 `_etl_failure_remark` 将 415 规范为 10914，并增加 `test_etl_failure_remark.py`；设计登记为 v1.1。
- 2026-12-01：门户既有 `PortalKnowledgeWorkbench` 断言“违规文件显示重新解析”与已确认 REQ-04 冲突，按新规则改为不显示；其余该文件用例在本机 Node 26 下存在基线同样失败的既有用例（已在主 checkout 复核），不计为本次回归。
- 2026-12-01：`test_abnormal_upload_flow.py`／`test_abnormal_upload_filter_flow.py` 需要 worktree 内不存在的 `bisheng/config.yaml` 与真实 MySQL；本机未执行，保留为环境缺口。
