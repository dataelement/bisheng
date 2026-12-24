# PROJECTWIKI

本文档记录中粮定制功能。仓库级文档见 `docs/` 和 `features/`，变更记录见 [CHANGELOG.md](./CHANGELOG.md)。

## 托管 MCP 只读免登

千问办公服务端托管连接器按当前员工注入 SSO 凭据，毕昇仅为本次请求建立身份。不同于旧版换票，该方式不创建或轮换 PAT、不签发网页登录会话，也不依赖桌面 Skill 继承环境变量。无数据库迁移。

### 认证与权限

[传输认证](src/backend/bisheng/open_mcp/auth.py)仅在 MCP 的 POST 请求中接收单个 `X-Qwenwork-SSO-Token` 裸值。与 `Authorization`、代办身份或终端用户头混用时拒绝，不回退到其他账号。认证头与 Cookie 不交给下游工具。仅带原有 Bearer 的请求仍走原凭据校验。

[员工身份校验](src/backend/bisheng/open_api/domain/services/qwenwork_exchange_service.py)对每个托管请求访问一次 HTTPS UserInfo，不使用原换票的身份缓存。仅接受成功的 2xx JSON 响应，按已配置来源和同步标识匹配唯一账号。已删除的候选账号也参与歧义判断，不作为登录主体。校验当前租户绑定、租户状态和 Redis 停用标记，不自动建号。不能仅凭员工编号或邮件地址授权。

[授权上下文](src/backend/bisheng/open_api/domain/services/access_context.py)执行全局与租户个人令牌开关、数据范围和实际用户权限检查。权限上限固定为 `knowledge:read`，即使租户开放写权限也无法发现或调用写工具。工具审计保留实际用户和租户，`credential_id=0` 表示本次没有持久化凭据。请求结束后清理上下文。

### 配置与回滚

新增开关默认关闭。以下为合并到已有配置的脱敏示例，不替换整个配置文件。`enabled` 同时控制原换票入口，若原来关闭，启用前须评估该入口的暴露范围。`user_source` 必须非空，`user_id_field` 应选择与组织同步一致的稳定字段，示例值不能直接当作现场映射。

```yaml
open_api:
  qwenwork_sso:
    enabled: true
    mcp_enabled: true
    userinfo_url: https://<IAM域名>/<UserInfo路径>
    user_id_field: <已核实的员工标识字段>
    user_source: <已核实的同步来源>
    allow_session: false
```

保留原有的 MCP 与个人令牌策略，不要为了联调放开租户权限。网关需启用 `bisheng.mcp-oauth.managed-sso-enabled`，并通过受保护链路转发到后端。接入层应校验托管服务来源、限制请求频率、禁止直连后端及记录敏感请求头。UserInfo 校验不等于验证请求来自千问。逐请求校验增加 IAM 调用量，发布前需验证容量和延迟。

回滚时停用新增连接器，关闭网关托管开关和后端 `mcp_enabled`，按原部署流程使各实例生效。原换票及 OAuth 配置保持原值。确认托管请求被拒绝，原有单凭据调用仍可用。

### 105 联调配置包

[配置包](docker/managed-mcp-105/README.md)提供独立的测试网关及后端、模拟 IAM TLS 代理，采用回环测试入口，专用于合成测试凭据。两个新增开关均默认关闭，不修改常规部署文件。启动前必须验证实际网络、证书、旧入口头部阻断、后端直连防护和资源余量；不能将配置包视为已完成现场安全隔离。

