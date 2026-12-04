# F087 开发验证用例

- Feature ID：`F087-audit-unparseable-file-notice`
- 文档版本：用例 v1（2026-12-01）
- 用途：研发开发期验证（单元／服务层／非 UI 功能）
- 依据：[需求 v3](requirements.md) REQ-01～04、AC-01～09；[设计 v1](design.md)
- 岗位／工程：研发；后端 `src/backend/`（`uv run pytest`）、平台前端 `src/frontend/platform/`（Vitest）、客户端前端 `src/frontend/client/`（Vitest）
- 阶段／环境：开发期隔离验证；不执行浏览器 UI、真实 MinIO／Milvus／ES／OpenFGA 或部署 E2E
- 状态：**用例定义完成；开发层定向执行结果见 [handoff.md](handoff.md) 与 [state.md](state.md)，真实环境项待独立验收**

目录：1 覆盖概览／2 用例清单／3 异常与边界专项／4 自动化可行性／5 数据字典与公共准备。

## 1. 用例覆盖概览

| 功能点／REQ／AC | 正常 | 异常 | 边界 |
|---|---|---|---|
| REQ-01 解析失败分类／AC-01 | TC-BE-01、TC-BE-03、TC-BE-05 | TC-BE-02、TC-BE-04、TC-BE-06、TC-BE-07、TC-BE-14 | TC-BE-08、TC-BE-09、TC-BE-10、TC-BE-11 |
| REQ-02 弹窗提示／AC-02、AC-03、AC-04、AC-06、AC-08 | TC-FE-02、TC-FE-03 | TC-FE-04、TC-FE-10 | TC-FE-05、TC-FE-09 |
| REQ-03 文案与本地化／AC-07 | TC-FE-08 | — | — |
| REQ-04 违规不可重试／AC-05 | TC-BE-20、TC-BE-22、TC-BE-23、TC-BE-24、TC-FE-06、TC-FE-07、TC-FE-20 | TC-BE-21、TC-BE-25 | TC-BE-26、TC-FE-21 |
| AC-09 不实现删除 | TC-BE-27 | — | — |

> 每个 AC 至少有一个研发层用例；真实加密／损坏文件上传后的页面提示、真实权限、真实对象存储与门户 UI 由测试岗位独立验收，不在本表执行。

## 2. 用例清单

### 2.1 后端：解析失败分类（REQ-01）

