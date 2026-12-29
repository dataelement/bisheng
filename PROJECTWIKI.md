# PROJECTWIKI

## Issue172：审批改名前置冲突本地GREEN候选

基于PR171合并780af955，RED checkpoint为8b09920164。main独立4 RED / 5 PASS并审查后授权A+B：仅repository三个已有异常导入和两个拒绝分支，目的占用目录18012/文件18023，原名变化18074并精确指定旧名变化msg；worker、executor、direct170、其他判重和异常路径不改。

冻结9项真实MySQL已9 PASS（52.03秒）；补真实失败原因/旧分支/无效token后29 PASS（86.52秒），整个build_rename_manifest行15/15、分支12/12均100%。既有审批rename/move saga26、worker33、暂态4、重试耗尽7，合计70 PASS（17.22秒）；原170真实59项另进程PASS（67.86秒），不是main全部88的替代。test172保持f6e09c6ab…，170冻结3文件未变；源码和两份172测试已冻结供main复核。见[GREEN证据与准确命令](docs/approval-rename-172-green.md)。

主线程已独立运行全部88真实MySQL通过（150.97秒、63条依赖/原DAO弃用警告）及709组合通过（54.84秒、3条既有警告），完整manifest覆盖仍为15/15行、12/12分支。这些本地结果不等于105 DM验收，双轮独立Codex各45/50、无阻塞；合并由主线程另行记录。现场精确request/task关联未完整证明；原queued恢复仍按[方案](docs/approval-rename-172-plan.md)另审，不执行、不扩public endpoint。未远程或部署；170尚未部署。下文历史RED/候选描述保留，最新状态以本节和GREEN报告为准。

## Issue170：并发重命名回归与修复准备（2026-12-29）

当前 105 API／worker 已为 `1539a8e6d483d71a71914839e7f9c13312d439ed`，名称与原生 ToolNode 修复已合并部署；709 项组合回归、真实工作台读及文件／文件夹改名与后代关系核对通过。下文165／166合并前描述保留为历史，不代表当前部署状态。完整67项仍未全部完成，正式环境未访问。

N20发现 direct rename 的判重和更新分离。真实导入 Service／Repository 的独占临时 MySQL 回归由主线程独立实跑：两项同名竞争 RED、四项串行及行锁释放对照通过，无 setup／teardown 错误；不以 AST、SQLite 或单人双连接观察代替。此检查点仅新增测试与计划，生产实现尚未改变；默认未选中门禁不启动 Docker 或修改网络。计划、证据及边界分别见[原子改名计划](docs/atomic-rename-170-plan.md)、[RED 证据](docs/atomic-rename-170-red.md)和[变更记录](CHANGELOG.md)。本地 MySQL 不能冒充105的DM验证，后续仍需固定行为回归、最小实现、覆盖、双轮复核、合并后仅105验证。

GREEN候选（RED检查点37aa5a0b9d之后）：仅两个direct rename经私有helper使用空间→资源→原判重谓词current read→同session更新/commit，副作用出锁后。审批executor调用链不变，未新增依赖、迁移、schema或名称限制。冻结核心6项真实MySQL测试通过（49.92秒），追加边界后59项通过（111.98秒）；五个变更函数行62/62、分支24/24（100%），含四项direct/审批准备及cutover原语双向行锁互斥。完整外部审批saga、相关组合、双轮独立审查和合并后105 DM验证尚未完成。详见[GREEN候选报告](docs/atomic-rename-170-green.md)。

## 本轮验收修复状态（2026-12-29）

Issue163 的 PR164 已合并，105 API／worker 当前为 `e7e3c7c06b`；原失败 152 KB 文件同 ID／同内容正常重试后解析完成，MCP 检索、标签读写及标签过滤检索通过。实际 v5 新大／小样本也均解析完成；新大样本约 407 秒，含一次 SDK 重试等待，未证实该等待的网络／上游内部原因，未改模型配置。

