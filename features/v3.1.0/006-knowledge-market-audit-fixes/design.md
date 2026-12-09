# Design: 知识权限、市场浏览与审计溯源

关联：[spec.md](./spec.md) · [tasks.md](./tasks.md)。版本 v3.1.0；最后更新 2026-12-04。
本设计记录已获用户确认的方案，不增加范围或确认门槛。

## 1. 目标与非目标

修复检索借权边界、管理市场读租户不一致，以及历史回答遗漏溯源。沿用权限、请求范围和引用注册服务，不增加数据库结构或外部依赖。

## 2. 关键约束

遵循 [constitution](../../../docs/constitution.md) C1/C2/C3/C4/C5/C7。创建者保留真实 Home 身份，资源执行上下文始终是已确认的应用租户；权限身份与运行、计费身份分开。市场跨租户仅扩大已授权的管理读操作。

## 3. 方案对比与选定

### 决策 1：关闭开关仍检查创建者的当前权限

备选为关闭时直接读绑定集合，或切换到创建者后复查。选后者：绑定和模型配置的有效性不代表知识内容授权。共用 `workflow_knowledge_authorization` 过滤租户内普通库/QA；缓存工具每次检索复查。空间选择器以及旧选择器中的实际空间使用 `KnowledgeFileVisibilityService` 文件前后过滤。身份缺失直接返回空；权限服务错误传播，不降级放行。运行人独立用于 embedding 与模型计费。关闭时临时清除调用方的权限 actor，防止其覆盖创建者；若调用方具有个人数据范围收窄，结果还须与原调用方范围求交，不能把收窄转移到创建者。助手发布期持有 reference_session 时仅检查模型可初始化，不另开事务读取数据权限；实际检索仍由同一个工具守卫每次校验。若未来引入多个创建者或独立资源执行身份，再重新评审身份来源。

### 决策 2：增加管理专用读路由

备选为全局修改 MarketActor 租户，或只扩展管理读路由。选后者，避免写操作和 Desktop 请求被管理目标重定向。`market_read_tenant` 仅接受请求范围中已验证的目标；`market_admin` 仍校验登录身份、Home pin 和管理员资格。新读路由显式标记 TENANT，进入目标执行上下文；浏览器仅为这些 GET 附带管理目标。下载使用带认证和范围快照的请求包装器，旧视图卸载时取消。以后若允许跨租户写入，应单独评审业务权限，不复用此读扩展。

### 决策 3：历史组装时补充结构化溯源

备选为改旧 source 标志、从正文猜测，或读取引用注册表。选注册表：116 报告会话的两个输出消息各有 14 条记录，正文无引用标记、source=0；数据已保存而历史 DTO 未包含。只对授权后当前页的消息 ID 批量加载，兼容 relation 与 legacy ownership 并去重，每批至多 200 个消息 ID 以兼容 DM8。复用页面引用序列化，剥离知识/临时文件签名地址；预览继续走原解析与权限服务。若未来历史协议取代当前消息 DTO，再迁移组装位置。

## 4. 系统现状

### 4.1 数据流

- 工作流/助手 → 选运行人或创建者 → 当前知识权限 → 文件前后过滤（空间）→ 检索与溯源；缓存原生向量客户端不能替代复查。
- 浏览器管理目标 → RequestScope.TENANT → market_admin + market_read_tenant → 目标租户 Service/Repository → 详情或二进制响应；写和 Desktop 路径仍保持 Home/凭证身份。
- 已授权历史请求 → ChatSessionService.get_chat_history → 当前页 ChatMessage → CitationRegistryService 批量关联读取 → 去除签名 URL → citations 字段 → 现有引用抽屉。

### 4.2 字段与接口