| ID | 标题 | 优先级 | 类型 | 关联需求 | 前置条件 | 步骤 | 测试数据 | 预期结果 |
|---|---|---|---|---|---|---|---|---|
| TC-BE-01 | 加密 PDF 解析失败时写入 10958/encrypted | P0 | 异常 | REQ-01、AC-01 | 启用空间源文件分类；真实临时 PDF；管道在解析失败后调用分类器 | 1. 用 D-PDF-ENC 走空间源文件解析失败路径；2. 读取记录 `status`、`remark` | D-PDF-ENC | 状态=3；`status_code=10958`；`data.reason=encrypted`；不写入 10953 |
| TC-BE-02 | 损坏 PDF 解析失败时写入 10958/damaged | P0 | 异常 | REQ-01、AC-01 | 同上 | 1. 用 D-PDF-BAD 走失败路径；2. 读取 `remark` | D-PDF-BAD | 状态=3；`status_code=10958`；`data.reason=damaged` |
| TC-BE-03 | 加密 Office 容器被识别为 encrypted | P0 | 异常 | REQ-01、AC-01 | 同上 | 1. 分别用 D-OFF-ENC 的 docx／xlsx／pptx 走失败路径；2. 读取 `remark` | D-OFF-ENC | 三份均为状态 3、10958、`reason=encrypted` |
| TC-BE-04 | 损坏 Office 包被识别为 damaged | P0 | 异常 | REQ-01、AC-01 | 同上 | 1. 分别用 D-OFF-BAD-A／B／C 走失败路径；2. 读取 `remark` | D-OFF-BAD-A/B/C | 均为状态 3、10958、`reason=damaged` |
| TC-BE-05 | 有效文件不被误分类 | P0 | 边界 | REQ-01、AC-01 | 同上 | 1. 用 D-PDF-OK 与 D-OFF-OK 走成功解析；2. 检查记录 | D-PDF-OK、D-OFF-OK | 状态=2；不存在 10958；分类器对二者返回空 |
| TC-BE-06 | 格式不支持错误不被改成损坏 | P0 | 异常 | REQ-01、AC-01 | 同上 | 1. 触发 D-UNSUPPORTED 的 10914；2. 读取 `remark` | D-UNSUPPORTED | 状态=3；`status_code=10914`；未被 10958 覆盖 |
| TC-BE-07 | 内容违规错误不被改成损坏 | P0 | 异常 | REQ-01、AC-05 | 同上 | 1. 用 D-VIOLATION 触发内容安全检查；2. 读取状态与 `remark` | D-VIOLATION | 状态=7；`reason=sensitive_check`；未出现 10958 |
| TC-BE-08 | 超时／服务异常／未知异常不归类 | P0 | 异常 | REQ-01、AC-03 | 同上 | 1. 分别注入 D-TIMEOUT、D-SERVICE、D-UNKNOWN；2. 读取 `remark` | D-TIMEOUT、D-SERVICE、D-UNKNOWN | 状态=3／6；保持原 10953 或超时原因；无 10958；分类器返回空 |
| TC-BE-09 | 普通知识库不启用新分类 | P0 | 边界 | REQ-01、AC-01 | 非空间知识库；同一损坏文件 | 1. 走普通知识库解析失败；2. 读取 `remark` | D-PDF-BAD | 保持既有 10953；不因本次分类改变普通库行为 |
| TC-BE-10 | 分类钩子不触发同步文件自动删除扩展 | P0 | 边界 | REQ-01、AC-01、F079 | 非同步、非空间或同步但不可删除的失败文件 | 1. 触发对应失败；2. 检查文件记录与对象 | D-PDF-BAD | 非同步文件不被 F079 清理；同步文件清理判断仍要求原有条件 |
| TC-BE-11 | 文件缺失／I-O 错误不归类且不掩盖原异常 | P1 | 边界 | REQ-01、INV-F087-1 | 分类器输入不存在路径或不可读文件 | 1. 调用分类器；2. 观察原解析异常 | D-MISSING | 分类器返回空；原失败原因保留；日志有分类器异常记录 |
| TC-BE-12 | 超预算文件不因预算误判为损坏 | P1 | 边界 | REQ-01、INV-F087-1 | 超过校验预算的 Office 包 | 1. 降低预算参数后调用分类器；2. 观察结果 | D-LARGE | 返回空；不产生 10958 |
| TC-BE-13 | 分类在临时文件清理前执行 | P0 | 功能 | REQ-01、INV-F087-1 | 失败管道设置分类钩子，记录分类时原件是否存在 | 1. 触发失败；2. 断言分类器收到存在的路径 | D-PDF-BAD | 分类时文件存在；管道结束后临时目录已清理；无句柄泄漏 |
| TC-BE-14 | 解析服务 415 规范为格式不支持 | P0 | 异常 | REQ-01、AC-01 | 构造 ETL4LM／解析服务返回 415 的异常 | 1. 调用失败原因规范化；2. 读取错误码 | D-ETL-415 | `status_code=10914`；超时仍为 10915；其他服务端错误仍为 10953 |

### 2.2 后端：违规重试（REQ-04）