Issue165 的 PR167 已合并，683 项组合回归通过，独立 Codex 49／50、48／50；105 尚待更新名称校验。Issue166 已完成真实 ToolNode RED/GREEN、628 项原顺序组合及两轮 Codex 46／50、46／50，当前合并前准备；与165整合后再统一验证，不改正式环境。完整67项仍未全部验收，模型401及多用户前置分开保留。下文候选描述为开发时点记录，最新状态以本节及后续现场记录为准。

## 新入口重命名名称边界（Issue 165，本地候选）

复核 delta：`name` 单字段 strict string，拒绝 Python bytes/bytearray 在 before validator 之后隐式解码；6 项 RED，修后 80 项模型测试通过，JSON 字符串语义及 expected_name 不变。修后独立双轮结论待主线程补齐。

MCP 与原生助手共用的 `KnowledgeSpaceRenameInput.name` 按 GUI 执行 JS trim 与 UTF-16 加权 50 上限，包含完整后缀。`expected_name` 保留原有无长度上限、无裁剪的精确快照；历史 HTTP、GUI 与 mutation 不改。边界 RED/GREEN、surrogate 本地测试、覆盖率及既有 500 新名断言整合项见 [专项说明](docs/rename-gui-name-165.md)，对应 [CHANGELOG](CHANGELOG.md)。当前仅本地修改，双轮独立 Codex 由主线程执行，未提交、推送或部署，不能记为 105 N05 验收通过。

## Issue 166：原生ToolNode绑定修复（本地候选）

真实StructuredTool/ToolNode已复现partial类型提示检查TypeError；改为外层绑定adapter/工具名/schema的普通异步闭包，不改变身份、权限或Service。新增26项、含既有边界的局部回归32项通过；完整模块局部覆盖55%，闭包新增可执行语句全部覆盖。未提交、未推送、未部署，主线程双轮审查及105验收待完成；模型401独立保留。准确runner、RED/GREEN和覆盖边界见[专项说明](docs/native-toolnode-166.md)，对应[CHANGELOG](CHANGELOG.md)。

## 105 解析失败修复（Issue 163，候选）

真实失败资源是 152 KB 脚本样本，30 字节内联样本及 38 字节脚本样本解析成功；先前归因已纠正。原 167 分片聚合输入可复现供应方输入超限；同一内容按最多 32 条顺序调用，六批返回完整 167 向量。历史 502／503 的供应方内部机制没有直接证据，不与当前 400 混同。

候选在现有 embedding 调用内增加数量和保守 ASCII JSON 输入预算，不截断正文、不改模型配置，异常仍使整次调用失败。RED、回归、两轮独立 Codex、合并及 105 原资源正常重试依次执行；当前尚未部署或完成全部验收。边界与回滚见 [专项说明](docs/105-embedding-input-limit.md)，对应 [CHANGELOG](CHANGELOG.md)。

## 105 两项功能验证进度（2026-12-29，Issue 152）

PR153／154／155 已合并，105 API、worker 与 client 当前功能源码对应 `174e99333085b8846c32cb31e8388d8fc76674a8`；业务代码与 Codex 已复核树一致，组合回归再次 575 项通过。用户本次明确以 Codex 结论推进，不等待 Claude，不等于历史 Claude 首轮已经完成。

105 实际 OAuth 只读 6 项、读写 17 项，8 项核心协议检查通过；套件固定三个目录输入 uploaded／skipped／uploaded。真实 Chromium 中改名后的目录、文件及后代关系可见，上传输入与 MCP 当前 30 种支持类型一致；保留员工租户上下文的只读数据库核验中，不支持样本正式记录为零。完整 67 项、审批／并发矩阵及千问桌面客户端仍未全部验收。

