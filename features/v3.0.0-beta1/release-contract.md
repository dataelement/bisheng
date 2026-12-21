# Release Contract — v3.0.0-beta1

> 本文件是 v3.0.0-beta1 版本级领域归属与全局约束的权威来源。
> **所有 spec.md 在动笔前必须先阅读本文件。**
> 每次 spec 评审时，必须对照本文件检查一致性。
>
> F043～F046 来自 PRD《3.0.0-beta1 需求文档》§四 功能体验优化；
> F047 为灵思任务模式引用溯源；F048 来自 PRD《3.0-beta1 ReBAC 逻辑优化》，
> 是本版本的 P0 权限架构升级 Feature；F049 在遵守 C4 系统身份策略与 OpenFGA 最终可见性语义的前提下，
> 优化知识空间目录与搜索读取的候选批次、冗余查询和可观测性；F051 将知识库列表的非筛选动作
> 改为打开单行操作菜单后按资源查询，保持 F048 最终动作判定与 F027 列表筛选契约；F052 为工作流
> 独立会话增加系统级统一的“打开已结束会话时自动重新运行”能力；F067 仅将中粮 SeedMind Apifox
> 文档确认的 10 项知识资源/文件 API 以统一远程 MCP 服务交付，不随 F053 其他开放能力自动扩围，且不建立第二套身份与权限合同；F068 在文件/目录删除、空间内容清空或跨空间移出后，
> 将仍存在的知识空间问答历史保留到原空间根目录。

---

## 表 1：领域对象归属

每个领域对象只能有一个 Owner Feature，负责定义该对象的写入行为
（创建、更新、删除）。其他 Feature 只能"读取"或"引用"该对象。