| ID | 标题 | 优先级 | 类型 | 关联需求 | 前置条件 | 步骤 | 测试数据 | 预期结果 |
|---|---|---|---|---|---|---|---|---|
| TC-BE-20 | 审计单条重试违规被拒绝且无副作用 | P0 | 异常 | REQ-04、AC-05 | 违规记录；重试派发替身记录调用 | 1. 调用 `AbnormalUploadService.retry`；2. 检查异常、状态、`remark`、派发记录 | D-VIOLATION | 抛 `KnowledgeFileViolationRetryForbiddenError`（18057）；状态仍 7；`remark` 与命中词不变；无派发 |
| TC-BE-21 | 审计批量重试只派发非违规条目 | P0 | 异常 | REQ-04、AC-05 | 同批含违规、失败、超时记录 | 1. 调用 `retry_batch([违规, 失败, 超时])`；2. 检查计数与派发 | D-BATCH-MIX | 返回 `retried=2, failed=1`；只派发失败与超时 ID；违规状态/原因不变 |
| TC-BE-22 | 空间批量重试排除违规（含文件夹展开） | P0 | 异常 | REQ-04、AC-05 | 空间内含违规子文件与失败子文件的文件夹；批量接口 | 1. 选择文件夹与违规文件调用 `batch_retry_failed_files`；2. 检查派发与状态 | D-SPACE-BATCH | 违规文件未进入派发；失败子文件正常；违规状态与原因不变 |
| TC-BE-23 | 空间带配置重试过滤违规 | P0 | 异常 | REQ-04、AC-05 | 请求同时包含违规与失败文件 | 1. 调用 `retry_space_files`；2. 检查处理集合与派发 | D-SPACE-RETRY | 违规文件不进入处理；失败文件按原配置重试；违规原因不变 |
| TC-BE-24 | 平台通用重试不能绕过空间违规限制 | P0 | 安全 | REQ-04、AC-05 | 空间知识库与违规文件 | 1. 通过 `KnowledgeService.retry_files` 提交违规文件；2. 检查派发 | D-VIOLATION | 空间违规文件被过滤；普通知识库同状态文件行为不变 |
| TC-BE-25 | 直接调用各重试接口不能派发违规 | P0 | 安全 | REQ-04、AC-05 | 绕过前端，直接调用审计单条／批量、空间批量／带配置接口 | 1. 分别提交违规 ID；2. 检查任务派发与记录 | D-VIOLATION | 审计单条 18057；批量计失败或跳过；空间接口不派发；状态与原因不变 |
| TC-BE-26 | 失败／超时重试行为不变 | P0 | 边界 | REQ-04、INV-F087-4 | 失败与超时记录（无违规） | 1. 从各入口重试；2. 检查状态与派发 | D-FAILED、D-TIMEOUT | 原入口均正常派发；状态与现有逻辑一致 |
| TC-BE-27 | 本期不新增删除或保留期机制 | P1 | 兼容 | AC-09、R1 | 代码检索与配置检查 | 1. 检索新增定时任务／删除接口／保留期配置；2. 对比基线 | 基线代码 | 无新增删除任务、删除入口或保留期；提示文案不改变任何清理行为 |

### 2.3 平台前端：提示与重试入口（REQ-02、REQ-03、REQ-04）