三项已上传样本有两项解析成功，152 KB 脚本样本遇上游 503（原记录误归为内联样本，Issue 163 已按资源关联纠正），保留失败，不重传或修改模型。API／worker／client 使用版本化镜像，旧容器保留；普通／托管／OAuth 网关、OCR、机器人和授权成功页不变，正式环境未访问。部署方式见 [105 核对](docs/105-suite-feature-deployment.md)，阶段证据见 [助手说明](docs/suite-assistant-integration.md)与 [CHANGELOG](CHANGELOG.md)。下文候选阶段描述为历史记录。

## 专家套件两项能力的助手接入（候选，Issue 152）

详见[助手接入说明](docs/suite-assistant-integration.md)。私有助手及工作台对已选知识空间绑定实际操作者，复用 GUI 文件、文件夹重命名及权限审批服务；原有 MCP 上传在同一连接增加动态类型预检。匿名、开放 API 和机器人默认不增加原生管理工具。候选依赖任务 150／151，尚未合并或在 105 验收。

本地组合已完成 575 项相关回归；客户端生产构建通过，严格类型检查的 10 项诊断在隔离原始基线复现。共用类型判断取名函数见 `knowledge/domain/upload_file_name.py`；新增三个助手相关模块含分支覆盖合计 92%。用户明确本次以 Codex 复核结论推进，不再等待 Claude；该结论不替代 105 或真实客户端验证。合并源码、兼容核查、版本化镜像及回滚顺序见 [105 部署核对](docs/105-suite-feature-deployment.md)；变更记录见 [CHANGELOG](CHANGELOG.md)。

补充独立审查发现内部 Request 无 client 会使真实改名命令构建失败；已补真实构建器的 RED 回归，并使无网络来源返回可空审计 IP，不伪造来源，不改授权与审批。修正及待复核状态见助手接入说明。

### 设计决策与缺陷复盘（Issue 152）

- 根因：内部请求没有网络客户端，审计帮助函数却假定 client 必存在；工厂模拟遮蔽了实际命令构建链路。
- 修正与影响：保留真实构建器的失败测试；可空审计来源沿用既有变更命令，不伪造客户端，不改权限、审批或网络请求原行为。
- 预防：工具适配测试必须保留至少一个实际业务命令构建路径，不能只凭注册表或 Mock 工厂证明接线完成；经验见 [错误知识库](.Codex/memory/error-knowledge.md)。
- 当前验证：修正后组合 575 项通过；规定双轮审查、真实中间件和 105 仍未完成。
## 专家套件重命名接入（Issue #150，基线 b6a1f06e）

新增 `bisheng_knowledge_file_rename`，文件和文件夹共用可信 `Request/login_user` 的 `KnowledgeSpaceRenameService`，复用 GUI 的权限、直接改名与审批服务。MCP 包装仅取得已认证调用身份；原生助手接线由主线程另行集成。契约、调用图、测试及已知并发/撤回限制见 [后端重命名说明](docs/suite-resource-rename.md)，对应 [变更记录](CHANGELOG.md)。本地测试不代表 105 验收；PR 保持草稿，审查与部署由主线程统一执行。
## 专家套件上传类型共享规则（Issue 151）

本轮接口文档入口为 [重命名与上传类型能力 OpenAPI 源码](docs/api/expert-suite-rename-upload-types.openapi.yaml)：能力契约核对 `e5805768cb`，rename 契约核对 `7d793d973a`，仅包含 1 个新增 HTTP 查询和 2 个新 MCP 工具页，均标记 developing。此项只完成本地文档和验证，不表示已集成部署、已导入 Apifox 或已发布。

上传支持范围统一由知识领域 `upload_types.json` 与当前图片/音视频配置生成，GUI `/env.uns_support`、生成回退快照、MCP/HTTP 只读能力及正式注册/替换校验使用同源规则。能力只读不授予上传权限；未知规则与有效零支持严格区分。实现路径、冻结 schema、验证层级、回滚和未完成的主线程集成/105 验收见 [专项实现说明](docs/suite-upload-types-151.md)；变更记录见 [CHANGELOG](CHANGELOG.md)。普通聊天附件与个人临时知识库不扩入本次范围。