| 领域对象 | Owner Feature | 说明 |
|---------|--------------|------|
| KnowledgeSpaceRecycleEntry / KnowledgeSpaceRecycleMember / KnowledgeSpaceRecycleIndexState | F090-cofco-space-recycle | 知识空间回收、恢复、到期清理与检索可见性。原文件大小沿用既有配额统计 |
| —（无新增领域对象；Spec/Design R1已确认；本地实现/验证，部署待验收） | F086-cofco-department-projection-recovery | 中粮部门投影故障修复、同绑定当前事实可证明的自动恢复，以及默认dry-run手动校对；模型变化/IAM重挂归档只走人工确认。复用既有部门、权限台账和审计，无新schema，不放宽鉴权；未实现/未生产验证 |
| —（无新增领域对象） | F084-cofco-qa-failure-feedback / F085-cofco-knowledge-step-name | 日常/任务消息的既有 JSON 可选增加 failure_info、knowledge_target（version=1）；按真实依赖归并五类提示，检索名称按现有可见权限形成快照。无 DDL、回填、权限规则或全局 HTTP 拦截变更；代码与定向回归完成，场内联调待执行 |
| —（无新增领域对象） | F083-cofco-folder-deleting | 中粮文件夹删除状态：复用既有 KnowledgeFile.status/user_metadata，跨刷新恢复与安全核对；既有变更记录及步骤作成功证据，权限/审批/后台清理保留。无 DDL/回填；状态功能已实现，真实双库及浏览器验收待执行；loading问题延期 |
| —（无新增领域对象） | F079-cofco-space-info-read-optimization | 中粮 1028 `/info` 复用入口可见性并将 actions 收窄为入口提示；详情/广场可见优先；补充分段指标，保留角色、超管真实加入、下载与租户守卫，无数据库变更。用户已评审并授权实现 |
| —（无新增领域对象；Spec/Design 已确认，实现完成，客户环境验收待执行） | F078-cofco-eplus-metrics-article-shards | 仅为 F073 正式机器人补充自包含请求终态及连接事件，人数与成功率按终态发生时间在监控侧去重统计，连接数由监控侧结合存活事件计算，不新增 Redis 聚合；频道文章主分片数量可配置且默认 3，提供停写维护窗口中的手动数据迁移。F073 业务对象、身份与权限语义不变；数据保护、接口兼容及迁移范围见 F078 Spec |
| —（无新增） | F076-subject-id-search | 按现有接口增加 ID 完整值/前缀检索；用户、部门使用 external_id，用户组使用数字 ID；保留原名称匹配与性能优化、稳定身份及授权写入规则。前后端同版更新，不加版本探测、查询模式、能力开关或候选复检；无数据迁移，必要时仅补查询索引 |
| —（无新增领域对象） | F077-cofco-department-space-owner | 仅中粮部门知识空间：负责人使用既有 owner 模型，任免时转移负责人来源并恢复原成员权限，保留独立授权和创建审计。专用业务口仅对已核验部门绑定校准历史 creator；INV-25 普通资源及公开授权入口的 protected creator 规则不变。用户已确认并授权开发，设计与验证见 F077 文档 |
| —（无新增） | F043-report-node-optimization | 在既有工作流报告节点模板链路上：①新增「手动触发保存」端点（转发 forcesave 指令到 OnlyOffice，落盘仍走既有 callback）；②变量占位符格式扩展为 `{{显示名\|nodeId.field}}`（向后兼容旧 `{{nodeId.field}}`，解析仍以 nodeId 为键）。**范围仅工作流报告节点**——旧「技能」体系独立报告页入口已关闭、变量机制独立（`{id}_{name}`），不纳入、不做兼容投入，待随技能残留代码一并清理；不引入新领域对象/表/DAO |
| —（无新增） | F044-model-status-manual-verify | 在既有 `LLMModel` 上新增 `status_update_time` 字段（Alembic）与「手动验证单模型」对外 API；复用既有按类型探活逻辑，状态写入仍经由既有 LLM service/DAO；不引入新领域对象 |
| —（无新增） | F045-chat-image-preview | 纯 client 前端渲染改造（日常/任务/工作流会话消息附件的图片分流 + 失效占位）；不触碰后端与存储 |
| —（无新增） | F046-channel-source-link-failure-ux | 纯 client 前端改造（添加公众号信息源的失败状态机、弹窗文案、引导浮层）；不改后端识别接口与错误码 |
| —（无新增） | F047-linsight-citation-traceability | 在既有 citation 子系统上新增**灵思任务模式**的溯源接线：`search_knowledge_base` 保留 chunk 元数据并接入 registry、包装 `web_search` 登记来源、完成时经既有 `save_message_citations` 向 `message_citation` 写入（`message_id`=任务轮 `ChatMessage.id`，`chat_id`=会话 id）。只读 / 调用现有 `KnowledgeFile` / `MessageCitation` 与 citation 服务；不拥有 `message_citation` schema、不改日常模式、不改灵思检索的文件级可见性 |
| PermissionAction | F048-rebac-permission-model-grants | 统一细粒度动作、适用资源范围、唯一等级和生效状态 |
| PermissionActionResourceScope | F048-rebac-permission-model-grants | 动作与适用资源类型的规范化关联，不使用 JSON 数组作为运行时真相 |
| PermissionCatalogRelease | F048-rebac-permission-model-grants | 动作、模型和模型动作的完整版本快照；由单一 active Catalog tuple 原子切换执行状态 |
| PermissionCatalogProjectionTuple | F048-rebac-permission-model-grants | PLATFORM 全局 Catalog release 的分批 staging、commit checksum 与逐 tuple 恢复状态；不伪造 tenant_id |
| PermissionModel | F048-rebac-permission-model-grants | 四个标准模型、自定义模型、派生等级、动作集合、可分配状态和模型级同级授权策略 |
| PermissionModelAction | F048-rebac-permission-model-grants | 权限模型与细粒度动作的规范化多对多关联 |
| PermissionGrant | F048-rebac-permission-model-grants | 某一资源与某一权限模型之间的授权集合及其用户、部门、用户组等主体来源 |
| PermissionGrantAssignee | F048-rebac-permission-model-grants | Grant 中的直接用户、部门、用户组等主体、范围、来源和受保护属性 |
| ResourcePermissionMode | F048-rebac-permission-model-grants | 资源的 `INHERIT` / `CUSTOM` 权限模式及直接权限来源 |
| ProtectedPermissionAssignment | F048-rebac-permission-model-grants | 系统创建且不能由普通成员管理接口删除或降级的资源授权 |
| PermissionProjectionOperation / PermissionProjectionTuple | F048-rebac-permission-model-grants | tenant 级 Grant/mode/resource 到 OpenFGA 的幂等发布意图、分阶段 tuple、commit、补偿和失败关闭状态 |
| AuthorizationModelRelease / PermissionMigrationRun / PermissionMigrationItem | F048-rebac-permission-model-grants | 现有 OpenFGA Store 中的新 Authorization Model 版本、唯一生产固定版本，以及由 `src/backend/scripts/` 专用数据迁移脚本写入的逐项映射、checkpoint、旧 tuple 退役、校验、启服和人工处置结果；不是 Alembic revision 状态 |
| PermissionVisibleSourceProjection | F048-rebac-permission-model-grants | 原 F048 正式迁移和后续运行时从 canonical Grant assignee 生成的展平可见派生索引；随同一 PermissionMigrationRun/Item 追溯；system/public/shared 继续由各 Owner 事实与 system tuple 追溯；均不可独立编辑或参与数据库 ALLOW |
| —（无新增） | F049-knowledge-space-children-read-optimization | 只调整既有目录与搜索列表的读取、最终可见性批量判断、文件夹统计响应和性能观测；不新增领域对象、表、错误码、Grant、权限模式或 OpenFGA relation |
| —（无新增） | F050-unified-permission-settings | 统一知识空间/频道新建与设置页面；复用既有 Knowledge、Channel、F048 Grant/Assignee 与 protected owner，不建立第二套权限领域对象 |
| —（无新增） | F051-knowledge-list-action-lazy-load | 只调整文档/QA 知识库列表的动作权限读取时机与单行操作菜单体验；复用既有 Knowledge 与 F048 单资源权限读取，不新增领域对象、表、错误码、Grant、权限模式或 OpenFGA relation |
| —（无新增） | F052-workflow-session-auto-rerun | 只增加系统级统一开关和工作流独立会话打开时的一次性自动重新运行行为；复用既有工作流会话与手动重新运行能力，不新增领域对象、表或错误码 |
| **ApiCredential**（平台自签发凭据底座：服务账号密钥 `bs-sak-` + 个人访问令牌 `bs-pat-`；同一张表、同一条校验路径、同一套哈希 / 撤销 / 租户隔离语义；P2 属性 IP 白名单 / 限流 / 日配额同表） | **F053-openapi-auth-and-identity** | 拥有凭据的生成、哈希存储、校验、权限位清单（含三扩展位登记，beta1 不建其消费面）、过期、软撤销与批量撤销、最后使用时间；`delegate` 位与委托范围（`api_credential_delegate_scope`）随同一 Feature 的身份传递工作流追加。代码底座自 `3.0-vibe` 移植（PRD §4.2 / §4.10） |
| **ServiceAccount**（不可登录的服务账号主体：`user.user_type='service'` + 伴生表 + 租户归属直写 + 资源归属人 + 登录守卫 + 选人排除 + 主体侧授权页） | **F053-openapi-auth-and-identity** | PRD R4 / R6。不拥有 `User` 表本身（自然人侧行为不变、仅加 `user_type` 列）。服务账号不得被授予管理员身份 / 角色、不得加入用户组 / 部门 |
| —（无新增领域对象；开放 API 逐调用审计复用既有 `AuditLog`） | **F053-openapi-auth-and-identity** | PRD R7 / §4.4.5 双归属。`audit_log.action='open_api.call'`，actor / subject / 外部标识 / 端点 / 状态 / IP / 耗时写公共列与 `metadata`；经既有有界队列批量落库并跟随统一审计保留策略，不建 `open_api_call_log` |
| **OpenApiTenantSetting**（租户级 PAT 开关与默认有效期） | **F053-openapi-auth-and-identity** | PRD §4.10.7 闸门一的租户级半边；部署级半边在进程 Settings |
| **ShareLink**（既有对象；本版增量 = `share_scope` 列 + 撤销写入 + 有效期强制生效 + share-token 会话执行主体） | **F053-openapi-auth-and-identity** | 两个免登录分享页改走 share_link 通道；只拥有本版对该对象的写行为增量，不拥有既有创建 / 读取 |
| **MessageSession / ChatMessage**（既有对象；本版增量 = `external_user_id` 分区键列，只写不读） | **F053-openapi-auth-and-identity**（列）| 会话本体仍归既有会话模块；本 Feature 只拥有该列的写入语义（PRD §4.3.4 / §4.6.3 四） |
| **OpenApiTenantSetting**（既有对象，本体归 F053；**本增量 = `pat_data_scope` 数据范围列 + 租户策略变更操作审计写入**） | **F066-pat-data-scope-and-ai-access** | PRD v2.9 §4.10.7 闸门一之二（D21）。只拥有该列与策略审计的写行为增量；开关 + 默认有效期的既有写行为仍归 F053 |
| —（无新增领域对象） | **F067-unified-remote-mcp-service** | 仅将中粮 SeedMind Apifox 范围基线确认的 10 项知识资源/文件 API 一对一投影为统一远程 MCP 工具；复用 ApiCredential、`audit_log` 的 `open_api.call` 事件、身份、资源权限、PAT 数据范围与业务 Service，不建立第二套凭据、授权、审计或业务对象，也不随 F053 其他路由或 Apifox 后续变更自动扩围 |
| **EPlusBotConfig / EPlusBotSpace / EPlusInboundMessage / EPlusConversation / EPlusTurn**（F073 新增） | **F073-eplus-robot-assistant** | 拥有租户内助手应用↔E+ 机器人一对一配置、机器人多知识空间绑定、回调 SQL 唯一键去重及独立群/单聊会话；保存时经 F048 统一入口校验助手 `edit`，空间只校验同租户、存在且有效，不校验配置者个人空间权限；不新增 PermissionAction、不写 Grant 或 OpenFGA；内部助手历史与权限语义不变 |
| —（无新增领域对象） | **F074-cofco-knowledge-answer** | 中粮新增无状态知识空间问答开放入口；只读空间/文件及模型配置，调用既有凭据、执行主体、资源权限和文件可见性；审计/模型配额及遥测沿用各 Owner 能力，不创建会话或引用、不改 schema；已实现，真实环境验收待执行 |
| **MessageSession**（既有对象；本增量 = nullable `entry_flow_id` 展示入口覆盖列） | **F068-knowledge-space-chat-history-retention**（列） | null 时入口沿用原 `flow_id`；文件/目录删除、保留空间的内容清空或跨空间移出的对应 DB commit 后，按纳入范围的 flow 分片 best-effort 异步写原空间根目录，拥有 sticky root 与存量恢复语义；完整删除空间不新派发、不提供可访问入口，但不清理旧 session/entry 或取消已排队任务；在线派发不建设 outbox，不改写原 `flow_id`、ChatMessage 或 MessageCitation，session `update_time` 沿用既有元数据更新机制 |
| —（无新增领域对象；在 F029 拥有的 citation 链路上扩展第三种来源类型与其载荷） | **F054-unified-citation-entries** | 频道文章 AI 问答接入统一溯源：新增「文章」来源类型及其来源载荷（真实稳定定位标识 = 文章文档标识 / 原文链接，不伪造知识库片段标识）、「来源已失效」状态、来源详情对**无已登录用户**调用一律不返回、工作流输入节点临时文件停止登记来源。只读 / 调用现有 `MessageCitation` 与 citation 注册 / 解析服务；**不拥有** `message_citation` schema，不改 F041 已登记的 `accessScope` 两档语义，不改灵思任务模式（归 F047），不新增表 / Alembic / 对外 API / 错误码 |
| —（无新增） | F054-contextual-department-membership | 复用组织域 canonical 成员/祖先事实作为请求时权限输入，消除 OpenFGA 部门子树递归；仅演进 F048 授权模型与运行时装配，不新增组织对象、永久成员闭包或业务接口 |