| ID | 标题 | 优先级 | 类型 | 关联需求 | 前置条件 | 步骤 | 测试数据 | 预期结果 |
|---|---|---|---|---|---|---|---|---|
| TC-FE-01 | 类别 helper 只按结构化证据返回 | P0 | 功能 | REQ-01、INV-F087-1 | 引入 `terminalFailureReason` | 1. 输入 D-REMARK 各行；2. 断言返回值 | D-REMARK | 本行是 2026-12-01 基线。`remark.ts` 已删除，当前预期改到 [F088 用例第 6 节和第 7 节](../088-abnormal-file-auto-delete/test-cases.md)，不要再跑本 helper |
| TC-FE-02 | 弹窗按类别展示中文提示且不含内部异常 | P0 | 功能 | REQ-02、REQ-03、AC-02、AC-07 | 渲染 `AbnormalPreviewDialog`，行数据为 D-ROW-ENC／DAM／UNSUP／VIO | 1. 渲染；2. 读取提示文本 | D-ROW-* | 四类分别匹配中文模板；不包含 `remark.data.exception`、堆栈、路径或命中词 |
| TC-FE-03 | 提示与正文／预览失败共存 | P0 | 功能 | REQ-02、AC-02 | 同上，预览请求分别返回可用源与失败 | 1. 打开弹窗；2. 检查提示与正文区域 | D-ROW-ENC | 有源时提示+正文；失败时提示+现有失败反馈；提示不消失 |
| TC-FE-04 | 非终态记录不显示提示 | P0 | 异常 | REQ-02、AC-03 | 行数据为状态 3 的 10953、状态 6、状态 7 非 sensitive_check | 1. 渲染；2. 查询提示 | D-ROW-GENERIC、D-ROW-TIMEOUT、D-ROW-VIO-LEGACY | 无提示；原因展示与现状一致 |
| TC-FE-05 | 切换／关闭记录不串提示 | P0 | 边界 | REQ-02、AC-08 | 先打开 A（加密），关闭后打开 B（正常失败）；B 后可再开 A | 1. 连续打开关闭；2. 检查提示与正文 | D-ROW-ENC、D-ROW-GENERIC | 每次只显示当前记录提示；迟到响应不改变当前提示 |
| TC-FE-06 | 违规单条重试入口不可用 | P0 | 功能 | REQ-04、AC-05 | 渲染异常文件表，含违规与失败行 | 1. 查找违规行重新解析按钮；2. 查找失败行按钮 | D-ROW-VIO、D-ROW-FAILED | 违规按钮 disabled 且有禁用说明；失败行可用；删除均可用 |
| TC-FE-07 | 违规批量重试被过滤并反馈 | P0 | 功能 | REQ-04、AC-05 | 选中违规+失败+超时；请求替身记录调用 | 1. 点击批量解析；2. 检查请求 ID 与提示 | D-BATCH-MIX | 只提交失败+超时；提示跳过数量；全部违规时不发请求并提示 |
| TC-FE-08 | 三语言键完整且中文逐字 | P0 | 功能 | REQ-03、AC-07 | 读取三个 `bs.json` | 1. 检查键存在；2. 比对中文原文 | locale 文件 | 所有新增键存在；zh-Hans 与模板逐字一致；无未翻译占位 |
| TC-FE-09 | 提示不产生额外请求或列表副作用 | P0 | 功能 | REQ-02、AC-08 | 请求替身记录预览与列表调用 | 1. 打开提示、关闭；2. 检查请求与列表状态 | D-ROW-ENC | 不新增请求；不刷新列表、不改变筛选／分页／勾选 |
| TC-FE-10 | 历史不可解析记录保持现状 | P1 | 边界 | REQ-02、AC-06 | 行 `remark` 为空、非 JSON、未知码 | 1. 渲染；2. 检查提示与原因 | D-ROW-HISTORY | 无提示；现有原因展示不变 |

### 2.4 客户端前端：门户重试入口（REQ-04）

| ID | 标题 | 优先级 | 类型 | 关联需求 | 前置条件 | 步骤 | 测试数据 | 预期结果 |
|---|---|---|---|---|---|---|---|---|
| TC-FE-20 | 门户单文件重试 helper 排除违规 | P0 | 功能 | REQ-04、AC-05 | 引入 `isKnowledgeFileReparseRetryable` | 1. 输入失败、超时、违规、成功记录；2. 断言 | D-CLIENT-STATUS | 失败／超时为真；违规／成功为假 |
| TC-FE-21 | 单条／批量入口随 helper 收敛 | P0 | 功能 | REQ-04、AC-05 | 渲染空间详情文件表与门户工作台，含违规行 | 1. 检查单条重试入口；2. 选中违规+失败执行批量 | D-ROW-VIO、D-ROW-FAILED | 违规行无可用重试；批量只处理失败记录；现有删除／预览不变 |
| TC-FE-22 | 文件夹重试不因违规子文件失效 | P1 | 边界 | REQ-04、AC-05 | 文件夹统计含失败子文件与违规子文件 | 1. 对文件夹发起批量重试；2. 检查派发 | D-SPACE-BATCH | 违规子文件不派发；失败子文件正常；文件夹入口仍可用（统计限制登记 Q2） |

### 2.5 回归与兼容