105 实际运行补充（Issue #109）：模拟 IAM 在另一 Docker 网络，配置包增加 `compose.userinfo-tls.yml`，在后端命名空间回环提供 UserInfo TLS，不改现有容器网络、不发布端口；`compose.dependencies.yml` 提供仅内部网络的独立 Redis 和空 MySQL 网关库及内存上限；`backend-enable.override.yml` 挂载后端配置副本而不编辑共享配置；`compose.gateway-enable.yml` 只切换独立网关的托管开关。105 不能访问 Docker Hub，两个官方依赖按镜像配置内容 ID 离线核对，预检只放行这两个核准 ID 和仓库摘要。运行前检查扩为 9 项单测，语句覆盖率 90%，并核对数据库秘密、Redis 配置与后端副本内容。本地实际启动独立 MySQL、Redis，核对 8 张空表、匿名访问被拒和网络隔离；三份 Nginx 配置语法通过。实测普通网关 8087、前端 3001、旧专用网关 18088 都会把托管头转给后端（403/26060），因此增加 `compose.ordinary-strip.yml`、`compose.frontend-strip.override.yml` 和旧专用网关的重建步骤，启用前逐个复测到带与不带该头都是 401；真实千问 ACG 需要可达的受信地址和同一身份源，不在本入口范围内。

105 实际启用时的教训：在共享项目里重建单个服务，文件链必须取被重建容器自己的 `com.docker.compose.project.config_files` 标签，命令必须加 `--no-deps`，主项目还要同时带自己的 `.env`。同项目各容器的文件链可以不同（前端链缺 12 月 23 日的 rollback 与 registry 增量），用前端的链执行 `up -d frontend` 会把共享后端按旧镜像重建；转发容器 `qwenwork-userinfo-relay` 共享后端网络命名空间，后端重建后必须用它自己的文件链重建。运行说明已按此修订。

本地 Compose 渲染、配置增量合并及 Spring Cloud Gateway 4.1.2 TLS 字段校验通过。运行前输入验证脚本 5 项单测通过，语句覆盖率 95%，检查错误不输出实际值。使用本地隔离 Docker 网络命名空间、临时测试证书与无敏感内容的 HTTP 替身，对两个非特权 Nginx 代理进行 10 项 TLS、路径、客户端证书和白名单回归，全部通过。未测试真实网关容器启动、105 网络连接或千问 ACG；不得用于真实员工凭据。关闭状态准备不切换共用 UserInfo；测试网关必须使用独立 Redis 实例及测试数据库，实际启用需另行审批地址切换与旧入口隔离。

### 本地验证

2026-12-23 在 1207 交付线 `e21119eb3` 上应用补丁，四个后端生产文件与原方案一致。使用临时空配置运行 MCP 全套和选定的 Open API 认证、授权测试，最终共 351 项通过。其中托管认证 32 项，另有 1 项[本地 HTTPS 验证](src/backend/test/open_api/test_managed_mcp_tls.py)。

新增平级子租户并发列库测试：开启多租户模式，使用 SQLite 中的员工绑定、租户、知识库和租户策略，运行真实 MCP 工具及 ORM 租户过滤；使用权限服务替身提供候选范围和使用权。验证两个租户仅返回各自知识库，审计主体及租户正确。该测试不代表实际达梦或 OpenFGA 已验收；根租户共享权限不在本次变更范围内。

HTTPS 测试使用临时证书、合成凭据和 `userid`、`wecom` 映射。HTTP 回环被拒绝（403），未信任测试证书时拒绝（503），测试进程信任该证书后工具发现成功（200），写工具被拒绝，失效凭据返回 401。没有关闭证书校验或修改系统信任库。原 HTTP 模拟入口不能直接用于此通道。

[托管认证用例](src/backend/test/open_api/test_managed_mcp.py)通过模拟 IAM、SQLite 员工目录、内存 Redis 替身和真实 MCP 传输验证工具权限、凭据撤销、账号歧义、租户停用、并发身份隔离及脱敏。知识库列表用例模拟可见范围与操作授权，验证没有使用权的资源不返回。未连接真实 ACG、IAM、生产数据库或权限服务。现场仍需验证凭据持续注入及两个测试账号的实际资源边界。

## 知识库检索逐条独立展示（1125）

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