> ⚠️ **F054 编号冲突未决**：上表两行都占用 F054。`unified-citation-entries` 在 `feat/3.0.0-beta1` 取号，`contextual-department-membership` 在 `feat/3.0.0-beta1-test` 上已从 F053 改号而来，合并后再次撞号。两行都保留，改哪一个由各自 Feature owner 决定。

**规则**：
- 非 Owner Feature 的 AC 中不得出现其他对象的"创建/修改/删除"行为，只能"读取"或"调用" Owner 的 Service
- 新增领域对象时必须先更新本表
- `PermissionModel` 与 `PermissionGrant` 是业务实例，不等于全局 Authorization Model 的版本；全局模型只定义可表达的类型与关系

---

## 表 2：跨 Feature 不变量（INV-N）

全局业务约束，任何 spec 的 AC **不得与之矛盾**。

| ID | 不变量描述 | 涉及领域对象 | 来源 spec |
|----|-----------|------------|---------|
| INV-8 | 报告模板变量解析必须以**节点 ID** 为取数键；显示名仅作展示，不参与执行期取数。解析端必须永久兼容存量旧格式 `{{nodeId.field}}`（不迁移、不改写存量模板） | 工作流报告模板 / 独立报告模板 | F043 |
| INV-9 | 在 C4 明确的系统级身份短路之后，进入资源 ReBAC 的每个业务动作只以 OpenFGA 对该具体动作的结果作为最终结论；不得由 Config、数据库细粒度模型、creator 或其他旧路径二次放行，也不得在 OpenFGA 故障后临时启用 admin fallback | PermissionAction, PermissionGrant | F048 |
| INV-10 | 业务 Service / Repository 负责资源存在性、租户、状态、父级和业务范围，权限领域不得查询或裁决这些业务数据；权限系统只接收业务侧已验证的资源上下文，且不得建立或解析跨租户的模型、Grant 或主体关系 | PermissionModel, PermissionGrant | F048 |
| INV-11 | 标准模型固定为查看者、编辑者、管理者、所有者四个累计等级；其名称、等级和动作集合不可直接编辑，只有包含 `manage_permission` 时的“是否允许授予同级”策略可按模型独立修改。任一动作等级/状态/范围变化必须在同一 Catalog release 中重新生成四个标准模型的累计动作 | PermissionModel | F048 |
| INV-12 | 自定义模型等级始终等于其有效动作的最高等级；动作等级/状态/范围变化必须重算所有自定义模型的派生等级和有效资源动作；空动作、未分级动作和不适用动作均不得形成生效模型 | PermissionAction, PermissionModel | F048 |
| INV-13 | 一个 PermissionGrant 只绑定一个资源和一个 PermissionModel；模型动作变更通过共享模型影响其全部 Grant，不得展开为“资源数 × 用户/部门数”的模型动作重写 | PermissionModel, PermissionGrant | F048 |
| INV-14 | 一个来源模型只有在自身同时满足 `manage_permission`、自身等级和自身同级授权策略时才产生授权能力；不得跨不同模型拼接这三个条件 | PermissionModel, PermissionGrant | F048 |
| INV-15 | 同一主体对同一资源的直接授权、部门授权和其他主体来源独立存在并取权限并集；撤销一个来源不得删除或抵消其他仍有效来源 | PermissionGrant | F048 |
| INV-16 | 权限继承复用资源既有的直接 `parent` 语义，不建立第二套 `permission_parent` 层级；`CUSTOM` 只切断权限继承，不能改变业务结构父子关系 | ResourcePermissionMode | F048 |
| INV-17 | 任一有效 Grant 可以产生资源列表/基础元数据可见性，但可见性不能替代下载、搜索、RAG 或业务变更动作的具体鉴权。文件预览不设置 PermissionAction；只有原件/打包下载必须检查 `download`，不得由“可预览”推导下载能力 | PermissionAction, PermissionGrant | F048 |
| INV-18 | 权限升级采用应用自动阻断业务访问后的单向正式数据迁移：更新镜像并启动进程后，旧 model 只能进入 `MIGRATION_REQUIRED/NOT_READY` 运维态，不初始化 F048 权限运行时、不发布 ready heartbeat，HTTP/WS 迁移门禁除 `/health` 外统一拒绝访问，Celery/Linsight 暂停消费任务；schema upgrade 成功后，由 `src/backend/scripts/` 专用脚本沿用现有 Store 发布一个新 model ID，原地转换 tuple 并退役旧运行数据，校验通过后重启全部进程并自动恢复访问/任务消费。F048 不提供独立迁移预演、旧/新 model 影子运行、应用级回滚、新→旧转换、dual/legacy model client、长期双写、旧动作别名、Config 第二 PDP 或逐请求旧系统 ALLOW fallback；失败保持维护并前向修复 | PermissionMigrationRun | F048 |
| INV-19 | 对需要进入资源 ReBAC 的请求，权限服务不可用、模型未生效、动作未分级、迁移记录不明确或 OpenFGA 具体决策不可获得时必须 fail closed；资源投影处于 PROJECTING/COMMIT_UNKNOWN/COMMITTED/FAILED_CLOSED 本身不等于具体决策不可判定，普通 action/visible 继续通过唯一 OpenFGA 执行面以 higher consistency 决策，但新的权限配置写持续冻结且 SQL Grant/待处理来源不得补充 ALLOW | PermissionAction, PermissionModel, PermissionGrant | F048 |
| INV-20 | 动作、模型、模型动作、资源 Grant、Grant 主体和权限模式的运行时事实必须存于规范化关系表；`permission_relation_models_v1`、`permission_relation_model_bindings_v1` 及任何新的大 JSON 不得继续作为运行时真相 | PermissionAction, PermissionModel, PermissionGrant, ResourcePermissionMode | F048 |
| INV-21 | 所有生产 OpenFGA Check、List 和 Write 必须显式指定经发布门禁确认的 Authorization Model ID；发布新模型不得依赖“自动使用最新模型”完成切换 | AuthorizationModelRelease | F048 |
| INV-22 | 旧 `owner/manager/editor/viewer` 只迁移直接关系事实；由旧模型计算出的层级、父级或角色蕴含结果不得展开为新的 Grant assignee | PermissionGrant, PermissionGrantAssignee | F048 |
| INV-23 | Authorization Model ID 是 OpenFGA 请求的校验与解释上下文，不是 tuple 的版本标签。F048 必须保持现有 Store ID 不变：仍合法的 system/组织/shared/parent tuple 原地复用；新 tuple 写入同一 Store；已迁移资源的旧四档/废弃 relation tuple 在启服前删除。启服后所有实例只固定新 model ID，旧 model ID 仅为 OpenFGA 不可删除历史；不得启用 auto latest、dual/legacy client 或创建第二 Store | AuthorizationModelRelease, PermissionMigrationRun | F048 |
| INV-24 | 标准模型按等级累计动作；自定义模型只产生其显式选择的动作，派生等级只用于分类和可授予边界，不能自动补齐该等级及以下的其他动作。本不变量替代 v2.5.0 INV-7 在 F048 资源权限范围内的旧四档金字塔语义 | PermissionAction, PermissionModel | F048 |
| INV-25 | user-owned 资源创建仍必须通过 `PermissionService.authorize()` 为创建者建立受保护 owner Grant 并遵守失败补偿；一个资源可以同时有多个 owner，其他 owner 作为独立普通来源存在。F048 启服后不再要求继续写旧资源 `owner` tuple。只有经资源 adapter 代码 allowlist 与 canonical business predicate 双重确认的 platform system-owned 资源可以不伪造用户 owner，并继续只由 C4 system identity 管理。OQ-07 已选择 A：F048 启服时退役既有 F018 owner 交接 API，本期不实现 protected owner transfer；创建者 protected owner 不可通过普通成员接口删除或转让 | ProtectedPermissionAssignment, PermissionGrant | F048 |
| INV-26 | F048 的 Alembic revision 只允许 MySQL/DM8 schema DDL，不得读取、转换、回填、去重、清理或 seed 旧权限数据，也不得访问 OpenFGA。所有旧 Config、业务事实和 tuple 数据迁移必须由运维人员在已启动但 F048 未就绪的 backend 容器内，通过 `src/backend/scripts/` 下的专用脚本于 schema upgrade 成功后显式执行；不得由 API、Celery 或应用启动钩子自动触发 | PermissionMigrationRun, PermissionMigrationItem | F048 |
| INV-27 | 权限模型、Grant、Grant 主体和权限模式以规范化 MySQL/DM8 关系表为控制面真相；组织成员、系统身份和资源状态以各自 Owner 业务域的 canonical 事实为真相；OpenFGA 是这些事实发布后的唯一权限执行面。每条有效资源可见结果必须可追溯到至少一个当前有效来源；模型停用只禁止新增或变更授权，已有授权保持有效；模型删除前必须撤销或替换全部绑定，并在引用、来源投影和残留 tuple 清零后才允许删除。来源撤销只清除该来源贡献，并保证 Check 与可见资源枚举一致，不得删除其他仍有效来源的可见性 | PermissionModel, PermissionGrant, PermissionGrantAssignee, AuthorizationModelRelease | F048 |
| INV-28 | 知识空间和频道统一创建页只能在业务资源与 protected owner 成功后应用初始普通 Grant；普通 Grant 失败必须保留并返回真实资源、允许基于同一持久请求键前向重试且不得重复创建资源。创建前不得伪造 VerifiedPermissionTarget，旧 relation/permission_id 路径不得作为 fallback | Knowledge, Channel, ProtectedPermissionAssignment, PermissionGrant | F050 |
| INV-29 | **开放 API 默认拒绝**：`/api/v2/**` 的任何调用必须先由平台签发的凭据确立主体，不得回落到任何固定 / 配置身份；**不存在兼容窗口、鉴权开关或迁移期放行**（PRD D1 / §4.9）；本次不暴露的 6 个 `/chat/*` 端点靠关闭而非加鉴权解决；`default_operator` / `enable_guest_access` 随本版移除 | ApiCredential | F053 |
| INV-30 | **平台自签发凭据统一底座**：服务账号密钥与个人访问令牌必须密码学随机生成、服务端仅存单向哈希、明文仅签发时一次性展示、此后只见掩码、撤销为软撤销并保留审计、撤销 / 停用 / 编辑生效上界 5 秒（主动清缓存，不依赖 TTL）；有效性判据唯一 = 未撤销且未过期，不引入可独立漂移的状态枚举列；不留第二类不受治理的令牌形态 | ApiCredential | F053 |
| INV-31 | **服务账号主体不可登录、不进任何选人场景、授权只走主体侧**：租户归属声明式写入、任何以部门树为真相的对账结构性跳过它；不计入用户数配额；不出现在任何面向人的选人场景（含资源侧授权选人框，「已授权对象列表」仅可显示），排除做在数据访问层、失败方向是"看不到"而非"泄漏"；资源授权唯一入口在其详情页主体侧；不得被授予管理员身份 / 角色、不得加入用户组 / 部门 | ServiceAccount | F053 |
| INV-32 | **开放面权限评估 fail-closed**（INV-19 在开放 API 上的加强）：权限引擎不可用、评估失败或结果不可判定时返回错误，**绝不返回未过滤或部分过滤的结果集**；不存在"缺身份即降级返回某个子集"的路径；P2 的限流 / 配额 / 幂等在 Redis 不可用时同样拒绝 | ApiCredential, PermissionGrant | F053 |
| INV-33 | **身份模式只有两种、委托是纯替换且必须凭据先行**：权限基准 = 密钥主体（自身身份）或经五道准入的被代表用户（代表他人）；`delegate` 是唯一开关、持有即强制（漏传身份头报错、不落回自身身份）、范围必填且只有 `user` / `department` 两类；委托目标必须是自然人、非超管非租户管理员、同租户、在范围内，判定在调用期；模式 D 下资源与会话归被代表用户且不回授服务账号；三扩展位与 `delegate` 互斥硬阻断；`X-End-User` 不是身份模式、不参与任何权限判定 | ApiCredential | F053 |
| INV-34 | **个人访问令牌的治理**：主体只能是自然人本人、权限动态继承持有人（不快照）、本期只可授予 `knowledge:read`，`identity:read` 与 `delegate` 永久禁令；随持有人停用 / 删除 5 秒内级联失效（**换租户不失效、随人迁移**——PRD v2.6 D19，原「离开租户级联失效」表述作废）；管理员短路照常生效但可见租户集合恒为密钥所属租户（超管不放开租户过滤），**且「短路照常」仅在默认数据范围（all_visible）下成立——租户级数据范围收窄（PRD v2.9 D21）优先于管理员短路，对含管理员在内的全体持有人一致生效**；两层能力开关默认关、关闭 = 停用不撤销、按主体类型独立（关 PAT 不得影响服务账号密钥）；数据范围同为调用期准入检查、不写凭据行、可逆；管理员台账只返回元数据 | ApiCredential, OpenApiTenantSetting | F053、F066 |
| INV-35 | **统一远程 MCP 承载 F067 的 10 项及 F090 明确新增的 3 项回收站 API，沿用对应开放 API 的业务逻辑**：每个指定 API 必须恰好对应一个可调用工具，工具发现不得返回 allowlist 之外的 BISHENG 业务工具，API/Apifox 后续变化不得自动扩围；工具发现和每次执行都必须使用平台既有凭据，并遵守与对应开放 API 相同的服务账号 S/D、PAT、租户与数据范围、资源动作、业务状态、`audit_log` 逐调用审计、结果与错误含义；F067 不得修改已有 API 的校验、分支、调用顺序、副作用、入参、出参或错误处理，协议形态不能原样复用时只允许在 MCP 工具 schema/adapter 内作显式兼容；MCP 成功输出遵循逐工具 `outputSchema`，工具错误遵循 `isError` 并返回明确 `code/message`，不复制 HTTP 状态信封；业务参数不得选择执行主体，任何认证或授权结果不可判定时失败关闭 | ApiCredential, AuditLog, PermissionGrant | F067、F053、F066、F090 |
| INV-36 | **知识空间问答历史归原空间所有**：关联文件/目录删除、保留空间本身的内容清空或跨空间移出后，未被用户主动删除且仍存在的会话与消息在在线任务正常执行后通过 `MessageSession.entry_flow_id` 在原空间根目录可见并可按全空间范围继续问答，目标空间不得继承；完整删除知识空间不新派发、不提供可访问历史入口，但沿用现状保留旧 session/entry，也不取消此前排队的回收任务，其写入的失效 entry 元数据由空间存在性与权限校验阻断访问；在线回收在每个 hard-delete commit、`clear_space` 子资源删除 commit 或跨空间 move metadata commit 后按 flow 分片 best-effort 投递，允许任务完成前短暂不可见，并接受派发/执行故障、任务扫描后迟到提交及直接 move rows 外的版本 sibling 留下的残余失联；不为此阻塞资源操作、建设 outbox、修改会话创建链路或周期全量扫描；回收不得改写原 `flow_id`、消息/引用内容及其时间，不得改变会话所有者或绕过原空间权限；session `update_time` 可按既有元数据更新机制变化，但不作为知识空间会话排序或最后消息时间；删除覆盖实际硬删除集合，`clear_space` 覆盖删除前已取得的全部子资源，移动覆盖 valid item 的直接 move rows，批量父子输入先规范化，处理保持幂等且回收后不自动回绑，同空间移动不触发；存量发布门禁只要求可恢复失联集合归零，已删除空间会话与其失效 entry 单独报告且不恢复、不清理 | MessageSession, ChatMessage, MessageCitation, Knowledge | F068 |
| INV-37 | **E+ 机器人知识范围独立且失败关闭**：仅已同步可用的本租户自然人可调用机器人；机器人读取毕昇知识空间的有效范围恒为本轮启动时固化的有效绑定快照，绑定操作者只需具备助手 `edit`，所选空间只校验同租户、存在且有效，不叠加操作者个人空间权限；范围不能由发送者、助手创建者、群聊或嵌套工具扩张，无绑定即为空范围；绑定空间内文件本期不按任何人的文件/文件夹权限再筛选；执行中改绑不撤销本轮，本轮正常完成，下一轮读取最新绑定；会话历史跨绑定版本完整保留，不按 `scope_version` 过滤；内部助手入口保持原权限契约 | EPlusBotSpace, Knowledge | F073、F048、v2.6.0 F041 |