本文档记录中粮 1125 分支上“知识库检索逐条独立展示”功能的设计和实现，面向后续维护者。范围只限该功能，不覆盖整个毕昇仓库；仓库级文档见 `docs/` 和 `features/`。变更记录见 [CHANGELOG.md](./CHANGELOG.md)。

## 1. 项目概述

- 目标：深度思考中的每次知识库检索显示为独立的一行，让用户一眼看出检索了什么、命中多少条、搜了哪个知识库。
- 背景：原先知识库检索是普通工具调用，多次检索无法区分，也看不出命中的文档。
- 范围：仅前端（`src/frontend/client`），不增加后端字段。
- 非目标：不合并多次检索；不做会话级参考资料汇总；文档标签本期不可点击。
- 干系人：王洁（产品、实现）、庄婧瑶（设计）。
- PRD：《中粮知识库检索结果聚合展示优化PRD》。

## 2. 架构设计

```mermaid
flowchart LR
    SSE[useAiChatSSE 事件流] --> DTG[DeepThinkingGroup]
    DTG -->|planKnowledgeRows| KR[knowledgeRow.ts]
    DTG -->|知识库检索| KSR[KnowledgeSearchRow]
    DTG -->|其他工具 / 整次失败| TCD[ToolCallDisplay]
    KSR -->|describeKnowledgeCall| KR
    TCD -->|isKnowledgeToolCall| KR
```

| 节点 | 代码路径（`src/frontend/client/src/components/Chat/Messages/`） |
| --- | --- |
| DeepThinkingGroup | `DeepThinkingGroup.tsx` |
| KnowledgeSearchRow | `KnowledgeSearchRow.tsx` |
| knowledgeRow | `knowledgeRow.ts`，测试在 `knowledgeRow.test.ts` |
| ToolCallDisplay | `ToolCallDisplay.tsx` |

## 3. 架构决策记录

### ADR-1 每次检索一行，不合并

- 背景：最初方案把同一轮的多次检索合并成一张卡片。
- 取舍：合并会打乱“检索、思考、检索”的真实顺序，改为每次检索独立成行。
- 影响：行数随检索次数线性增加，靠检索词和知识库标签区分各行。

### ADR-2 只用后端已有字段

- 使用 `tool_call_id`、`args.query`、`args.knowledge_base_ids` 和结果里的标签串（`<knowledge_base_id>`、`<knowledge_base_name>`、`<file_title>`、`<retrieval_error>`）。
- 知识库名称的来源，优先级从低到高：按 id 在列表里查询（`useKnowledgeBaseNames`：文档知识库查 `/api/v1/knowledge` 组织列表，知识空间查 mine、joined、department 三个空间列表合并，均由 react-query 缓存）、聊天输入框已选知识库、检索结果里的名称。文档知识库与知识空间的 id 属于同一个 id 空间。
- 分享页（`shareToken`）不发起 id 查询，`KnownKnowledgeBaseNamesContext.lookupEnabled` 为 false。
- 不逐个调用 `/knowledge/space/{id}/info`：两个列表请求就能覆盖所有 id，请求数更少，来源也与聊天选择器一致。注意：该接口对无权限空间返回业务码 18040（HTTP 200），并不会触发请求层的 403 整页跳转；曾误判为会跳转，已更正。

### ADR-3 整次调用失败与部分失败的判定

- 后端对单个知识库失败也会给整次调用设置 `error` 和 `failure_info`，所以不能只看这两个标志。
- 规则：调用带错误标志且没有任何知识库结果，才交给 `ToolCallDisplay`；只要有知识库返回结果（含带 `<retrieval_error>` 的结果），就保留检索行并提示“部分知识库检索失败”。

## 4. 模块文档

### knowledgeRow.ts