| ID | 标题 | 优先级 | 类型 | 关联需求 | 前置条件 | 步骤 | 测试数据 | 预期结果 |
|---|---|---|---|---|---|---|---|---|
| TC-REG-01 | 既有异常上传列表、删除、批量删除回归 | P0 | 功能 | INV-F087-4 | 运行既有 `test_abnormal_upload_*` | 1. 执行既有用例 | 既有 fixture | 全部通过；列表准入、删除与批量删除行为不变 |
| TC-REG-02 | 既有同步文件清理回归 | P0 | 功能 | INV-F087-4、F079 | 运行 `test_unreadable_sync_file_cleanup` 与 `test_source_file_validation` | 1. 执行既有用例 | 既有 fixture | 同步文件识别、加密／损坏判定和清理条件不变 |
| TC-REG-03 | 既有预览生命周期回归 | P0 | 功能 | INV-F087-4、F086 | 运行 `abnormalPreviewLifecycle` 与 `abnormalFilePreview` | 1. 执行既有用例 | 既有 fixture | 请求、取消、迟到响应与资源选择行为不变 |

## 3. 异常与边界专项清单

| 专项 | 关联需求 | 适用性 | 数据／触发 | 用例 | 剩余缺口 |
|---|---|---|---|---|---|
| 空值／缺失 | REQ-01、REQ-02 | 适用 | `remark` 空、非 JSON、缺 `data.reason`；文件缺失 | TC-BE-11、TC-FE-04、TC-FE-10 | 无 |
| 超长／预算 | REQ-01 | 适用 | 超过 128 MiB 或 10000 条目的 Office 包 | TC-BE-12 | 真实超大文件由验收环境抽样 |
| 特殊字符 | REQ-03 | 适用 | 文件名为中文、空格、括号；提示不含文件名 | TC-FE-02 | 无 |
| 重复提交 | REQ-04 | 适用 | 连续点击重试、批量重复提交 | TC-BE-20、TC-BE-21 | 前端防抖由现有 `busy` 覆盖 |
| 并发 | REQ-04 | 适用 | 读取后文件状态被另一请求改变 | TC-BE-21、TC-BE-25 | 并发窗口见设计 §6.4，不新增跨行锁 |
| 超时 | REQ-01 | 适用 | 解析超时、预览请求超时 | TC-BE-08、TC-FE-03 | 真实超时由测试岗位验收 |
| 弱网 | REQ-02 | 不适用 | 本特性不改变网络层；预览弱网沿用 F086 | — | 由 F086 验收覆盖 |
| 权限与越权 | REQ-04 | 适用 | 无正文权限、非空间管理员直调接口 | TC-FE-06、TC-BE-25 | 真实权限由测试岗位验收 |
| 数据不存在 | REQ-04 | 适用 | 重试不存在文件 | TC-BE-25 | 无 |
| 状态非法流转 | REQ-01、REQ-04 | 适用 | 状态 2 成功、状态 6 超时、状态 7 违规 | TC-BE-26、TC-FE-06 | 无 |
| 副作用：数据库 | REQ-01、REQ-04 | 适用 | 失败写入 `remark`；拒绝重试不写 | TC-BE-01、TC-BE-20 | SQLite／服务层替身不证明真实 MySQL／DM8 落库 |
| 副作用：任务派发 | REQ-04 | 适用 | 违规重试不派发 | TC-BE-20～25 | 替身只证明本地调用意图 |
| 副作用：日志 | REQ-01 | 适用 | 分类结果与分类器异常日志 | TC-BE-11、TC-BE-13 | 日志采集不在开发期验证 |
| 埋点／通知 | — | 不适用 | 本特性不新增埋点或通知 | — | 无 |

## 4. 自动化可行性