（INV-1~7 为 v2.6.0 存量不变量，继续有效，见 `features/v2.6.0/release-contract.md`。）

**规则**：
- 新增不变量：先在此表追加，再写 AC
- 修改不变量：必须列出 Impacted Specs 清单，逐一回写并重新评审
- 冲突检测：若 AC 与不变量矛盾，spec 评审不通过

---

## 表 3：Feature 依赖图

| Feature | 依赖（必须先完成） | 说明 |
|---------|-----------------|------|
| F078-cofco-eplus-metrics-article-shards（Spec/Design 已确认，实现完成，客户环境验收待执行） | F073、v2.6.0 F042、既有频道文章存储与配置 | 事件日志与存量主分片迁移；不依赖新增全局统计或业务数据表 |
| F043-report-node-optimization | 无 | 前后端小改；不依赖本版本其他 Feature |
| F044-model-status-manual-verify | 无 | 前后端小改 + 1 个 Alembic 字段；不依赖本版本其他 Feature |
| F045-chat-image-preview | 无 | 纯前端；不依赖本版本其他 Feature |
| F046-channel-source-link-failure-ux | 无 | 纯前端；不依赖本版本其他 Feature |
| F047-linsight-citation-traceability | F035, F029（均为 v2.6.0 存量，已上线） | 接线型；把灵思任务模式产物接入既有 citation 溯源子系统（Phase 1 应用内预览行内角标，覆盖 KB 文档 + Web 网页；Phase 2 下载 Word/PDF 烘焙可见 `[1]` 编号 + 参考资料，延后）；不新增领域对象/表/对外 API/错误码/不变量/`MessageEventType` 枚举；无 alembic 迁移（复用 `message_citation`）；不写 `LinsightExecuteTask.history`（避 DM8 写放大）；角标解析复用 F029 `view_file` 过滤守 **INV-7**（见 v2.6.0 契约） |
| F048-rebac-permission-model-grants | F004, F006, F007, F008 | 依赖既有 OpenFGA 核心、历史 ReBAC 迁移、资源权限界面和资源接入基线，并替换其中的四档静态关系与 Config 细粒度执行语义 |
| F048-rebac-permission-model-grants | F027, F036, F040 | 依赖既有候选枚举、继承评估和列表性能基线；实现时必须保证分页与性能契约不倒退，并移除对旧 binding 第二次求值的依赖 |
| F049-knowledge-space-children-read-optimization | F027, F040, F048 | 沿用目录 cursor、搜索页码候选扫描与 F048 OpenFGA 唯一执行面；不得用 `INHERIT` 数据库模式绕过最终候选可见性判断 |
| F050-unified-permission-settings | v2.6.0 F044, F048 | 只继承 F044 的完整页面与统一入口目标；权限上下文、候选、protected owner、Grant mutation、版本和投影全部以 F048 为准 |
| F051-knowledge-list-action-lazy-load | F027, F048 | 保持知识库列表 cursor 与可见/可用筛选语义；列表不预取非筛选动作，单资源菜单能力继续以 F048 当前有效动作和执行时鉴权为准 |
| F052-workflow-session-auto-rerun | 既有工作流独立会话与手动重新运行能力 | 系统统一开关只影响免登录/需登录独立工作流会话的打开行为；不改变工作流执行、权限或其他会话入口 |
| F053-openapi-auth-and-identity | F048（`authorize_created` / `grants:mutate` / 主体校验 / 系统级放行谓词）；既有 `share_link`、`workstation` 日常模式链路、`knowledge` 检索与文件可见性服务 | 代码底座自 `3.0-vibe` 移植；工作流 A（底座 + 端点接入）与 C（身份传递）须同版发布；B / D / E / F / G 可后续合入。内部工作流依赖见 `053-openapi-auth-and-identity/design.md` §4 |
| F054-unified-citation-entries | F029、F041（均为 v2.6.0 存量，已上线）；与 F047 共用同一 citation 链路但互不阻塞 | 接线 + 扩展型：新增「文章」来源类型、失效态、匿名收紧、临时文件停发角标（导出烘焙不在本 Feature，归 F047 Phase 2）。**与 F053 有一处待对齐**：F053 把免登录分享页改走 share_link 通道并引入 share-token 会话执行主体，本 Feature AC-14「无已登录用户即不返回来源详情」的判据需与之对齐（见 spec §2.4 待澄清）。灵思任务模式不在本 Feature，归 F047 |
| F067-unified-remote-mcp-service | F053、F066 | 只为中粮 SeedMind Apifox 范围基线明确列出的 10 项知识资源/文件 API 增加统一 MCP 访问面；凭据、S/D 身份、PAT 数据范围、资源授权、审计和业务语义仍由既有 Feature 定义；F053 其他开放路由不在本期范围 |
| F068-knowledge-space-chat-history-retention | v2.6.0 F034、F048、既有知识空间问答 | 在文件/文件夹删除及跨空间移动的既有成功语义上增加源空间历史保留；权限继续走 F048，其他会话类型不受影响 |
| F073-eplus-robot-assistant（已实现，待客户环境集成验收） | F048、v2.6.0 F041、既有助手及日常对话图片处理 | 中粮 E+ 长连接机器人适配；复用助手核心与统一权限入口（仅配置时鉴权），新增独立群/单聊会话及机器人绑定空间检索，不改内部助手权限与会话 |
| F074-cofco-knowledge-answer（已实现，真实环境待验收） | F048、F053、F066、既有空间检索与模型调用 | 新增独立知识问答接口，不改变旧检索、助手、机器人或内部会话语义，不自动扩大 F067 MCP allowlist |