| 函数 | 作用 |
| --- | --- |
| `isKnowledgeToolCall` | 判断是否知识库工具调用，`ToolCallDisplay` 与检索行共用 |
| `compactKnowledgeQuery` | 检索词按空白拆分，忽略大小写去重 |
| `isReadableKnowledgeQuery` | 空、含 AND/OR/NOT、`^*~`、成对括号、`field:value`、超过 40 字的检索词视为不可读 |
| `summariseKnowledgeBaseNames` | 知识库名最多显示 2 个，3 个及以上显示第一个加 `+N` |
| `describeKnowledgeCall` | 解析一次调用：知识库、检索词、命中条数、文档、是否出错 |
| `planKnowledgeRows` | 给每次检索编号，并收集 id 到名称的映射 |

### KnowledgeSearchRow.tsx

| 状态 | 表现 |
| --- | --- |
| 检索中 | “正在检索：{词}...”，旋转图标 |
| 收起 | `检索：{词} · N 条 [知识库] ⌄`，行首为放大镜图标 |
| 展开 | 文档名标签（最多 3 个，其余折叠为 `+K`）；0 命中显示“未命中相关文档” |
| 全部失败 | 红色图标和“检索失败”，默认展开 |
| 部分失败 | 条数后追加“部分知识库检索失败” |

## 5. 已知技术债务

| 项 | 说明 | 优先级 |
| --- | --- | --- |
| 解析逻辑重复 | `knowledgeRow.ts` 与 `ToolCallDisplay.tsx` 各有一份标签解析，正则不同 | 中 |
| 记忆化失效 | 事件每帧是新对象，`memo` 和 `useMemo` 基本不命中，每帧约多 0.9 ms 解析 | 低 |
| 缺组件测试 | 只有纯函数测试，没有 `KnowledgeSearchRow` 的组件测试 | 中 |
| 知识库标签来源 | id 取自模型传入的 `knowledge_base_ids`，模型传错 id 时可能显示未检索的库 | 低 |
| 标签数大于有命中文档的知识库数 | 展开态只显示文档，不按知识库分组，没返回内容的知识库有标签但没有文档，界面不另作提示；用户反馈看不懂时再考虑在展开态按知识库列出条数 | 低 |
| 名称缓存 | 空间名称缓存 5 分钟，改名后最多 5 分钟显示旧名；缓存键不含用户，同一标签页切换账号时可能短暂沿用上一个账号的空间名 | 低 |
| 查询请求未带全局错误处理开关 | 组织列表与空间列表沿用选择器同一批接口，未传 `skip403Redirect`、`skipServiceMaintenance`；当前接口按权限过滤后返回 200，没有触发风险，但这些接口若返回 403 或 500，会触发整页跳转或维护提示 | 低 |
| 组织列表缓存键 | 缓存键由 `page`、`page_size` 等拼成，与 `getKnowledgeInfo` 的默认值不一致时，同一个请求可能占用两份缓存 | 低 |
| 无法解析名称的知识库 | 用户看不到的知识库（无权限、已删除）在列表里查不到名称，其标签不显示；组织知识库列表只取前 200 个 | 低 |
| 无障碍 | 收起的面板中文档标签仍可聚焦 | 低 |
| 文档标签不可点击 | 需后端补文档标识 | 待产品确认 |

## 6. 测试

- 单元测试：`npx jest src/components/Chat/Messages/knowledgeRow.test.ts`，共 46 个用例。
- 代码审查：2026.11.23 完成 codex 审查，Gemini 外部分析因额度用尽未完成。结论见 CHANGELOG 的 Fixed 部分。

## 7. 变更日志

见 [CHANGELOG.md](./CHANGELOG.md)。

Issue170主线程复核增量：独立59项真实MySQL回归通过，五函数62/62行、24/24分支；两轮独立Codex各45/50。原709组合在仅修正runner真实类预载和五项旧单测repository端口后全部通过，保留3条既有警告。五项原业务断言保留，真实direct helper未被替换，固定RED三文件逐字未变。105仍1539；新候选未部署，真实DM与完整审批saga单列未验收。详见[GREEN报告](docs/atomic-rename-170-green.md)及[CHANGELOG](CHANGELOG.md)（ref #170）。