| 契约 | 说明 |
| --- | --- |
| `ChatMessageHistoryResponse.citations` | 标准引用项数组；无记录为空；不依赖正文引用标记或 source 标志。 |
| `GET /dsh/market/admin/plugins/{id}` | 详情随已验证管理目标，写权限不变。 |
| `GET /dsh/market/admin/workbenches/{id}` | 工作台管理详情，artifact/screenshot 链接指向管理路由，并携带经服务器确认的 management_tenant_id，供原生图片/链接 GET 使用。 |
| `GET /dsh/market/admin/{plugins,workbenches}/{id}/versions/{version}/artifact` | 当前可下载安装包的管理读；服务仍校验版本状态与摘要。 |
| `GET /dsh/market/admin/workbenches/{id}/versions/{version}/screenshots/{image}` | 同一管理目标中的截图。 |
| `X-DSH-Market-Tenant` | 本人 Home 身份 pin，不能伪装为管理目标。 |
| `X-Management-Tenant` | 浏览器选择，必须经过服务端 admission；响应快照不一致即废弃。 |

### 4.3 模块职责

| 文件/模块 | 职责 | 边界 |
| --- | --- | --- |
| knowledge/domain/services/workflow_knowledge_authorization.py | 当前库权限及缓存工具调用守卫。 | 不替代模型源准入。 |
| knowledge/domain/services/space_flow_retrieval.py | 当前文件权限检索，计费身份分离。 | 不替换运行身份。 |
| dsh_market/api/auth.py、endpoints.py | 管理读边界。 | 不改变消费和写权限。 |
| chat_session/domain/chat.py、citation_registry_service.py | 授权历史中的引用批量组装与格式转换。 | 不授权原始文件下载。 |
| browserScope.ts、MarketArtifactDownload.tsx | 范围传输、过期响应拒绝和下载取消。 | 不将浏览器选择作为权限证明。 |

## 5. 已知坑

| 事实 | 忽略后果 | 处理位置 |
| --- | --- | --- |
| API 的 contextual actor 优先于传入 UserPayload | 传创建者仍可能按调用方校验，或丢失调用方数据范围 | knowledge_permission_scope 临时隔离，收窄另行求交 |
| 发布助手会在源记录事务中初始化工具 | 新开的权限查询可能与持锁事务相互等待 | 发布期仅初始化，检索守卫仍强制复查 |
| shared 是引用分享语义，不是检索授权豁免 | 创建者缺失时可能全空间检索 | space_flow_retrieval 所有入口均要求身份 |
| 身份参数同时用于旧空间 embedding 调用 | 创作者被错误计费 | 独立 invoke_user_id |
| 旧选择器可保存实际 type=3 的空间 | 绕过文件粒度权限 | RagUtils 与缓存工具按真实类型分流 |
| 工作台详情原指向普通消费端路由 | 下载重新落回 Home | 管理详情 URL 改写、API helper 使用管理 GET |
| source=0 也可有完整引用记录 | 改 source 会误触旧关键词溯源逻辑 | 只添加 citations 字段 |
| 测试中的租户 ContextVar 会污染后续套件 | 单独通过、组合失败 | 相关旧测试改为可恢复的 tenant_execution_scope |

## 6. 契约与依赖

Outgoing：上表管理 GET、历史 citations、新的内部权限 helper 无绕过参数。Incoming：RequestScope admission、C4 知识可见性、原下载版本/摘要检查、CitationRegistry 的 relation 与 legacy 归属协议、现有前端引用 normalizer 和抽屉。无新依赖、迁移或部署参数。依赖风险：权限 actor 解析优先级改变时必须保留创建者和原调用方收窄的交集；引用关联或字段协议改变时必须同步历史装配和前端 normalizer；市场路由改名须重生成请求范围清单并同步浏览器读路径规则。

## 7. 测试与可观测

按 [test-cases.md](./test-cases.md) 覆盖撤权、缺失身份、失败关闭、缓存、计费、跨租户读拒绝、旧响应退役、分页与无引用标记。使用真实业务函数、ASGI admission、SQLite 引用 Repository 和前端请求包装器；重型模型、OpenFGA、向量引擎由测试替身隔离。真实 116 浏览器验收与 MySQL/DM8 执行在部署后完成，不能与本地测试混同。

## 8. 后续边界

没有持久化引用的旧消息无法从答案可靠恢复；本次不执行业务数据回填。安装包仅下载原服务允许的当前版本。

## 修订历史

| 日期 | 改动 | 原因 |
| --- | --- | --- |
| 2026-12-04 | 记录已确认修复方案、实现边界及验证限制 | 用户确认分析方案后实施 |