---

## 表 4：受影响的既有契约

| 既有 Feature | v3.0.0-beta1 影响 |
|-------------|-------------------|
| F073、v2.6.0 F042、既有频道文章索引 | F078 仅追加正式机器人的自包含请求终态及连接事件，不要求监控关联请求开始与结束，人数指窗口内有已准入问答结束的用户，成功率只计算已结束的已准入问答；既有指标兼容；频道文章新建索引默认 3 个主分片，可按配置覆盖。旧索引只经显式停写维护脚本迁移，不在启动时重建，不修改频道订阅、已读、授权或其他索引 |
| F004-rebac-core | v2.5.0 INV-2 的旧 `owner` tuple 形状由 INV-25 的 user-owned 受保护所有者 Grant 投影替代；显式 system-owned 资源不伪造用户 owner；INV-7 的四档金字塔权限语义由 INV-24 替代。统一入口、创建者安全保证、失败补偿和 fail-closed 约束继续有效；F048 多 tuple 原子补偿由 operation ledger 承担，旧 `failed_tuple` 仅保留给 legacy 单 tuple 路径，并同步修订 Constitution C4 的物理表措辞 |
| F006-permission-migration | v2.4→v2.5 的历史迁移结果成为 F048 的迁移来源之一；F048 不修改其历史事实 |
| F007-resource-permission-ui | 成员管理升级为模型、来源、等级、继承/自定义模式和受保护状态展示 |
| F008-resource-rebac-adaptation | 资源生命周期继续统一接入权限服务，但资源存在性/租户/状态/父级等业务校验留在各业务 Service；权限领域只接收已验证上下文并执行 F048 授权 |
| F027/F036/F040 | cursor、批量候选和请求内性能约束继续有效；旧 Config binding / 第二 PDP 的优化路径在切换后退役 |
| F013/F017 | `system`、`tenant`、`department`、`user_group`、`shared_with` 等系统关系继续保留；不得被误转为普通资源 Grant |
| F027/F040/F048 | F049 优化知识空间 `children` / `search` 的候选批次、重复门禁、文件夹统计和耗时观测；平台超级管理员遵守 C4 系统身份策略，普通用户继续执行有界 OpenFGA BatchCheck、稳定目录游标、既有搜索页码契约和 fail-closed，不改变个人可见空间枚举语义 |
| F027/F048 | F051 保持知识库列表可见/可用资源集合、cursor 与分页契约，只移除列表行非筛选动作的预计算；设置、删除和权限管理能力在单资源操作菜单打开后读取，最终业务操作仍由 F048 执行时鉴权 |
| 既有工作流独立会话 | F052 在首次进入或切换历史会话时增加一次性状态判断；开关关闭时保持原行为，打开后的后续结束或中断不触发自动重试，手动重新运行契约不变 |
| F018-resource-owner-transfer | 当前实现先提交资源 `user_id`、再删除旧/写入新 owner tuple，失败依赖 `failed_tuple` 补写；同时不更新 knowledge_space/channel CREATOR membership，且无已接入前端。OQ-07 已选择 A：F048 启服时退役其 API/Service 调用路径，本期不重构 owner transfer；历史差异按 preservation-first 迁移 |
| 既有 `/api/v2` 开放 API（`open_endpoints/`）与两个免登录分享页 | F053：全部 43 HTTP + 2 WS 端点接入凭据校验，6 个 `/chat/*` 不暴露，裸 `user_id` 参数移除，`download_statistic` 入参 `file_path → file_name`；分享页改走 share-token；`user` 表加 `user_type`、`_filter_users_statement` 默认排除服务账号（8 处消费点无感）；F048 `authorize_created` 增 `autogrant_user_id` kwarg 与来源值 `SERVICE_ACCOUNT_AUTOGRANT`（非 protected、可撤销） |
| F029-knowledge-qa-permission-filter（AC-20）· F041（匿名分档） | **F054 覆盖其匿名放行语义**。F029 AC-20 当初有意为分享链接 / 公开流程保留「匿名调用不过滤」，F041 的分档同样在匿名时全放行——这正是本期要堵的越权口子。F054 起：**无已登录用户的调用不再返回知识库与文章来源详情（含 `shared` 档），网页来源仍放行**；已登录用户的 `per_user` / `shared` 两档语义完全不变，INV-7 及其 F041 例外不受影响。F029 AC-20 与 F041 匿名断言的三个既有用例随 F054 T006 一并改写为新预期 |
| F053 / F066 开放 API 凭据、身份与数据范围 | F067 仅为指定 10 项知识资源/文件 API 增加统一 MCP 访问面，不改变开放 API 的地址、参数、凭据治理、S/D 身份、PAT 能力与数据范围合同，也不自动暴露 F053 其他能力；MCP 工具发现和执行不得成为绕过调用期授权的旁路 |
| v2.6.0 F034 与既有知识空间问答 | F068 使删除、随 `clear_space` 清空或跨空间移出的文件/目录关联历史回收到源空间根目录并可继续问答；完整删除空间不恢复；同空间移动、资源重命名、目标空间历史和其他会话类型保持原合同 |
| 既有助手、F041 空间检索、F048 权限 | F073 只为 E+ 机器人引入独立接入/执行范围，扩展助手核心的图片输入能力但保持内部入口默认行为；管理员保存配置时只校验助手 `edit`，可绑定本租户任意有效空间，不校验管理员个人空间权限；运行时另走按绑定空间召回的路径，不改 F041 内部检索，也不用发送者或创建者个人文件权限扩大或缩小机器人空间范围 |
| 既有召回、空间会话、助手、E+ 与开放 API 权限 | F074 仅追加知识问答端点，旧参数、排序、输出、错误与副作用冻结；knowledge:read 新增受限知识回答能力，按原身份、数据范围与文件权限执行；多空间公平合并仅用于新入口 |