| 用例 | 标注 | 候选层级 | 工具／前提 |
|---|---|---|---|
| TC-BE-01～13 | 可自动化 | 后端单元／服务层 | `pytest`；fitz 加密 PDF、合成 OLE、真实 ZIP 损坏样本 |
| TC-BE-20～27 | 可自动化 | 后端服务层 | `pytest`；SQLite／仓库替身；派发替身 |
| TC-FE-01～10 | 可自动化 | 平台前端组件／函数测试 | Vitest、Testing Library、真实 i18n 资源 |
| TC-FE-20～22 | 可自动化 | 客户端前端函数／组件测试 | Vitest、Testing Library |
| TC-REG-01～03 | 可自动化 | 既有测试套件 | 既有 fixture 与测试入口 |
| 真实加密／损坏文件上传后的页面提示、真实权限、真实对象存储 | 需人工／需工具 | 独立验收 | 测试岗位在验收环境执行；不在研发期 |

## 5. 数据字典与公共准备

### 5.1 数据

| 数据 ID | 内容／构造 | 预期来源 |
|---|---|---|
| D-PDF-ENC | 用 fitz 新建一页并保存为 AES-256 加密 PDF（user_pw=reader） | 需求 REQ-01、既有 `test_source_file_validation` 方法 |
| D-PDF-BAD | 非 PDF 字节或截断 PDF | 同上 |
| D-PDF-OK | 有效单页 PDF，正文含 `F087-OK` | 同上 |
| D-OFF-ENC | 合成 OLE 加密容器（`EncryptionInfo`＋`EncryptedPackage`），扩展名 docx／xlsx／pptx | 既有测试合成方法 |
| D-OFF-BAD-A/B/C | 空字节、`PK\x03\x04truncated`、缺 `word/document.xml` 或 XML 不完整 | 需求 REQ-01 |
| D-OFF-OK | openpyxl／zipfile 生成的合法 xlsx／docx | 同上 |
| D-UNSUPPORTED | 触发 10914 的样本（如未配置 OCR 的图片） | 现有解析器行为 |
| D-ETL-415 | `EtlException(http_status=415)`；另含超时与 HTTP 500 对照 | 解析服务失败分支 |
| D-VIOLATION | 正文命中当前租户敏感词的文本文件 | 现有内容安全转换器 |
| D-TIMEOUT | 解析阶段注入超时或 `KnowledgeEtl4lmTimeoutError` | 现有异常路径 |
| D-SERVICE | 解析服务异常／连接中断样本 | 现有异常路径 |
| D-UNKNOWN | 解析器抛出未分类异常 | 现有异常路径 |
| D-MISSING | 不存在的临时路径 | 边界 |
| D-LARGE | 超预算 ZIP 包（测试中降低预算参数） | 既有限制常量 |
| D-REMARK | helper 输入：10958+encrypted、10958+damaged、10913、10914、状态 7+sensitive_check、空、非 JSON、未知码 | 契约 §6.1 |
| D-ROW-ENC/DAM/UNSUP/VIO/FAILED/TIMEOUT/GENERIC/HISTORY/VIO-LEGACY | 列表行对象：状态、`remark`、文件 ID | 契约 §6.1 |
| D-BATCH-MIX | 同批违规、失败、超时记录 | 需求 REQ-04 |
| D-SPACE-BATCH | 含违规与失败子文件的文件夹 | 需求 REQ-04 |
| D-SPACE-RETRY | 带配置重试请求含违规与失败文件 | 同上 |
| D-CLIENT-STATUS | 客户端 helper 输入的失败、超时、违规、成功状态 | 需求 REQ-04 |

### 5.2 公共准备

| 准备 ID | 内容 | 完成状态 |
|---|---|---|
| PREP-BE-SPACE | 空间知识库、源文件记录、分类开关开启、派发替身与租户上下文 | 未执行 |
| PREP-BE-NORMAL | 普通知识库与同一损坏文件，用于验证开关关闭 | 未执行 |
| PREP-FE-PLATFORM | 平台异常文件列表与预览弹窗测试环境（现有 Vitest 配置） | 未执行 |
| PREP-FE-CLIENT | 客户端空间详情测试环境（现有 Vitest 配置） | 未执行 |

**清理：** 每个用例使用独立临时目录与数据库事务或 fixture；不共享上一用例的可变状态。真实文件样本在临时目录生成并随测试清理。