---

## 已分配模块编码（MMMEE）

> 新 Feature 分配错误码时，必须检查此表避免冲突。

| 模块编码 (MMM) | 模块 | Owner Feature |
|----------------|------|---------------|
| —（不新增） | 既有功能体验优化与引用溯源 | F043 复用工作流/报告既有错误响应；F044 验证失败是业务结果（状态=异常）而非错误响应，不占码；F045/F046 纯前端；F047 复用 citation 子系统与 F029 权限过滤的既有错误响应 |
| —（不新增） | 工作流会话打开时自动重新运行 | F052 复用既有系统配置、工作流状态与重新运行错误响应 |
| —（不新增） | 统一远程 MCP 与知识空间历史保留 | F067 复用开放 API 的认证、授权和业务错误语义；F068 复用知识空间、文件/目录操作与会话的既有错误语义 |
| —（本期不新增） | 中粮 E+ 智能机器人 | F073 后台校验复用既有错误；E+ 会话使用明确文字失败终态。若后续需可分支的新后台错误，先按 C5 核对并回写本表 |
| 250 | ReBAC 权限 Catalog、Grant、投影、迁移与完整枚举 | F048；25001～25014，具体语义见 F048 Design §6.3 |
| 260 | 开放 API 鉴权、身份传递、个人访问令牌、日常模式会话、限流 / 幂等 | F053；26001～26043 分段见 `053-openapi-auth-and-identity/design.md` §6.3（26013 / 26014 已废止不复用）；`26044`（PAT 数据范围受限，403）随 F066 增补（PRD v2.9 附录 C）；落码时按 C5 回写 `docs/constitution.md` |
| 109（既有模块增量） | 中粮知识空间检索问答 | F074 已核对并使用 10963～10966 表示检索依赖失败、模型调用失败、超时及生成格式错误；旧错误不变 |

---

## 变更历史

| 日期 | 变更内容 | 影响范围 |
|------|---------|---------|
| 2026-10-27 | 登记 F078 Discovery 与修订 Spec 已确认、Design 待评审：E+ 仅事件日志，由监控去重统计人数，不新增 Redis 聚合；频道文章主分片可配置且默认 3，存量迁移允许暂停文章写入。按评审反馈补齐停写前已确认但尚未检索可见的变更基准；本轮进一步收敛为问答自包含终态，统一结果发生时间和成功率分母。用户确认日志携带标识并由监控去重后要求继续，进入 Design；未实现、未执行环境迁移，不修改既有不变量 | F078、F073、v2.6.0 F042、频道文章 |
| 2026-10-15 | 登记并收敛 F076：按用户确认改为 ID 完整值＋前缀，保留原名称检索与性能优化；前后端一起更新，删除混合版本探测、模式分支、开关及授权复检设计；允许必要查询索引，不改授权合同 | F076、F048、F050、F053、既有用户/组织/租户/审批选人及日志筛选 |
| 2026-10-08 | 登记 F074 中粮无状态知识问答接口 Design 草案：Spec 已确认，接口沿用开放凭据与既有资源权限，旧接口冻结；无 schema 变化，不自动扩 MCP | F074、F053、F066、既有知识检索及模型能力 |
| 2026-07-24 | 初始化 v3.0.0-beta1 契约；登记 F043~F046 四个功能体验优化 Feature（均无新增领域对象；新增 INV-8 报告模板变量以节点 ID 为键 + 永久兼容旧格式；均不新增错误码） | F043 / F044 / F045 / F046 |
| 2026-07-27 | 登记 F047 灵思任务模式引用溯源（**由 v2.6.0 F040 迁入并改编**——v2.6.0 的 F040 编号已被 `040-rebac-read-path-perf-rollout` 占用，spec/design 内容未变，仅改版本与编号）：表 1 标"无新增领域对象"（在既有 citation 子系统上加灵思接线，写入仍经 `save_message_citations`）、表 3 记跨版本依赖 F035/F029（v2.6.0 存量已上线）；复用 F029 `view_file` 过滤守 v2.6.0 **INV-7**；无新增错误码/对外 API/不变量/alembic 迁移；分期 Phase 1 应用内预览行内角标（KB+Web）/ Phase 2 下载件烘焙可见引用（延后） | F047 |
| 2026-07-28 | 将 ReBAC 权限模型与 Grant 升级 Spec 从独立 v3.0.0 草案并入 v3.0.0-beta1，并因 F043 已占用重编号为 F048；登记权限领域对象、INV-9～INV-25、历史契约替代关系、依赖与迁移边界 | F048、F004/F006/F007/F008/F013/F017/F027/F036/F040 |
| 2026-07-28 | F048 Design 登记 PermissionCatalogRelease、PermissionCatalogProjectionTuple、PermissionProjectionOperation/Tuple，并分配错误码模块 250；Catalog 是业务策略快照，区别于 OpenFGA AuthorizationModelRelease；F048 原子投影 ledger 替代 legacy `failed_tuple` 的物理补偿形态但不降低 C4 保证；INV-25 明确 user-owned protected owner 与显式 system-owned 例外 | F048 / F004 |
| 2026-07-29 | 回写 F048 Design 反馈：dashboard 纳入统一迁移；文件预览不设动作、下载检查 `download`；业务 Service 持有资源数据边界；动作变化全量重算模型；INV-25 允许多 owner 并登记 F018 OQ-07 | F048 / F008 / F018 |
| 2026-07-29 | F048 OQ-07 选择 A，启服时退役 F018；INV-18 固化停服直迁、无独立预演/回滚和失败前向修复合同 | F048 / F018 |
| 2026-07-29 | 纠正 INV-18/23 迁移拓扑：沿用现有 Store、只运行新 model；同 Store 原地转换并在启服前退役旧 tuple/Config，不创建或维护第二 Store/model runtime | F048 |
| 2026-07-29 | 新增 INV-26 并修订 INV-18：Alembic revision 仅负责 MySQL/DM8 schema DDL；F048 旧权限数据和 OpenFGA tuple 迁移由 `src/backend/scripts/` 专用脚本执行，禁止 migration/lifespan/API/Celery 混入数据迁移 | F048 |
| 2026-07-31 | 简化 F048 升级顺序：沿用既有“更新镜像并启动→容器内执行数据脚本”流程；旧 model 下进程只进入不就绪运维态并由应用门禁自动拒绝 HTTP/WS，脚本通过后重启一次即自动恢复访问，不再要求先停止容器、人工切换入口或设置停服变量 | F048 |
| 2026-08-13 | 基于 BENCH-01 追加数据驱动的列表权限策略与来源收敛合同：可见 ID 优先和业务候选优先均为合法路径，按代表性实际业务数据中的候选规模、可见/继承比例、分页扫描放大和端到端成本决定并允许重新评审；个人可见列表不因超管身份自动扩大；明确 SQL/Owner 业务域控制面真相与 OpenFGA 唯一执行面边界，并新增 INV-27 | F048 |
| 2026-08-13 | 为 StreamedListObjects 未完整终止或超过业务容量上限分配 25014，禁止把枚举前缀作为成功全集返回 | F048 |
| 2026-08-13 | 纠正 F048 可见投影迁移拓扑：F048 尚未上线，不新增旧 F048 到新 F048 model 的二次迁移；原 PermissionMigrationRun/Item 从旧 Config/四档关系和 Owner 事实直接生成最终单槽浅层 visible model、Grant/Assignee、PermissionVisibleSourceProjection 与 tuple | F048 |
| 2026-08-13 | 明确模型停用/删除语义：停用只禁止新增或变更授权，已有 Grant 保持有效；删除必须先清零或替换全部绑定并完成残留投影对账。因停用不再触发批量撤权，F048 可见执行投影采用单槽浅层 `visible`，不引入 A/B 槽与运行时 switch | F048 |
| 2026-08-14 | 登记 F049 知识空间目录与搜索读取优化：指定资源的超级管理员按 C4 系统身份策略放行、去重空间鉴权、页大小驱动的有界候选扫描、移除未展示的文件夹数量统计并保留失败存在性、增加分段性能观测；普通用户候选最终可见性继续统一使用 OpenFGA BatchCheck，不新增继承捷径 | F049、F027、F040、F048 |
| 2026-08-14 | 登记 F050 统一权限设置入口：保留 v2.6.0 F044 页面目标，创建/编辑权限完全改接 F048，并增加创建后初始 Grant 部分失败与持久幂等约束 INV-28 | F050、F048 |
| 2026-08-20 | 澄清 INV-19 的决策与写入边界：资源权限投影非 CURRENT 时冻结新的权限配置写，但不暂停普通资源鉴权；具体 action/visible 继续使用 higher-consistency OpenFGA，OpenFGA/Catalog/model/verified identity 不可用时仍 fail closed，SQL 不兜底 ALLOW | F048 |
| 2026-08-25 | 登记 F051 知识库列表动作权限懒加载：文档/QA 列表只承担可见/可用筛选，不为列表行预计算设置、删除和权限管理动作；单资源菜单按需读取当前动作，保持执行时最终鉴权与失败关闭 | F051、F027、F048 |
| 2026-08-27 | 登记 F052 工作流会话打开时自动重新运行：由系统级统一开关控制免登录与需登录独立会话；首次进入或切换历史会话时，若目标会话已经结束则至多自动重新运行一次，打开后的后续结束或中断不自动重试 | F052、既有工作流独立会话 |
| 2026-08-31 | 登记 F053 开放 API 鉴权与身份传递（全量 P0+P1+P2，代码底座自 `3.0-vibe` 移植、需求以 PRD v2.4 为准）：新增 ApiCredential / ServiceAccount / OpenApiTenantSetting 领域对象与 ShareLink、MessageSession 增量；新增 INV-29～34；分配错误码模块 260；登记对既有 `/api/v2`、分享页、`user` 表与 F048 `authorize_created` 的影响。早期曾登记独立 OpenApiCallLog，最终 F053 设计已作废该专表并复用 `audit_log` |
| 2026-09-13 | 登记 F066 PAT 数据范围收窄与「AI 助手接入」界面（PRD v2.9 D21 / D22）：表 1 新增 OpenApiTenantSetting 增量归属行（`pat_data_scope` 列 + 策略变更审计归 F066）；**修订 INV-34**——数据范围收窄优先于管理员短路、「短路照常」仅默认档成立，并同步订正其与 D19 相抵的「离开租户级联失效」残句为「换租户随人迁移」；错误码 260 段补 `26044` | F066、F053 |
| 2026-09-15 | 登记 0923 PRD §3 / §10：F067 以统一远程 MCP 服务交付开放业务能力，新增 INV-35；F068 新增 KnowledgeChatScope 作用域投影，将删除或跨空间移出后的知识空间问答历史保留到原空间根目录，新增 INV-36；两项均不新增错误码 | F067、F068、F053、F066、F034、F048、既有知识空间问答 |
| 2026-09-15 | 修订 F068 数据设计：取消 KnowledgeChatScope 新表，改由既有 MessageSession 的 nullable `entry_flow_id` 覆盖展示入口；原 flow 与消息链不变，会话元数据更新时间沿用既有更新机制 | F068、既有知识空间问答 |
| 2026-09-18 | 修订 F068 在线一致性：资源操作成功后按精确 flow 分片投递定向延时回收；接受短暂不可见与极低概率迟到提交，不增加分布式锁、会话创建复查、跨业务长事务或全量巡检 | F068、F034、既有知识空间问答 |
| 2026-09-18 | F068 在线回收降级为 best-effort：删除按每个 hard-delete commit、移动按 metadata commit 后触发；不建设 outbox，接受派发/执行残余失联；batch 先规范化父子输入，跨空间移动暂不处理直接 move rows 外的版本 sibling 会话 | F068、F034、既有知识空间问答 |
| 2026-09-18 | F068 纳入保留空间本身的 `clear_space`，在子资源删除 commit 后按清空前 `child_resources` 回收；完整 `delete_space` 仍不恢复；存量迁移门禁改为可恢复失联集合归零，deleted-space 分类单独报告 | F068、F030、既有知识空间问答 |
| 2026-09-18 | 明确 F068 接受完整删除空间后保留旧 session/entry 及此前排队任务写入的失效 entry；依赖空间存在性与权限校验保证不可访问，不扩大 `delete_space` 清理职责 | F068、既有知识空间问答 |
| 2026-09-15 | 按中粮 SeedMind Apifox 范围基线收缩 F067：仅保留 6 项知识资源 API 与 4 项文件 API 的 10 工具 allowlist；F053 其他开放能力和 Apifox 后续变化不自动进入本期范围 | F067、F053、F066 |
| 2026-09-18 | 清理 F053/F067 审计合同残留：删除 OpenApiCallLog 领域对象引用，统一为既有 `audit_log` 的 `open_api.call` 事件；不新增审计表、清理任务或保留期策略 | F053、F067 |
| 2026-09-18 | 订正 INV-33 的外部使用者请求头名称为代码、测试及 F053 API 合同实际使用的 `X-End-User`；仅修正文档残留，不改变 API 行为 | F053、F067 |
| 2026-09-23 | 登记 F073 中粮 E+ 智能机器人需求与设计草案：机器人独立会话、绑定空间上限及服务账号具体动作授权，新增 INV-37（待 Design ★ 确认）；不改内部助手入口 | F073、F048、F053、F041、既有助手 |
| 2026-09-23 | F073 设计评审后简化：机器人知识范围改为「配置时经统一入口校验助手 `edit` + 空间 `manage_permission`，运行时只认绑定」，去掉服务账号与新增 F048 动作（不升级 OpenFGA 模型），INV-37 与依赖表同步；F073 不再依赖 F053 | F073、F048 |
| 2026-09-24 | F073 固化租户内助手应用↔E+ 机器人一对一、机器人多知识空间，确认企微同步身份链 `IAM userid → external_user_id → user.external_id` 与 `WECOM_SOURCE='wecom'`；回调以 SQL 唯一键去重，E+ worker 进程内复用助手核心 | F073、既有助手、企微组织同步 |
| 2026-09-28 | F073 最终设计确认：配置权限仅要求助手 `edit`；管理员可绑定本租户任意有效空间，不校验其个人空间权限；完成客户测试环境协议探针后进入实现 | F073、F048、既有助手 |
| 2026-09-28 | F073 完成实现与最终评审：空间改绑不撤销在途回答，下一轮使用新绑定；历史跨版本完整保留；客户环境数据库、双 Worker、跨进程图片和真实知识隔离仍待验收 | F073、F048、F041、既有助手 |
| 2026-09-18 | 明确 F067 单向兼容边界：现有 API 的校验、分支、调用顺序、副作用、入参、出参与错误处理全部冻结；无法与 MCP 线格式完全一致的部分只在 MCP 工具 schema/adapter 内兼容，成功与错误分别遵循 MCP structured output 和 error 规范 | F067 |
| 2026-10-27 | F078 完成代码与维护脚本，按已确认 Spec/Design 实施；本地定向回归和隔离 ES 8.12.2 迁移/回切证据见 F078 validation.md。本地验证完成后用户已明确授权合并推送至中粮目标线；未执行生产迁移，真实 E+ 双 Worker 与 MySQL/DM8 集成仍待中央/客户环境验收 | F078 |
