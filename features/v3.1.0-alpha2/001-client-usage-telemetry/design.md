# Design D1：客户端使用分析埋点与查询

**关联**：[已确认 spec S1](./spec.md) · [Discovery](./discovery.md) · [版本契约](../release-contract.md)

**版本**：v3.1.0-alpha2；客户端配套 V1.4.0

**最后更新**：2026-12-02

**阶段**：D1已于2026-12-02经用户“继续”确认。双仓采集、接收、内置T+1、固定查询和旧看板接入均已实现；本文件是最终代码现状快照。开发验证与环境限制见 [validation.md](./validation.md)，任务及特性审查见 [task-reviews.md](./task-reviews.md)、[code-review.md](./code-review.md)。先前设计阶段评审保留在 [design-review.md](./design-review.md)、[design-review-evidence.md](./design-review-evidence.md)，不冒充代码验收。

| 仓库 | 本特性工作分支 | 核查基线 |
| --- | --- | --- |
| BiSheng | `codex/alpha2-client-usage-telemetry` | `feat/3.1.0-alpha2`，`21c0c9a0843b497e1c3ca74b2f155b220facab4f` |
| bisheng-work | `codex/v140-client-usage-telemetry` | `V1.4.0`，`25173d401471f6e15e5b8cfe3d1d03d913a8ed24` |

## 1. 目标与非目标

为客户端的实际 Token、原始主动轮数、绝对/相对活跃时长提供可解释的采集事实与 T+1 查询；支持 Demo 已确认的概览、趋势、对比和热力数据。历史无租户记录固定按租户 1 读兼容，新写入使用可信租户，所有读取入口采用同一隔离规则。

本期不做人数覆盖/总人数卡片、调整后/无效/待判断轮数、自动任务分类、历史组织系统、Demo 整页移植或新的计费逻辑；不做全量历史回填、持久采集队列、SQL 统计账本、投影发布、PIT 或跨表原子快照。

## 2. 关键约束

- 遵循 [constitution.md C1–C8](../../../docs/constitution.md) 与 [CU-INV-01～10](../release-contract.md)。下文只说明本特性的落点，不复制架构铁律。
- 新中间表由 **BiSheng 内置 telemetry + Celery/Beat + ES** 生产，沿用普通 T+1、日期补跑和 bulk 写入。Gateway、独立商业 telemetry 服务不参与新表生产。
- 接收成功即计轮，统计失败不阻塞对话；`queued` 只说明采集接口已接受普通异步上报，不代表 ES 已持久化。崩溃、断网、过期可以丢埋点。
- 新时间字段为 UTC epoch 毫秒；统计日为 `Asia/Shanghai`，范围 `[start,end)`。旧 `timestamp` 的 epoch 秒 mapping 保持兼容，不能把它全局改为毫秒。
- 客户端仅改企业插件与企业测试/文档。锁文件实际使用 Harness **0.2.2-rc.5**、`@deepseek-ai/cordis` **4.1.0**，不能按根 AGENTS 的旧 rc.1 描述猜接口。公开接缝已核查，无需修改 Host、公共插件或 patches。
- [生产盘点](./production-data-volume-20261201.md)的活跃原始/中间表约 476 万文档。历史兼容是查询谓词与 additive mapping 变更，**不扫描并更新这些文档**；新三张表也不自动补造升级前不存在的轮数/时长。
- 新查询有明确资源预算（§4.8），超限返回错误，不截断冒充全量。预算是首版保护值，尚无生产性能验收结论。

## 3. 方案对比与选定

### 决策 1：普通埋点与 T+1，复用已有计量事实

- **备选**：A. 业务接受与统计账本同事务，另建投影版本；B. 普通运行元数据埋点，既有 `DshModelCall` 按日导出，与其他内置中间表同类生产。
- **选定**：B；只为区分空日/未同步返回普通任务执行结果，不引入逐业务事件进度或读取屏障。
- **原因**：用户明确接受 T+1 和普通埋点保证。现有 `worker/telemetry/mid_table.py` 已按日 bulk 生成中间表；`DshModelCall` 已有实际用量和可靠来源，无需另发一份 Token 事件或改变结算。
- **重新考虑条件**：用户另行要求审计级零丢失、实时结算或跨指标原子一致；这属于需求变更，不能在实现时自行加回。

### 决策 2：租户放入默认 UserContext；缺失/null 固定解释为 1

- **备选**：A. 全量 ES 回填或按用户当前租户补映射；B. raw `user_context.tenant_id`、mid 顶层 `tenant_id`，读端按显式值优先，缺失/null 仅匹配租户 1。
- **选定**：B，作为长期兼容规则，不设置回填后切换时刻。
- **原因**：用户明确取消历史回填与映射核对。当前 `UserContext` 已被原始事件和 `BaseRecord` 共同使用；统一谓词能覆盖旧组件、公式子查询和枚举，不改变历史归属。
- **重新考虑条件**：出现已有显式租户错误需要定向修复，或用户要求重新定义历史归属；必须另行确认，不能依据当前成员列表重归属。

### 决策 3：接受事件计轮，公开运行事件产生已闭合区间

- **备选**：A. renderer 点击发送/模型调用数/running 状态累计；B. Host 公开 `agent/inbox/inserted` 证明接受，公开 Session、交互及重试事件建立正向运行与排除区间。
- **选定**：B。企业插件上报 `dsh_user_submission`、`dsh_agent_span`，另以低频 `dsh_client_capture` 说明采集版本支持。
- **原因**：接受后可能排队、取消或多次调用；running 还包含待用户/退避，不能代替有效时长。rc.5 已公开审批、用户问答、retry、abort signal，Cordis prepend observer 可透明观察；无需替换运行时方法。原始闭合区间能在 T+1 中统一重算，缺边界不用延长到当前时间。
- **重新考虑条件**：锁定版本公开事件语义改变或新增不可观察的暂停阶段；先停止宣称该段完整，按底座上游流程补接缝，不在下游 monkeypatch。

### 决策 4：保存有效区间；两个时长共用专用 reducer

- **备选**：A. 只存每次调用或每日秒数，旧 SUM 聚合；B. 按成员/主对话/日期/组织标签保存有效区间，查询先筛选再并集；C. 所有组合交给可配置脚本计算器。
- **选定**：B。新固定 API 与旧组件的静态适配都调用一个计算服务，不建立通用指标插件框架。
- **原因**：每日秒数无法重算跨主对话相对时长，也不能支持任意小时交集。现有 `is_virtual`/公式机制能做多次普通聚合，但不提供“同一成员的区间并集”。继续使用看板配置、可见权限、数据集登记与响应外形，时长计算必须补代码。
- **重新考虑条件**：区间规模持续触发预算或明确出现第二类复杂指标，再以实测数据决定预聚合；不得为了性能改成近似相加。

### 决策 5：沿用已有组织事实，保持事实与当前目录两种用途

- **备选**：A. 新增唯一主部门与历史组织快照；B. 采集时/同步时保存已有多部门信息，查询用当前树解释 DIRECT/SUBTREE；目录仅补名称、零成员和人均分母。
- **选定**：B，响应显式表达 `org_basis`。不能把当前有效成员 ID 集当作事实白名单。
- **原因**：spec 不要求新组织历史系统；旧枚举目前用当前 active user IDs 过滤，恰会丢掉离职和迁租历史。父子、多任职行允许重叠，总计需独立去重。
- **重新考虑条件**：需要“历史当天组织架构”或历史人均；那需要新的组织事实来源和业务口径确认。

### 决策 6：保持企业插件边界，两种运行形态共用采集器

- **备选**：A. 下游直接修改 Host/公共 Session 控制器；B. 企业 Node 插件使用公开 hooks，Desktop 走现有凭证 broker，Headless 使用其已有 Desktop 登录凭证直连。
- **选定**：B；`usage-harness.js` 集中版本敏感事件映射，`usage-telemetry.js` 负责内存队列与连接生命周期，各补 `.d.ts`。
- **原因**：下游白名单明确禁止 A。企业包是直接加载的 JS，现有 `reportAuditTitle()` 已有 connectionKey/epoch、refresh 和取消契约；不能把包改成无编译链路的 TS，也不能把 Desktop access token 暴露给 renderer。
- **重新考虑条件**：需要新的底座事件或跨企业通用能力，走上游 PR/合入/同步流程；本期无该前置依赖。

### 决策7：维持旧全局身份创建指标，明确其Root统计范围

- **备选**：A. 因User无tenant停止旧任务；B. 以当前/最早UserTenant猜创建归属；C. 保留旧全局User创建数量，由owning user application声明global_identities统计范围及租户1。
- **选定**：C。停止旧任务会导致原预置总用户数/新增用户数断更；成员关系也不是创建时归属证据。用户已要求修复这项回归，因此恢复原全局数量口径，继续使用普通T+1和稳定文档ID覆盖。
- **实现**：user/application/global_user_telemetry.py输出tenant_id=DEFAULT_TENANT_ID、statistics_scope=global_identities及ID/名称/创建时间；repository仅查User三列，keyset分页，不读UserTenant。worker在Root execution scope/strict中校验来源契约，日期显式参数优先；日常游标只读Root/缺tenant历史并重读最后一秒，避免漏同秒迟到用户。显示组织仍限定Root现有目录，失败可用已有安全空标签。旧SQL创建时间口径保持，未改新四指标的Shanghai毫秒契约。写入复用归Root的旧user_<id>；已有显式其他租户或0的同ID保留原样，Root新统计另存稳定global_user_1_<id>。批次仅检查目标ID存在性及Root/非Root查询归属，不读取其他租户个人字段；若mget已见而search尚未刷新，失败后重试，不将不可见误判为外租户而产生第二份Root计数。备用ID若已属于其他范围则拒绝覆盖；无投影、CAS或跨表一致性机制。
- **重新考虑条件**：另行要求“某租户新增成员数”或人数覆盖指标时定义新业务事实与口径；不得把此全局表改名冒充成员加入或按当前名册重分历史。无新SQL列、采集账本、用户映射核对或全量回填。

### 决策 8：模型名称来自调用时的已有埋点，T+1 批量关联

- **选定**：继续以既有 `DshModelCall` 作为 Token/未知状态事实；名称使用原始 `model_invoke` 中已采集的 `model_name`，新增可选 `request_id` 供精确关联。原 `trace_id` 保持父链路用途，不用共享的父 trace 猜单次 Chat 请求。
- **调用关联**：Desktop Chat 沿现有服务端 request trace；平台 Chat 的同步/异步及流式装饰器通过每次调用独有的内部 capture 对象传递计量 request_id，私有参数 `_usage_telemetry` 由 `_captures_usage_request` 标记的内层装饰器消费，不传给上游、不存共享模型实例状态。原生 Responses 绕过 LangChain 装饰器，服务端另在调用时保存名称等局部元数据，结束/取消时只产生一次同类埋点，与审计开关独立。未观测的 Native 首 Token 耗时为 null，既有该字段允许空，旧 ES AVG 自然排除未知值；其他已观测整数不变。
- **未选方案**：不在看板或同步阶段查当前模型业务表；不改既有计量 SQL 表或计费事件；不把一次用户提交绑定为单个模型；不直接用旧成本/性能中间表累加 Token（旧表按分钟展开、同一次调用可有多行）。
- **重读与边界**：SQL 每 500 条一批，从 statistics ES 按可信 tenant + request_id 批读名称，再同时匹配 user_id/model_id；只读身份、ID、名称白名单。接收日期不必等于调用开始日，因此不加原始事件接收日期截断。重复同名可合并，同次调用多名冲突保留 unknown，缺失名称不丢可靠 Token；不完整 ES 响应显式失败。
- **发布范围**：用户 2026-12-04 明确分析尚未上线，直接修正新表生产契约，不增加旧结构兼容、历史迁移或名称补录。新代码采集的调用用于验收；旧无租户数据归 1 的共享读取契约不变。
- **重新考虑条件**：若要求所有调用必有可持久证明的名称或原始事件保留期短于所需重算范围，需另行定义采集可靠性及保留期；本次沿普通尽力而为埋点与 T+1。

## 4. 当前实现（接手必读）

### 4.1 基线事实与本次实施边界

| 实施前代码/依赖 | 基线行为 | 已实现的修改 |
| --- | --- | --- |
| `common/schemas/telemetry/base_telemetry_schema.py` | UserContext 无 tenant；事件 timestamp 为秒；`model_dump()` 给所有 event_data 字段加 event_name 前缀 | 增 tenant、事件 DTO；保持旧序列化格式，新增毫秒字段不覆盖旧 timestamp |
| `common/services/telemetry/telemetry_service.py` | fire-and-forget；user_id 单键 TTL60s 缓存；线程已 `copy_context()`；直接从 common import 用户 domain repo | 租户提前捕获、复合缓存键；用户上下文读取移出 common，组合根注入；新事件固定 ES ID |
| `telemetry/domain/mid_table/base.py` | 中间表继承 UserContext；common mapping 覆盖子类同名字段；raw 查询却复用业务 ES client | 加顶层 tenant mapping；raw 源改用 statistics ES client；现有索引补 put_mapping |
| `worker/telemetry/mid_table.py` | 4 个开源中间表任务；旧 helper 用最大业务 timestamp 覆盖显式 start；旧任务全程 bypass | 四表生产继续；app/knowledge/raw保留可靠源tenant，全局User创建数量由用户领域明确归入Root全局统计；不查成员关系猜归属 |
| `dsh/domain/models/model_call.py` | request_id 主键；tenant/user/model、实际 I/O/缓存、usage_source；session_id 是登录会话 | 仅通过 DSH 新公开导出接口读取，包含 unknown 调用；不加 SQL 表/列，不改计费 |
| `telemetry_search/domain/services/component.py`、`search_engine_service.py` | 普通 SUM/COUNT、公式/虚拟多次查询；目前没有强制可信 tenant 参数；时间字段硬编码 timestamp | 给所有查询传不可由客户端设置的 scope；三张新表走静态 usage adapter |
| `telemetry_search/domain/services/dashboard.py` | 组件检查 board visible；枚举检查数据集资格后按当前 active user IDs 查 ES | 保留 visible/菜单资格；补 scope；枚举改 tenant 谓词，移除成员白名单 |
| 企业插件 `index.js`、`contract.js`、`desktop/enterprise-service.ts` | 已有连接切换、功能协商、broker、Desktop token 刷新、普通审计同步模式 | 新采集器独立于是否选用企业模型；复用账户状态、鉴权传输和连接世代 |
| 锁定 Harness Session/Agent/交互/retry 包 | 已发布源代码与锁文件 integrity 已逐项核对 | 只依赖 §4.3 列出的公开接缝，不消费整个会话日志为新轮数 |

上表左两列保留基线以说明修改原因，右列已落实到代码。公共logger采用provider、可信tenant、复合缓存与新事件create；三张新表和两类查询入口共用下列契约。

### 4.2 数据流

```mermaid
flowchart LR
    H[Desktop / Headless Host 公开事件] --> E[企业插件 元数据队列]
    E --> A[DSH 鉴权采集入口]
    A --> R[(原始 telemetry ES)]
    C[(既有 DshModelCall)] --> T[内置 Celery T+1]
    R --> T
    L[已有模型 model_invoke + request_id/调用时名称] --> R
    T --> M[(业务 ES 三张新中间表)]
    M --> Q[共同查询服务 / 区间 reducer]
    S[可信目标租户 + 既有读取资格] --> Q
    D[组织领域目录接口] --> Q
    Q --> F[固定使用分析 API]
    Q --> B[旧看板组件静态适配]
```

源 ES 使用 `get_statistics_es_connection(_sync)`；目标中间表使用 `get_es_connection(_sync)`。不能因为当前部署恰好同一 ES 地址就省掉这一区分。

### 4.3 客户端公开接缝与采集状态

| 公开接缝（rc.5） | 采集动作 | 严格边界 |
| --- | --- | --- |
| `agent/inbox/inserted({agent,message})` | `source.kind === 'user'` 且有非空文本或附件，生成接受事件 | 不读取/上传内容；只本次 live insert；retry、tool 问答回传、内部消息不计轮；是否有内容只在本地判断 |
| `session/event(session,event)`，`event.seq/time/type/data` | 跟踪 `turn/start/end`、`step/start/end`、`assistant/message/attempt`、`tool/call/result`，记录闭合边界 | 仅新 live 事件；不重播 cold log 或 fork inherited prefix；不上传 tool arguments/result/message |
| `agent/pre-step(payload,next)`，`payload.signal` | 透明 observer 监听 abort，关闭该尝试的运行片段 | 不修改 messages/model/decision；abort 时刻后不继续累计，迟到 end 不再延长 |
| `approval/request(req,next)`、`user-questions/request(req,next)` | `{prepend:true}` 的 observer 在调用 next 前记等待起点，finally 记终点 | 原样返回/抛出 next 的结果；只采 agent/callId/time，不采审批理由、问题或答案 |
| `llm/retry`、`llm/retry-started` | retryId/turn/step 配对，记录退避区间 | abort/end 可关闭已知退避；不把供应商内部排队猜成退避 |
| `ctx.sessions.get(id).header` | 热会话取 origin/parentSession，解析业务主对话 | 仅 `origin === 'subagent'` 沿 parent 链归主；普通 fork 即使有 parentSession 也自成新主对话 |
| `ctx.sessionQuery.observeSession(id,{projectionMode:'none',signal})` | 冷父会话只取 observation.header，finally dispose；不访问 events | 不 attach/resume、不回放采集；最多 32 层，循环/缺父/超时记 `root_unresolved`，不能误并到别的根 |

根解析最多等待 500ms，只影响埋点队列，不阻塞用户 prompt；解析失败仍保留轮数，但这部分片段暂不进入两种时长的已确认小计，二者均标 partial/不可用，不能把未解析子会话假定为独立根而重复累计。两种时长用同一组根已知片段，避免用不同覆盖集合给出“相对小计大于绝对小计”的误导结果。

采集器在 enterprise `apply()` 建立并随账户状态 `ingest`，不能仅挂在当前 `startEnterpriseLlm()` 的模型 provider 内，否则第三方模型运行会漏掉轮数/时长。第三方直连模型的运行元数据可被观察，但其 Tokens 不进入中央计量，本接口说明 Token 数据源为平台已计量调用。

采集器维护 operation 的内存起点，闭合后才上报，不写本地队列。日界线为仍在内存中活动的 operation 发出已确认前缀（`boundary_kind=day_split`），并保留后续开放片段；这不是伪造任务结束。午夜 timer 与正常终止竞争时按同一 cut 序号去重。Host 挂起/时钟逆跳/长时间 timer 断档形成 `capture_gap`，不无条件把断档延伸为运行；没有收到终点的尾段不能延长到查询时刻。


实现补充：

- rc.5 的 `SubagentManager.start` 内部委派首条输入也是 `source.kind=user`，但无rpcId；只有该类subagent输入不计主动轮数，也不作为直接owner证明。真实人工 `Remote.prompt` 带rpcId仍计轮；普通根会话保留message.id回退。
- Headless企业插件只持有一个Host账户，web-auth grant不是每位访问者的企业凭证。显式foreign principal、未知执行和无法证明归属的liveshare不由Host代发；混合owner/foreign turn保留已确认owner提交并产生capture_gap。没有新增多用户凭证池。换账号时隔离旧running turn、尚未claim的旧消息及迟到根解析；后续明确owner新turn才恢复。
- 公开Hook的真实Cordis/SessionStore/AgentLoop与企业apply已用第三方合成模型跑通；这是进程内和HTTP隔离验证，未启动完整Headless子进程或真机页面。

### 4.4 原始埋点格式与采集接口

#### 默认身份上下文（所有受本仓库控制的新埋点）

`UserContext.tenant_id: int | None = None` 与 `user_id` 同级。`None` 只为反序列化旧记录兼容；**新写入前必须取得可信正整数 tenant**。公共 logger 在调度异步/线程前捕获可信 tenant；缓存键为 `(tenant_id,user_id)`。后台调用方传已验证的源 tenant，或在 `tenant_execution_scope(tid)` 中调用；缺少可信归属时记录诊断并放弃该条统计，不能默认写为 1。

单租户关闭隔离的部署由现有可信上下文解析规则提供 tenant 1；这与“请求缺租户直接补 1”不同。用户上下文provider读取失败时，普通logger诊断并放弃该条统计，不能改 tenant 或冒充成功。SQL用量同步对目录中已不存在的已确认成员保留ID及未归属标签，不因其缺少当前部门丢弃用量。

登录/auth/login及旧/user/login处于中间件免检查bypass上下文，必须由调用方显式传已验证identity.tenant_id；公共logger继续拒绝无可信归属的bypass调用。

公共层仅定义 DTO、context provider Protocol 和 setter；用户领域 `user/application/telemetry_context.py` 经所属 repository 读取上下文，`telemetry/composition.py` 注入。FastAPI lifespan、Celery 初始化、独立 Linsight worker 三个组合入口均注册；common/core 不再直接 import 用户 domain 或为统计开启全局 bypass。

原始日志示例（序列化后的实际 ES 外形；ID/数值仅 fixture）：

```json
{
  "event_id": "9d295b9afc5342b39e97392c195e03ac9d295b9afc5342b39e97392c195e03ac",
  "event_type": "dsh_user_submission",
  "timestamp": 1796092800,
  "trace_id": null,
  "user_context": {
    "tenant_id": 6,
    "user_id": 42,
    "user_name": "member-42",
    "user_department_infos": [{"department_id": 10, "department_name": "D10"}],
    "user_group_infos": [],
    "user_role_infos": []
  },
  "event_data": {
    "dsh_user_submission_event_name": "dsh_user_submission",
    "dsh_user_submission_schema_version": 1,
    "dsh_user_submission_submission_id": "prompt-request-1",
    "dsh_user_submission_root_session_id": "conversation-A",
    "dsh_user_submission_agent_session_id": "conversation-A",
    "dsh_user_submission_accepted_at_ms": 1796092800123,
    "dsh_user_submission_capture_version": 1
  }
}
```

事件字段（除 event_id/type 外均在各自 event_data 下，序列化后加表中 event_type 前缀）：

| event_type | 必填业务字段 | 可空/条件字段及用途 |
| --- | --- | --- |
| `dsh_user_submission` | `schema_version=1`、`capture_version=1`、`submission_id`、`agent_session_id`、`accepted_at_ms` | `root_session_id`、`root_resolution_reason`；无正文、附件名或附件内容；计轮不要求 root 已解析 |
| `dsh_agent_span` | `schema_version`、`capture_version`、`span_id`、`agent_session_id`、`span_type`、`observed_at_ms`、`boundary_kind` | `root_session_id`、`parent_session_id`、`turn`、`step`、`related_call_id`、`wait_scope=call\|agent`、`started_at_ms`/`ended_at_ms`、`source_start_seq`/`source_end_seq`、`partial_reason`；正常闭合起止必填，缺边界只能是 gap，不作为正时长。gap 有已知起点时，起点到 observed_at 只作质量受影响范围，不转成有效运行 |
| `dsh_client_capture` | `schema_version`、`capture_version`、`collector_instance_id`（插件激活随机 ID）、`observed_at_ms` | `runtime=desktop\|web`；登录/插件激活及每个统计日一次，说明有支持该版本的采集器；不证明连续在线或零丢失 |

`span_type` 只允许 `driver`、`model`、`tool`、`wait_user`、`retry_backoff`。`boundary_kind` 为 `closed`、`aborted`、`day_split`、`gap`。普通终止成功/失败均可闭合；不采集自动任务或内容分类。

提交 ID 优先取接受消息的 `source.rpcId`，无 RPC 时取其原始 `message.id`；**不把 root/session 拼入提交去重键**，以免复制后同一输入被再计一次。只接受 fresh user insert，正常重新发送新的输入产生新 ID。后台技术 retry 和同一 ID 重报不增加轮数。

新事件 `_id = SHA256(可信 tenant,user,event_type,逻辑 event_id)`（对规范编码元组求hash），服务端存储的顶层 `event_id` 同步规范为这个值，供 raw 按 `timestamp,event_id` 稳定分页，不排序 ES 的 `_id` 元字段。提交的逻辑 event_id 由 submission_id 决定，span 由 operation/原始边界/cut 序号决定，capture 由 instance/date 决定。raw 使用 create，重复 409 视为已接收并忽略，不覆盖第一次接受时间/根归属；普通老事件保留随机 ID 的兼容写法。无另一个持久去重账本。

**`POST /api/v1/dsh/telemetry/events`**：

- CREDENTIAL route与外围CustomMiddleware的精确DSH_CREDENTIAL_ROUTES同步登记POST路径；旧浏览器Cookie不能先于Desktop principal选身份。
- 复用 `desktop_principal`、当前 Desktop/Headless 已有 access token 与 `RequestScope.CREDENTIAL`；重新进入 `principal_scope(principal)`，用可信 tenant/user 创建 UserContext，忽略不了的额外身份字段直接拒绝，绝不相信 body 的归属。
- 请求 `{ "version": 1, "events": [...] }`；每条是上表对应类型的严格 DTO，身份字段不在请求模型中。先 streaming 限制 body 256KiB，再解析最多 32 条；额外字段、非法枚举、非安全整数时间/ID 超长、逆序完整区间整批拒绝。gap DTO 单独校验，不能伪装闭合区间。
- 成功 `resp_200(data={"accepted_count":32,"ingest_status":"queued"})`。32 仅为示例；重复项也表示已接收，不能当成新轮数。外部 ES 后续失败记录日志，不回滚业务消息。
- 客户端 1s 或 32 条 flush；单实例队列最多 256 条/512KiB，单次请求 timeout 5s，事件内存 TTL60s，最多两次网络重试且复用原 ID。溢出、过期、认证/连接变化时丢弃并汇总诊断；不阻塞模型或工具。认证刷新仅复用现有受控传输的一次刷新重试。
- Desktop 新增 broker 白名单 `/v1/usage/events` 与 `EnterpriseService.reportUsageEvents()`，沿用 connectionKey/epoch、连接前后校验和取消。Headless 使用已有 Desktop session token；不能用通用 EnterpriseClient 的 web-cookie 交换替代这条凭证契约。登出/换账号/换服务器清理 pending、open spans 与订阅，旧事件不得由新账号代发。
- 既有 `/dsh/config` 是冻结旧路径，在其能力响应中可选增 `usage_telemetry:{version:1}`；客户端旧版本忽略该字段，新版本缺协商则不启用。服务端settings为 `client_usage_telemetry.enabled=true`、`start_date:date|null=null`；省略配置或只设起点时默认启用，显式 `enabled:false` 仍关闭。该默认值按 2026-12-03 用户指示调整，与审计开关独立；不覆写部署中已有的显式 false。仅enabled=true广告能力，start_date提供支持起点。关闭采集能力不禁止已有历史查询或显式补跑；不创建含config的新URL。
- Headless在连接建立时协商该可选能力；30秒周期读取当前账户状态，Desktop沿既有broker状态/元数据刷新。这里不是30秒远程热探测；服务端运行中开关变更通过现有元数据刷新或重新连接/登录生效，与Beat配置按现有流程重载一致。

#### ES mapping 与旧生产者

raw `user_context.tenant_id` 为 `long`；mid 顶层 tenant 为 `keyword`，与既有 user_id 相同风格。新毫秒字段为 `date/epoch_millis`，所有标识为 keyword；未知值保持 null，**不设置 `null_value=1`**，默认 1 只在读谓词处理。

同步/异步ES客户端分别先完成自身client初始化，再共享mapping就绪标记；ES SDK的ObjectApiResponse先取body再按Mapping处理。缺tenant字段且有效dynamic为false的旧mapping在PUT之前拒绝；raw的user_context对象可显式覆盖根dynamic，已存在可索引tenant字段不会误拒绝。补mapping不会使历史_source中的未索引显式值自动可查，这类schema不能安全套用missing默认1；不启动回填。继承/覆盖规则见 [Elastic官方dynamic文档](https://www.elastic.co/docs/reference/elasticsearch/mapping-reference/dynamic)。

初始化需对已存在的 raw 和本仓库维护的 mid 索引执行 additive `put_mapping`，验证后才能标 initialized。所有注册可读的旧中间表索引也需预检 tenant 字段可索引，未声明时补 additive mapping；类型冲突、index:false 或无法确认时拒绝读取并诊断，不能静默当成全历史。失败不得仍向可能未索引 tenant 的映射写新记录，否则子租户值可能被 `exists` 漏判为旧数据。该动作只改元数据，无 update_by_query、reindex 或文档迁移。

已有四个开源SQL/raw中间表生产继续。app/knowledge取记录自身tenant，raw取显式user_context tenant（旧raw缺失按读兼容归1）。全局User没有业务租户列：旧mid_user_increment的原指标是全局身份创建数量，用户领域以明确的dataset契约将这份全局统计归到租户1，不将其改成入租人数，也不以当前/最早成员关系猜创建归属。该全局统计范围不改变用户本人所属租户，更不成为业务事件缺tenant时的默认写法。不能用用户当前租户代替源 tenant，也不能在全程 bypass 的旧任务里读取一次“当前租户”给所有行填值。受影响的源导出通过所属领域应用接口补 tenant，不扩大旧 API 层跨模块调用。

本仓库外的商业旧写端不是这三张新表的生产依赖。若部署仍让旧写端生成不带 tenant 的新文档，这些文档按规则只能被解释为租户 1；开启子租户统计前，部署方须升级该写端使其保留源 tenant，或停用其相关旧生产任务。不能声称 raw 加了 tenant 就自动修复所有外部中间表；本期不改 Gateway 新建表。

### 4.5 三张 T+1 中间表

均复用 BaseMidTable/bulk，显式声明 mapping，不使用 SQL 新表。公共字段为 `tenant_id`、`user_id`、`user_name`、已有 groups/roles/departments、`timestamp`（秒）、`doc_key`（稳定 keyword）、`processed_at_ms`、`org_basis`。新原始事件的身份来自服务端；SQL 记录 tenant 来自所属事实。

| 索引 / dataset_code | 粒度与稳定 doc_key | 专有字段与用途 |
| --- | --- | --- |
| `mid_dsh_model_call_dtl_v1` | tenant + `request_id`，一笔真实调用一行 | `request_id`、`event_time_ms=started_at`、`model_id/name`、`status`、`usage_source`、`input_tokens`、`output_tokens`、`total_tokens`、`cache_read_tokens`、`cache_creation_tokens`、`usage_known`、`cache_read_known`、`cache_write_known`、`cache_consistency`；保留 null |
| `mid_dsh_client_activity_dtl_v1` | `record_kind=submission` 时 tenant/user/submission；`capture` 时 tenant/user/instance/day | submission 行存 `submission_id`、`root_session_id`、`agent_session_id`、`event_time_ms=accepted_at_ms`；capture 行存版本、runtime、`event_time_ms=observed_at_ms`、instance。**只数 submission 行**；capture 仅支撑旧客户端/未采集说明 |
| `mid_dsh_active_interval_v1` | tenant/user/业务根/day/`org_key`；未解析根另存标记，不能冒充根 | `stat_date`、`root_session_id`（可空）、`org_key`（部门 ID 集及 basis 的规范 hash）、`active_intervals:[{start_ms,end_ms}]`、`partial_reasons`；保存精确合并区间，不仅是秒数 |

三表都保存stat_date作为普通日分区；replace_day在查旧ID前refresh、bulk成功后refresh，再删除过时ID。该顺序服务普通补跑，不提供并发重算或跨表原子发布。模型名称从既有原始 model_invoke 的 model_invoke_request_id/model_id 与 user_context 的可信 tenant/user 精确关联得到；model_invoke_request_id 显式映射 keyword。每批最多 500 个 request_id，不遍历全库、不按模型 ID 或时间邻近猜调用。源索引/名称尚不存在时保留 unknown_model:<id>，不丢可靠用量；超时、分片失败或分页异常则按原任务失败记录处理。混合已知/未知名称的同模型分组优先展示组内真实名称，全部缺失才显示占位名。

Token 组织口径为 `current_at_sync`，读取当前已有归属并写明；runtime/submission 为 `captured_at_ingest`，使用服务端接收时已有上下文（允许现有 60s 缓存陈旧）。没有唯一主部门，部门集合保留。无目录事实的已确认 tenant/user 保留为历史/未归属；不能因此丢 Token。

**任务入口**：`bisheng.worker.telemetry.client_usage.sync_model_calls`、`sync_client_activity`、`sync_active_intervals`，接收 ISO 日期 `start_date,end_date`，包含前者不包含后者，按 Shanghai 日切。无参数默认昨天；显式参数优先且始终完整重算，不依赖最大 event timestamp 推断已完成。

- 开启client_usage_telemetry.enabled后，Beat `Asia/Shanghai` 每日 00:30 派发，沿用已有队列与 ES 配置；注册于 `worker/config.py`、`worker/__init__.py`。三表独立成功/失败，不建立发布版本。Beat日程在配置加载时建立，变更开关后按现有流程重新加载相关进程配置。
- SQL 导出由 `dsh/application/usage_export.py` → DSH repository 提供，keyset 分页，包含用量未知及失败/取消调用，不能复用旧 `_counted_usage_filter` 将未知行藏掉。`started_at` 缺失但 create/update 落入本批的异常行单独诊断，不能用接收时间冒充调用开始；当日源说明标 partial。
- 后台只在枚举租户时短暂使用所属领域系统接口；业务读取按每租户 `tenant_execution_scope(tid)` + `strict_tenant_filter()` 执行，恢复上下文。不能套旧任务的全程 `_cross_tenant`；SQL WHERE 不手写 tenant。
- raw 读取必须按事实毫秒时间查。闭合 span 用 `start < day_end AND end > day_start`，gap 按其已知受影响范围与日期相交（无已知起点时至少标观察日）；不能只按原始日志写入日期筛选，否则跨日结束的执行及跨日断档会漏前一天。
- 每天重算出该表该租户日期分区的完整目标集合。稳定 ID bulk 覆盖，最后删除本分区不再存在的旧 ID（例如组织 key 变化或区间归并）；失败立即让任务失败，补跑覆盖相同集合。不存在新记录也完成空日同步。删除/写入期间允许暂态差异，不进行 atomic alias swap。
- 日常默认只同步昨天；用量迟到、补对账或埋点迟到按日期显式补跑。首版不自动扫全部历史，也不根据业务计费状态推动另一套同步恢复链路。
- **同步说明**复用 Redis/Celery 任务执行结果，按 tenant/index/day 保留普通最近执行摘要 `{completed_at,range_start,range_end,outcome}`，供“未同步”与“已同步空日”区别，失败保留失败说明；不是业务事件 checkpoint，不用于禁止/提交业务写入、版本发布或绑定查询快照。摘要丢失/过期则返回 `sync_status_unknown`，不能用查询时刻伪造 data_through。记录失败不阻塞业务，补跑可重建；保留 400 天覆盖查询上限。

interval 的每日目标集合先按 agent/turn 配对并归一化，**先扣除匹配等待，再按正向片段的组织标签归属**。不能先按部门过滤掉等待事件，也不能先把不同组织标签的正向片段合并后丢掉标签。span 中已存在的全天/跨日片段按交集裁剪，午夜切片和最后终止片段可共同被 union，无重复累计。

### 4.6 有效时长与 Token 的共同计算契约

#### 执行区间归一化

1. `turn/start → end/abort/day_split` 为 driver，`step/start → assistant/message/attempt/end/abort` 为 model，`tool/call → matching result/abort` 为 tool。没有开始前的 inbox 排队区间。
2. driver 减去该 agent/turn 已知待用户与 retry_backoff；model 减去匹配等待/退避；tool 减去 **同 callId** 的待用户。无 callId 的 agent 级待用户保守作用于该 agent 的正向片段，并标不完整关联。abort 截断拥有该 signal 的片段，迟到 close 不加尾巴。
3. 对同 agent 的剩余 driver/model/tool 取并集。这样“并行工具 A 等用户、工具 B 仍工作”时，只排除等待 A 的部分，B 的有效工作仍保留；单纯人工等待不会因外层 tool/turn 未结束而重新计入。
4. 父 Agent 等子 Agent 响应属于有效等待；人工等待只排除发生等待的执行路径，其他子 Agent 的真实有效区间仍保留。不建立全局等待依赖图。
5. 区间必须是安全整数毫秒且 `end >= start`。零长有效片段长度为 0；缺边界/逆序/时钟断档只产 partial reason；正常关闭以最后已知真实边界为准，无 `now()` 补终点。日界切片只覆盖持续可观察的内存状态，断档不能拿 timer 当前时间硬补。

所有聚合使用同一 `merge_intervals / subtract_intervals / intersect` 纯函数：排序后合并相交或相邻 `[a,b)`，长度为 `b-a`。以整数毫秒计算到最后一次输出再除以 1000，单元为 seconds；不逐段取整或按分钟累加。

令 `S(u,r,Q,F)` 为已经按 tenant、成员、组织条件 F 过滤、且与查询 Q 求交集后的有效区间集合：

```text
absolute_active_seconds = Σu Σr length(union(S(u,r,Q,F))) / 1000
relative_active_seconds = Σu length(union(⋃r S(u,r,Q,F))) / 1000
```

绝对在同一成员/业务主对话内合并主子与多尝试，再加各根；相对再跨该成员的根合并。不同成员始终相加。缺根的片段不进入两种时长的已确认小计，并使相应范围标 partial/不可用。部门筛选发生在本次 union 之前；取 scope 总量时再次合并其选中集合，不能相加各部门行。

**同一底表分别查询两个时长**：固定 API 请求 `metrics:["absolute_active_seconds"]` 或 `["relative_active_seconds"]`，也可同次请求二者；都读 `mid_dsh_active_interval_v1`，差别仅在上述第二层分组。不会为相对时长另采一份可重复的数据。

| 时间 fixture（表内区间单位为秒） | 绝对秒 | 相对秒 | 验证要点 |
| --- | --- | --- | --- |
| u1/rootA `[0,600)`，其子 `[120,420)` | 600 | 600 | 子执行不重复加 |
| u1/rootA、rootB 同为 `[0,600)` | 1200 | 600 | 跨主对话只在相对去重 |
| u1 与 u2 各 `[0,3600)` | 7200 | 7200 | 不跨成员 union |
| driver `[0,600)`，独占待用户 `[120,420)` | 300 | 300 | 间隙排除；若另一个工具同段在运行，则保留其有效交集 |
| Shanghai 23:55～次日00:05 | 300/日 | 300/日 | 查询与 bucket 均用交集 |

#### Token 与轮数

Token 只消费 DSH 已取得的 `usage_source in {PROVIDER,RECONCILED}` 且非空合法 I/O；不按成功状态过滤。保留未知调用以返回已知小计与 partial，而不是把它们隐去。输入 I 已包含缓存读 R 和缓存写 W，输出 O：

```text
total = I + O
demo_breakdown = [input_without_cache_read = I-R, cache_read = R, output = O]
cache_creation = W  （单独明细，绝不再加到 total）
active_submissions = distinct(tenant_id, user_id, submission_id) 只取 submission 行
```

I=1000/R=600/W=100/O=200 → 400/600/200，总计1200；W未知且R已知仍可三分。R未知或已知缓存矛盾时，对应调用的三分不可用，I/O/total 仍保留；同一结果桶只要有此类调用，完整三分标 unavailable 并带原因，不给一组三项冒充该桶完整总量。缓存写自身可独立 partial。所有调用用量未知则 total 为 null；有部分已知返回已知小计及 partial。

模型分组只影响 Token，删除/改名模型以原 ID/历史名或 `unknown_model:<id>` 保留。旧调用次数能力保持原含义，不改成主动轮数。轮数已接受后失败/取消仍计，未接受、空 retry、纯工具问答及内部输入不计。

### 4.7 租户、权限与所有读入口

新公共纯 helper `common/telemetry/tenant_scope.py` 输出 ES 过滤，依赖 common DTO/core context，不 import domain。服务端先验证目标 tenant 为正整数，再构造不由请求模型接收的 immutable `TelemetryReadScope`。业务 SQL 仍用上下文自动注入，ES 则必须显式加下列谓词。

对 mid 顶层字段，租户 1 的过滤为：

```json
{"bool":{"should":[{"term":{"tenant_id":"1"}},{"bool":{"must_not":[{"exists":{"field":"tenant_id"}}]}}],"minimum_should_match":1}}
```

租户 T>1 为 `{"term":{"tenant_id":"T"}}`；raw 把字段换成 `user_context.tenant_id`，使用 long 数值。ES missing 与 null 在无 null_value 时均 `exists=false`；显式 0/其他值不会落入默认 1。可信**请求**没有 tenant 时是拒绝，不套“历史记录默认1”。

| 入口 | 资格与必做范围传播 |
| --- | --- |
| 固定分析 API | 用 `UserPayload.get_login_user` 解析认证身份，经 `is_admin()` 校验系统管理员资格；actor 必须为交互用户且数据范围为 `DATA_SCOPE_ALL`，仅使用可信管理视图 tenant |
| 旧看板组件 | 原 board `visible` 通过后解析 scope；对被 F066 缩窄的 actor 拒绝统计导出，不能因超管快捷判断绕过；保留普通已有看板可见用户 |
| 普通/组合/虚拟子查询 | `DataQueryService` → 每次 `SearchParameters` 带内部 scope，QueryBuilder 最终 root bool.filter 强制 AND；query_formula 两次查询、sum_field、index/常量虚拟等所有分支共享 scope；不把 scope 放入可编辑过滤列表 |
| 字段枚举 | 保留数据集可访问/字段/index allowlist 与菜单资格，去掉 active user ID terms；同一 tenant 谓词作为根过滤，无跨租户枚举 |
| 三张新数据集的组件适配 | 获取同一 scope 后调用 §4.8 共享服务；不能自行换成 sum 或在无 scope 时 fallback 原引擎 |

系统管理员也只查询当前已验证的管理视图 tenant；本期 body 不接受任意 tenant_id，不提供全租户统计。新增路径纳入现有管理视图解析规则，使前后端切换租户时 scope 一致。部门选择只缩小已授权租户内数据，不是部门经理新授权。

### 4.8 查询契约、预算与旧看板复用

**`POST /api/v1/dsh/usage-analytics/query`**，仅看 T+1 ES，不获取需要开启计费运行时的 `get_runtime()`。DSH endpoint 是适配入口，调用 `telemetry_search.application.usage_analytics.query_usage(scope,query)`；计算与仓储归 telemetry_search。请求先限制 JSON body 256KiB，再按 strict DTO 解析，额外字段拒绝。

请求示例（四种 metric 可任意选子集）：

```json
{
  "start_at": "2026-12-01T00:00:00+08:00",
  "end_at": "2026-12-02T00:00:00+08:00",
  "timezone": "Asia/Shanghai",
  "granularity": "hour",
  "department_scopes": [{"department_id":10,"mode":"SUBTREE"}],
  "user_ids": [],
  "token_model_ids": [],
  "metrics": ["tokens","active_submissions","absolute_active_seconds","relative_active_seconds"],
  "group_by": "member",
  "include_zero_members": true,
  "include_previous": true,
  "per_capita": false,
  "sort": {"metric":"relative_active_seconds","direction":"desc"},
  "offset": 0,
  "limit": 100
}
```

| 字段/选项 | 行为 |
| --- | --- |
| start/end | 必须有时区，转 UTC 毫秒；start<end。UTC/Shanghai转换、覆盖的完整统计日及上一周期必须均在时间库可表示范围内，非法范围在DTO阶段拒绝，不留到仓储/分桶抛异常。上一周期 `[start-(end-start),start)`，条件相同，不接受独立 prior 筛选 |
| timezone / granularity | 固定 Shanghai；`day` 或 `hour`，生成完整日期格/小时格，头尾按查询边界裁剪。hour 请求最多7日，可返回单日24格 |
| department_scopes / user_ids | 为空表示不额外缩小；DIRECT 精确匹配已有部门集合，SUBTREE 按当前已授权树展开；部门多选取并集，再与 user_ids 交集，先过滤后聚合。user_ids只校验格式，不以“当前必须是有效成员”拒绝历史ID；事实仍强制tenant过滤 |
| token_model_ids | 只过滤 Token；返回 `effective_filters` 说明作用。`group_by=model` 只允许 Token；请求模型轮数/时长拆分拒绝 |
| group_by | `none/member/department/model`；department 使用请求 scope 的 DIRECT/SUBTREE 比较行；未指定部门 scope 时使用目录直属行，并保留历史/未归属行 |
| include_zero_members | 与当前已授权目录作补集生成行，不能反向删事实；没有 runtime 支持证据的指标仍为 null，不填0 |
| per_capita | 只对 department 行启用；分母为查询时每行当前范围全员去重集合（含零记录），若有 user_ids 则再与其取交集；本期和前期共用该集合；零分母 null，历史/未归属行无当前分母也为null；不返回人数卡片 |
| sort/offset/limit | sort metric必须在本次请求指标内；先计算**全范围所有行**、total、buckets、row/column totals、peak，再稳定排序/分页。null 在尾，同值按 group_id；分页只裁 groups/group_buckets，不改全局值 |

首版预算：day 最多366日；hour 最多7日；部门选择≤200、成员选择≤1000；全范围最多50,000候选主体，内部最多1,000,000个有事实的主体/时间格，每次响应最多200,000个指标值格（包含分页格、全量row_totals/per_capita、重复列、峰值、Token构成及前期）；各查询及前期合计最多扫描1,000,000张新表事实文档/1,000,000个有效区间。分页limit≤500。零行参加全局排序，但零/不可用的稠密格仅为分页主体展开，避免34,800成员×整月先创建全部空格。超限 `17024` 返回命中的限制，建议缩小周期/范围，不返回部分全量。计数内部 Python int，输出必须在 JSON 安全整数范围；溢出同样明确拒绝，不通过 ES double 或 JS Number 静默丢精度。

查询先从 ES source repository 按稳定 `doc_key`/事实时间 search_after 分页读取，过滤 tenant、日期、成员、部门；流式归约 Token/提交，对 duration 保留预算内必要区间后归并。不使用大 terms 的 top-N 当作完整成员全集，不使用近似 cardinality 计轮。不依赖 PIT；T+1 正在重跑时允许普通 ES 读的暂态差异，但无变化批次的全量/桶/分页都用同一计算口径。

成功 envelope 为 `resp_200(data=UsageAnalyticsResult)`，外形约定：

| 响应字段 | 契约 |
| --- | --- |
| `scope`、`effective_filters` | 已验证目标 tenant、日期、时区、组织口径、Token 模型过滤作用域；无任意 tenant 选择 |
| `totals` | 全部已筛选事实独立计算的四指标；未请求项不返回 |
| `buckets` | 整个查询范围的 day/hour，非当前分页行的和 |
| `groups`、`group_buckets`、`total_groups` | 全局排序后的分页主体和对应格；主体可为历史/未归属，不靠当前 active 名单过滤 |
| `row_totals`、`column_totals`、`peak`、`groups_overlap` | 行按其实际范围独立算；列/峰值先全范围算再分页；父子、多任职、同成员跨组织并发等不可加分组标明 overlap，不能把行和冒充 scope total |
| `token_models`、`token_breakdown` | 同范围 Token 的模型分项与三分/写缓存明细；ID稳定，未知独立表达 |
| `previous` | 相同结构的前期汇总/桶；变化额/率仅双方availability均complete时算，partial/unavailable均返回null与原因。前期0、本期0变化率0；前期0、本期>0率null并标 previous_zero |
| `per_capita` | 同一个本次目录分母算本期/前期；附 `denominator_policy=current_directory_all` 与是否可算，不新增人数覆盖卡片 |
| `freshness` | 每个源/日期的最近普通同步结果、支持起点、`last_sync_at/data_through` 可空；不返回虚构统一批次号 |
| 每个指标值 | `{value:number\|null,unit:tokens\|rounds\|seconds,availability:complete\|partial\|unavailable,reasons:[]}`；partial 的 value 是已确认小计；未知不伪装0 |

对支持范围、同步、质量分别判断：

- Token 在已成功同步的支持日期没有调用可为0；调用全部未知为null，部分未知为已知小计+partial。
- runtime 先由当日 capture 或实际 submission/span 确认存在 v1 采集；capture 是普通事件，**不声称客户端持续在线**。当天支持起点前、没有支持证据的成员/日期、旧客户端均返回 `no_capture_evidence`/`before_support`，不是精确0。支持后成功同步的空范围可为0；gap/缺根只影响其依赖的指标。
- 多日/多成员中混有不可用部分，保留可确认小计并标 partial；全部不可用为null。只返回已收集事实的口径，不新增全量采集证明；所选目录用于提示范围内无支持证据，不能通过只保留有记录成员冒称完整。
- 未同步/同步摘要未知与历史不支持分别给出 `not_synced`/`sync_status_unknown`/`before_support`。展示截止信息来自任务结果，不能用“当前时间”代替。
- 成员互不重叠时相对时长可相加；部门行只要共享成员/区间，就属于 overlap，即使记录的部门标签不同也不能推断相对值可直接相加。scope total 永远独立 union。

**旧看板适配**：在现有数据集初始化/登记路径增加以上三个 code，不建立新配置存储。组件内仅对这三个 allowlist code 静态分派到共同服务，普通老数据集仍走原引擎。新配置公开 metrics、member/department/time（Token 可model）及支持的 sum/display 操作；duration 标 `is_virtual=true` 以符合现有编辑器单虚拟指标规则，但“虚拟”只作配置提示，实际 union 由静态 adapter 执行。token/rounds 也由 adapter 使用统一质量/毫秒边界，不靠旧 timestamp 秒过滤。

既有安装不再依赖数据集总数为0才登记新code：初始化逐一ensure三个内置code，唯一约束竞态在所属repository回滚并读取胜者，不覆盖用户自定义配置。旧组件timestamp秒范围原来包含结束秒，adapter转换为毫秒半开区间时end增加一秒；不拿旧秒过滤直接查询新表毫秒字段。

适配只接受成员/部门ID等于/包含、时间范围、已声明分桶和排序；不支持任意脚本/公式/模型时长维度。现有组件 `DataQueryResult.dimensions/value` 保持，**可选新增 availability/freshness 元数据**，不能把 null 转0；固定 API 可同次查四指标，旧编辑器仍遵守既有虚拟指标一次单项限制。不同 panel 每次构造自身 query，不用模块全局日期/上次筛选缓存。跨租户缓存若后续添加，key 必须包含 scope 与完整条件；本期不新增结果缓存框架。

平台「使用分析」独立查询概览、热力图及部门对比。固定接口以原始 Token、次数和秒为计量单位；概览、对比与 Token 构成在展示时按量级选择单位，保留零、正值和缺数的区别，排序与条长使用原始数值。热力图使用服务端全范围的 `peak[metric]` 及 `bucket_start`，按完整性标记部分数据，分页和列合计不得改变单格峰值。

平台页面由 DshPage 懒加载 UsageAnalysisLive，沿用 DshTenantScope 的用户/租户 key 重建页面状态；React Query 的 key 同时包含读取人、租户和完整查询。概览、热力图、对比分别管理周期和组织筛选。API 层校验响应的实际租户、日期、时区和组织范围；旧 `tab=usage` 定位到 `usage-analysis`。已被替换的 PolicyView 和其专用组件测试移除，既有用量 API 及共享组件保持。样式按原顺序分为两个不超过 600 行的文件，拼接字节与原 PR 一致。

F002 与聚合使用同一 `_require_usage_reader`，返回已认证 UserPayload，由两个依赖分别取得统计 scope 或 scope/读取人，不能把 scope 误当用户。两类固定读取入口统一要求系统管理员及完整数据范围；原看板可见资格继续原逻辑。浏览器的 DSH 命名空间默认走独立凭证，固定聚合和提交明细的 POST 必须显式纳入已有管理上下文；Desktop 采集保持原独立凭证。

### 4.9 模块职责与文件边界

| Owner / 文件 | 做什么 | 不做什么 |
| --- | --- | --- |
| common telemetry schema/service + `common/telemetry/tenant_scope.py` | DTO、logger、可信 tenant 捕获、ES谓词、注入 provider 接口 | 不 import 用户/DSH/统计 domain，不解析任意用户的当前租户为历史归属 |
| `user/application/telemetry_context.py` + user repository | 读取可信范围内的当前用户名称/组织上下文 | 不替代业务事件 tenant、不负责 ES 计算 |
| `telemetry/composition.py`、main/worker/linsight 组合入口 | 装配 provider，覆盖三个运行进程 | 不成为新业务规则层、不靠懒加载反向 import 规避 C1 |
| `dsh/api/endpoints/usage_telemetry.py`、`usage_analytics.py`、`dsh/api/usage_body.py` | 严格入参、身份与固定统计接口的系统管理员资格、标准响应与错误 | 不直接查 SQL/ES，不跨 import 别的 api 模块，不要求开启计费才能查历史 |
| `telemetry/application/ingest_client_usage.py` + `domain/services/client_usage_ingest.py` | 可信身份补充、事件 DTO 与普通 raw 写入 | 不实现业务 prompt 接受、不落 SQL 统计账本 |
| `user/application/global_user_telemetry.py` + owning repository | 全局User创建的Root统计范围、三列keyset导出 | 不用成员关系推断归属，不改注册/登录业务，不增加SQL列 |
| `dsh/application/usage_export.py` + owning repository | 可靠/未知用量事实的有界分页导出 | 不调用模型、不重扣费、不新增 credit 计算 |
| `department/application/statistics_directory.py` + owning repository | 已授权当前目录、部门树、全员及显示 DTO | 不将目录成员集变成统计事实授权白名单、不建立 HR 历史系统 |
| `telemetry/domain/mid_table/client_usage.py`、`domain/services/client_usage_sync.py`、`domain/repositories/client_usage_raw.py` + `worker/telemetry/client_usage.py` | 三表 mapping、按日归一化/bulk/重跑、普通同步摘要 | 不新增 Gateway 表、版本发布、全局业务 bypass 或本地共享文件 |
| `telemetry_search/application/usage_analytics.py` + domain services/repositories | 同一查询DTO/计算、区间纯函数、ES读、目录编排、静态组件adapter | service不直接ORM；不复制DSH计费/部门数据库查询 |
| 既有 dashboard/component/search_engine | 强制 scope 全分支传播、枚举兼容、只对新code适配 | 不改老模型调用次数意义、不暴露任意索引/可编辑tenant过滤 |
| 企业 `usage-harness.js` / `.d.ts` | 版本接缝、根/operation/等待/重试映射 | 不替换内部方法、不复制内容、不发HTTP |
| 企业 `usage-telemetry.js` / `.d.ts` | 协商、capture、内存批次、连接生命周期 | 不写WAL/磁盘、不决定计费、不由renderer点击计时 |
| 企业 `index.js/contract.js/desktop/credential-broker.ts/enterprise-service.ts` | 组合、能力与严格传输DTO、原有凭证接缝 | 不更改src/host/src/main/src/preload/公共plugins/patches |

组织目录必须区分业务租户与挂载部门的物理owner：挂载叶租户6的部门可存储在租户1，目录repository先验证授权root path与排除子树，再在窄存储scope读取并与确切user_id相交。public statistics_member_departments(_sync)只返回授权子树DTO；用户provider先释放User session再调用它，避免双连接占满连接池。事件仍写业务tenant6。

业务服务经 repository 读写；ES 中间表原有类可作为所属领域基础设施继续复用，不因本特性重排全仓。受影响的 common 越层读取必须一并收回，不能以“旧代码本就如此”新加域依赖。

## 5. 已知坑 / 反直觉事实

| # | 已核查事实/设计护栏 | 不知道会怎样 | 在哪处理 |
| --- | --- | --- | --- |
| 1 | `DshModelCall.session_id` 是登录会话 | 把一个登录内所有对话并成同一主对话，绝对时长偏小 | `usage_export.py` 不拿它作为 runtime root；`usage-harness.js` 按 Session header解析 |
| 2 | 普通 fork 也有 parentSession；subagent 激活可以异步、父已idle | fork 时长错并、异步子执行漏计 | `usage-harness.js` 仅按 origin=subagent追溯，根内union |
| 3 | running、turn和tool跨度都可包含人工等待；并行工具有独立有效工作 | 直接running累计包含发呆，或一刀扣等待漏并行工作 | `usage-harness.js` 采等待；interval normalizer分lane扣除后union |
| 4 | inbox接受先于执行，空prompt被标retry；问答不是fresh user输入 | 用执行/调用计轮会丢排队取消或多算工具回传 | `agent/inbox/inserted` 过滤source与内容存在性，submission_id去重 |
| 5 | `BaseTelemetryEvent.model_dump` 给字段加event前缀 | 按裸started_at查询会全部漏数 | raw repository统一解码与带前缀mapping，边界fixture回归 |
| 6 | BaseMidTable common mapping覆盖子类；timestamp为epoch秒 | 子类改timestamp毫秒不起效，查询日期错千倍 | 新增event_time_ms/active_intervals，不覆盖旧timestamp |
| 7 | raw与mid使用不同ES配置；当前部署相同不是契约 | 换部署后raw扫描空，误报0 | BaseMidTable源client修正，双ES集成验证 |
| 8 | 旧日期helper会用最大timestamp覆盖显式start | 补跑过去日期没有真正重算 | 新任务独立range解析，以完整日期集合覆盖 |
| 9 | 既有租户SQL默认可能可见leaf+root，worker可继承bypass | 子租户Token混入root，组织补充越界 | 新worker逐租户execution scope+strict；查询scope不可编辑 |
| 10 | current active用户白名单不是历史归属 | 迁租历史被错给子租户，离职历史从root消失 | `get_dataset_field_enums()`与所有ES读取统一tenant谓词 |
| 11 | 不带tenant的新旧外部writer无法从文档年龄可靠区分 | 误以为加raw字段就覆盖商业表，子租户归属仍丢失 | §4.4部署前置检查，外部writer保留tenant；不启动回填 |
| 12 | W已含在I中，R/W未知互相独立 | 重复加缓存写或把未知读缓存当0 | Token reducer独立质量状态与400/600/200 fixture |
| 13 | 跨日span可能次日才写raw；只有终点才报会丢持续多日的前几天 | T+1日统计漏数或被now补成虚假运行 | 午夜已确认切片、raw overlap扫描、gap不延长 |
| 14 | generic虚拟指标不是区间union引擎，且可有多次子查询 | 标is_virtual后错误SUM，或公式第二次忘加tenant | 新code静态adapter + SearchParameters mandatory scope |
| 15 | Desktop token与web bridge cookie不是同一入站凭证 | Headless上报持续401，或换账号旧队列串人 | `reportUsageEvents()`复用原Desktop auth/epoch，统一清空生命周期 |
| 16 | 目录零成员与旧客户端未采集是两回事 | 热力图把不可用伪装0，人均改成活跃人数 | capture支持证据、MetricValue状态；目录全员分母 |
| 17 | 全局User身份无业务tenant，UserTenant最早join也不能证明创建归属；原用户增长是全局身份数量 | 猜成员关系会改口径，直接停产会让旧看板断更 | owning user export明确global_identities/Root统计契约；恢复旧任务，业务事件仍用真实tenant，不核对映射 |
| 18 | subagent内部首条委派输入是user形状但无rpcId | 将系统委派多算主动轮数或误授owner | usage-harness仅抑制该类输入，人工子会话RPC仍保留 |
| 19 | Headless只有一份Host企业凭证；web grant不等于访问者的bearer | liveshare的foreign活动错算到Host账户，账号切换旧turn串人 | 已知owner输入/根证据、混合turn gap、有界旧输入/turn隔离 |
| 20 | 同步/异步logger共用mapping-ready但client各自独立 | 先async再sync时client为None，普通日志静默丢失 | _ensure_index两路均先初始化本端client；双顺序回归 |
| 21 | ES SDK ObjectApiResponse不是collections.Mapping | 实际客户端响应被误判，mock字典测试却通过 | logger/raw/base读取response.body；E2E使用真实SDK transport |
| 22 | dynamic:false旧_source可能已有未索引的显式tenant | 补mapping后把其误识别为missing历史或子租户空日 | 三路径PUT前拒绝危险schema，按effective object dynamic判断；无回填 |
| 23 | 挂载目录物理tenant1与业务leaf6不同；嵌套持有DB session会耗尽连接池 | 部门标签缺失/越界或连接阻塞 | narrow目录application验证子树，user provider先关闭owning session |
| 24 | 已有安装的数据集总数非0，内置code登记还会发生并发 | 新code永远不出现或启动unique冲突 | ensure_builtin逐code、所属repository处理竞态、保留custom配置 |
| 25 | 旧组件结束秒包含，固定新API结束毫秒不含 | 边界最后一秒漏数 | usage_component转换旧end+1秒；新DTO始终半开 |
| 26 | AwareDatetime可解析的年份不保证时区转换/整日分桶仍可表示 | 极端年加时区、次日或前期时抛OverflowError，HTTP变500 | UsageAnalyticsQuery先验证UTC/Shanghai、整日边界与前期，返回invalid_query；不影响正常历史范围 |
| 27 | 登录入口的外围中间件会设置bypass，即使身份已有可信tenant | 共用logger新增拒绝后，旧user_login在成功登录时全部丢失 | 新旧密码登录调用方显式传identity.tenant_id；实际logger回归1/6与不同ambient tenant |
| 28 | route CREDENTIAL标记不自动覆盖外围CustomMiddleware精确入口表 | 旧Cookie可抢先导致合法Desktop上报400/401 | POST采集路径同时登记owns_dsh_credential；真实middleware/admission配对回归 |
| 29 | 旧用户增长ID可能已带显式非Root租户；mget与search刷新时点不同 | 盲覆盖会重归属历史，盲换ID会重复Root计数 | UserIncrement批次验证目标归属；确认外租户才用稳定备用ID，不可见时明确失败待重试 |
| 30 | 共享api_errors源文件不是两套SPA运行时读取的最终文件，产物也需要提交 | 六份产物缺键，Frontend Quality在locale check阶段失败 | 运行packages/locales/scripts/build.mjs生成两套三语言产物，再执行--check及check-i18n；不手改产物或放宽门禁 |
| 31 | ES的HTTP200仍可能有timed_out=true或_shards.failed>0，空hits不证明完整空集合 | raw读取可能误清旧日统计，分区漏旧ID，查询可能返回假0或不完整成功 | raw、partition、query每页先验完成标志再消费hits；任务failed/API503，恢复后普通补跑 |
| 32 | inputOwners只记录采集世代；claimed/pre-step可能包含内部retry或空user | 将无主或受限共享根错误授予Host账号，采集其他执行 | inserted与observeInputs共用非空user/显式RPC retry准入；内部续跑只能继承已有owner；8拒绝/8允许配对回归 |
| 33 | 实际看板路由带/telemetry前缀 | 错登记/api/v1/dashboard会让组件/枚举沿登录租户读取，忽略管理选择 | 管理中间件登记/api/v1/telemetry/dashboard；挂载真实router回归超管1/6与普通用户，不扩大telemetry其他路径 |
| 34 | 新模型维度keyword字段未自动带.text | 旧枚举非空keyword查询命中不存在的子字段，返回空选项 | model_id/name沿用共享single_char_analyzer的.text；已有试运行文档可指定日普通重算，无tenant回填 |
| 35 | 旧turn首次end即删除隔离标记，根隔离缓存有2048项容量 | 根缓存淘汰且新owner重新证明后，旧turn迟到model/tool可能归新账号 | 已结束旧turn用null保留4096项有界marker，has仍拒绝旧事件；不再将session当旧执行仍开放，正常新owner retry可继续 |
| 36 | 旧用户增长cursor搜索也可能返回HTTP200的超时/失败分片 | 不完整页被当可信游标或空结果，破坏普通增量读取的完整性判断 | 读取hits/返回cursor前拒绝partial；保持Root/missing谓词和普通任务失败路径 |
| 37 | page×bucket只覆盖部分响应，row_totals/per_capita等保留全范围 | 全量行/前期/构成等绕过200000格限制 | 呈现前计每个实际MetricValue，含重复列/全量行/峰值/Token构成/前期；不改变全量行契约或截断 |
| 38 | 一个成功空日不能确认另一个缺失/失败日为0 | 空事实多日范围被报0/partial而非null/unavailable | Token空范围只有完整日存在且source无不完整原因才确认0；已知非零小计仍partial，分桶/前期/成员同口径 |
| 39 | scope拒绝继承通用invalid_request_error | DSH调用方不能按权限失败分类403 | 17022保持code/HTTP不变，仅显式permission_error；真实HTTP拒绝与无data回归 |


| 32 | 计量 SQL 只有模型 ID，但原始 model_invoke 已存调用时名称；Chat 父 trace 不是逐调用 ID，原生 Responses 不经过通用模型回调 | 所有名称变成 unknown，或多次调用串名；直接补查当前模型表会改写历史含义 | 原始事件增加 request_id，补齐四种 Chat 装饰器及 Native 采集；T+1 按 tenant/request/user/model 批量关联，缺失/冲突保留未知 |

## 6. 对外契约与依赖

### 6.1 Outgoing（新增/兼容扩展）

| 契约 | 形式 / 消费者 | 兼容承诺 |
| --- | --- | --- |
| `/api/v1/dsh/telemetry/events` | POST / 企业Host | 严格v1元数据批次；queued非持久ACK；不接受身份字段 |
| `/api/v1/dsh/usage-analytics/query` | POST / 使用分析管理调用方 | §4.8请求响应；四指标、独立panel；不改变旧`/dsh/usage`含义 |
| `/dsh/config` 可选 usage_telemetry | 已有能力协商 / 企业Host | 保持既有版本与字段，旧端可忽略，新端缺能力不采集 |
| UserContext / BaseRecord.tenant_id | raw nested / mid顶层 | 新记录显式可信tenant，旧反序列化可None；读规则长期不变 |
| `query_usage(scope,query)` / 组件adapter | telemetry_search application Python接口 | scope必填，DTO输入；返回数值+可用性，调用者不能绕过资格检查 |
| `iter_global_user_creations(start,end,page_size)` | User owning application只读接口 / 旧用户增长任务 | 固定global_identities统计范围归Root；原全局创建数量，非业务成员归属；SQL源日期为旧naive口径 |
| `iter_usage_calls(tenant_id:int,start,end)` | DSH owning application DTO接口 / T+1任务 | 实际I/O/cache/null，不暴露计费修改方法；started_at为UTC |
| `model_invoke_request_id` | 既有原始模型埋点可选字段 / 新 T+1 名称读取 | 单次计量请求 ID、keyword；非计量调用可为空；保留父 trace；新分析不补读旧 trace 作为兼容路径 |
| 三张ES索引及dataset schema | T+1 / 旧组件和固定API | 字段明确定义，后续破坏性变更另开版本，不悄悄换单位 |

既有 telemetry 170 模块已实现下列六个错误，并登记constitution C5及三语言 `src/frontend/packages/locales/src/api_errors/{en,zh-Hans,ja}.json`。新DSH路径使用 `DshRoute` 的HTTP错误状态与字符串ClientCode；成功使用resp_200。参数解析显式转换为本特性错误，不改既有DSH错误外形。

| Code | HttpStatus / ClientCode | 场景 |
| --- | --- | --- |
| 17020 | 400 / usage_invalid_events | 非法上报DTO、版本或区间 |
| 17021 | 413 / usage_payload_too_large | 采集/查询body或事件批次数量超限 |
| 17022 | 403 / usage_scope_denied | 无可信统计scope或窄数据权限；既有认证失败仍用既有错误 |
| 17023 | 400 / usage_invalid_query | 日期、维度、聚合或过滤组合不支持 |
| 17024 | 422 / usage_query_budget_exceeded | 全量扫描、格数、主体、数值精度预算超限 |
| 17025 | 503 / usage_dependency_unavailable | ES/目录必需依赖失败，不能返回伪成功0 |

### 6.2 Incoming（已存在依赖与风险）

| 依赖 | 形式 | 变化风险 / 应对 |
| --- | --- | --- |
| Harness rc.5 Session/Agent/loop、approval、questions、retry、subagent | 锁文件+公开类型/源事件 | 改payload/顺序可能漏或多计；升级须跑hook行为fixture；缺hook先标不可用 |
| `@deepseek-ai/cordis`4.1.0 prepend/lifecycle | 公共on/effect/dispose | observer若晚于answerer可能漏等待；测试透明next/失败/取消/重载清理 |
| DSH Desktop鉴权/现有principal_scope | 已有access与请求scope | 普通Web token不能冒用；连接切换作废旧inflight |
| DshModelCall实际用量 | 所属领域应用导出，MySQL/DM8 | NULL、cache未知、迟到对账、缺started_at；保留状态/补跑，不复用成功计数filter |
| 当前组织/用户目录、模型展示信息 | 所属领域application DTO | 删除/迁租/多任职会改名称与当前口径；事实不删除，未知分组可识别 |
| F048、UserPayload、F066 data scope、管理视图 | 既有公开权限入口/可信context | 可见board不授予跨租户数据；窄scope不在本期发明部门权限 |
| statistics ES / business ES / Redis / Celery Beat | 既有基础设施，无新系统二进制或依赖库 | 两ES可分离，任务迟到/失败，摘要失效；响应partial/unknown与普通补跑 |
| 外部旧中间表写端 | 既有部署组件，非新表依赖 | 若继续丢tenant，新记录仍只能归1；启用子租户前验证或停相关旧任务，不能伪称已修复 |

## 7. 测试与可观测

### 7.1 验证分层

- **纯计算**：区间集合例子、随机集合性质（relative≤absolute、半开交集/日小时守恒、跨用户可加）、负数/缺边界/待用户+并行工具、Token缓存独立未知、前期0与NULL。不是只测试与实现同构的分支。
- **领域/查询行为**：ES租户1/6/missing/null/0矩阵；普通、公式两次、虚拟、枚举入口；迁租/禁用用户历史不丢；跨组织重叠总量/全局排序分页/零行/相同人均分母；超预算明确错误。
- **任务集成**：真实ES/SQL/Redis在CI或测试环境；两套ES地址、已有索引mapping、逐租户SQL、空日、迟到跨日、同日重复重算/组织key变更、bulk中途失败补跑无重复。MySQL与DM8同查询构造，DM8以中央Linux回归为准，不把本地mock当验证通过。
- **客户端行为**：真实公开event-shaped fixture覆盖接受/未接受/空retry/复制/steer、主子与普通fork、审批/用户问题finally、retry/abort、午夜/挂起gap、连接切换/队列TTL、不上传内容；observer不能改变next结果。Desktop broker和Headless Desktop token路径均跑。
- **E2E**：按 `/e2e-test` 必须覆盖“接受新输入→原始埋点→指定日T+1→两种时长和Demo组合”；系统管理员访问与切换租户、子租户管理员与无资格身份拒绝；原旧调用次数/旧看板回归。平台页面验证四项量化指标的单位、独立筛选、数据缺失状态和热力图峰值。验收环境用合成成员与真实短执行，不对生产写fixture。

设计确认后按模板保存八列 [QA 用例](./test-cases.md) 与按依赖组织的任务清单。开发自动测试独立依据 spec/design 生成；QA 主表仍为待执行，实际开发证据与未验收边界记录在 validation。

### 7.2 验证入口与测试环境复验

1. 分别在两个 feature worktree 使用测试配置，确认独立数据库/ES、测试租户1/6和超管/租管账号；不使用生产账号或真实对话fixture。
2. 客户端 `npm run verify:boundary`、`npm test -- test/enterprise-usage-telemetry.test.mjs`、`npm run typecheck`、`npm run build`、`npm run web:pack` 与根规范要求的完整 `npm test`。纯typecheck不覆盖插件JS，必须看行为测试与真实插件加载。
3. BiSheng `src/backend` 运行 `uv run pytest test/telemetry/ test/telemetry_search/`（新增/扩展模块目录）及受影响DSH回归。arch-guard现脚本按**一个文件参数**运行，无参直接退出；实现提交后在根目录逐个传入相对基线变更的backend Python文件，不把无参零输出当通过：`git diff --name-only 21c0c9a0843b497e1c3ca74b2f155b220facab4f HEAD -- src/backend/bisheng/ | while IFS= read -r file; do case "$file" in *.py) bash scripts/arch-guard.sh "$file" ;; esac; done`。区分基线遗留问题与新增违规。
4. 在测试环境的 `src/backend` 用 `uv run celery -A bisheng.worker.main:bisheng_celery call bisheng.worker.telemetry.client_usage.sync_active_intervals --kwargs '{"start_date":"2026-12-01","end_date":"2026-12-02"}'` 触发任务；另两表替换任务名。等待各任务完成并完整执行两遍，检查稳定doc_key、任务结果、日期分区没有重复。三个任务已注册；该命令供测试环境复验，本轮未连接真实Celery执行。
5. 以测试管理身份向 `/api/v1/dsh/usage-analytics/query` 发 §4.8请求，分别只取 absolute/relative，再同次取两者；用两个同成员并发对话各10分钟的隔离fixture得到1200/600秒；检查root1能见missing/null、tenant6不能见，枚举也一致。通过服务端登录cookie获取身份，不在文档粘贴token。
6. Desktop临时Profile与Headless各实际发送一条输入，观察一次接受轮数、取消后轮数仍保留、待用户不累计；检查退出/重载无重复订阅，不拿编译成功代替运行验收。涉及Windows实际行为按客户端交付规范补平台验证。

每一页ES搜索在消费hits或按空页结束前检查timed_out/_shards.failed。不完整raw或分区读取使普通同步任务失败，不执行过时ID清理或记录成功0；分区扫描失败在bulk之前拒绝。流式raw后续页失败时，普通T+1允许前面已写批次暂留，不提供回滚/投影。管理查询拒绝不完整事实，使用既有usage_dependency_unavailable/503。恢复后按原指定日期补跑。

### 7.3 可观测与运维边界

采集只记录事件数量、丢弃原因、schema/capture版本、tenant/user及非敏感关联ID、阶段和耗时；不打印payload正文、工具参数、凭证或完整请求body。日志指标包含 queued/dropped(expired/overflow/connection_changed)、root_unresolved、capture_gap、mapping_failed；采集失败不会变业务成功率。

T+1记录 tenant/index/day、source/target件数、unknown/gap数量、bulk失败、耗时和任务结果；SQL用量未知与cache异常分别记录，避免把未知清洗成0。查询记录授权目标、预算拒绝、扫描量、reducer耗时及可用性原因，无用户内容。任务失败按现有Celery运行方式告警和按日补跑，无新恢复服务。

部署顺序：先后端全部raw/mid tenant写入与所有读取隔离、mapping验证；再启新T+1任务与数据集；测试环境校验；再发布/启用企业客户端采集。后端先兼容缺能力客户端，支持起点明确；需要子租户的外部旧写端先处理§4.4前置条件。回滚采集可关能力/停新任务，新索引保留；**一旦上线租户隔离，不能回滚到无scope的旧查询代码**。本阶段没有部署或生产修改授权动作被执行。

## 8. 已知限制与重新评估条件

- 普通事件允许丢失，不建立端到端完整采集证明。capture仅说明版本存在；挂起/未知边界返回已确认小计及partial。若以后要求审计完整性，先改spec而非加隐形持久队列。
- 升级前没有的主动提交/有效区间不能由Token调用反推；旧Token能力继续。新表默认从启用日生产，按需从仍有可靠源事实的指定日期补跑，无生产全量回填。
- 组织是已有标签+当前树/当前目录口径，runtime与SQL分别标capture/sync时基准；重跑Token时当前归属可能变化。历史组织精确重现不在本期。
- 部门共享成员、父子和跨组织并发会产生不可加分组；总量始终独立去重。人均分母是当前全员，不是历史编制或活跃人数。
- 复杂指标是明确的专用计算服务和三个静态数据集适配；旧编辑器不能自动获得任意多指标计算能力。固定API可覆盖Demo组合，超出支持组合直接拒绝。
- T+1正常更新或补跑期间允许中间表/元数据暂态不一致；读不同请求可能看到不同结果，不返回虚构统一快照。只有数据未变化时要求计算口径和分桶可对回。
- 首版预算尚无压测SLA；真实数据触发限制后先测source读取、区间长度与输出格成本，再评估有界预聚合。不得以截断或近似相加规避预算。
- 飞书最新正文仍受登录限制，本设计以已确认spec及先前保留的Demo能力矩阵为基线，不声称重新验证远端更新。本地代码与隔离链路验证已完成；生产部署、真实中间件、真机与DM8验收未执行。

## 修订历史

| 日期 | 改动 | 触发原因 |
| --- | --- | --- |
| 2026-12-04 | 名称改取调用时 model_invoke 埋点，补请求关联及 Native 入口；按租户分批写新中间表，不改计量表、不做历史迁移 | 用户确认未上线分析的修复方案，109 unknown_model 定位 |
| 2026-12-03 | 按用户要求将采集开关默认改为 true，保留显式 false，更新 Compose 注释和 YAML 加载回归；不自动改写既有部署配置 | 109 实测后用户要求项目默认开启 |
| 2026-12-01 | D1初版；明确source/provider边界、三张T+1表、普通闭合区间、租户默认1、固定API/静态组件适配及验证策略 | 用户确认spec S1后继续，进入设计阶段 |
| 2026-12-02 | D1获用户确认；双仓采集、T+1、查询与隔离实现完成，补充实际owner/内部委派、挂载目录、ES响应/mapping与初始化竞态等契约，完成分层验证 | 按确认设计实施，修复独立审查、真实SDK隔离链路与提交后极端日历反例发现的问题 |
| 2026-12-02 | 复评后修复旧用户增长停产、登录bypass丢埋点及新入口Cookie抢先鉴权；明确全局身份统计Root契约与日期游标边界 | 用户指示修复2个P1和1个P2，保持41条AC与历史读兼容规则 |
| 2026-12-02 | 补齐17020～17025在两套SPA的六份官方生成语言产物，增加T068～T072及CI复验边界 | PR #2853的Frontend Quality实际失败与本地同脚本红测，非业务/租户规则变更 |
| 2026-12-02 | 按Copilot三项High意见拒绝raw/分区/query的超时或失败分片结果；补24个分页矩阵及6个真实SDK隔离用例 | 防止不完整HTTP200变为删除旧统计、漏清旧ID或成功0；保持普通T+1边界 |
| 2026-12-02 | 客户端输入世代不再作为owner凭证；修正真实看板管理前缀及新模型.text映射 | 自动复审1项客户端High、后端1项High及1项Medium；修正既定归属/搜索行为，41条AC与普通T+1范围不变 |
| 2026-12-03 | 固定统计接口与使用分析入口对齐系统管理员资格；量化单位与全范围单格峰值按接口合同展示 | 用户确认入口权限，提 PR 前复核 |
| 2026-12-03 | PR #2871 复核并整合最新 alpha2；共用系统管理员读取资格，保留 F002 正文接口，补明细管理上下文，修复既有租户 CI 启动配置；清理替换后的旧页面和拆分样式 | 用户要求评审、无阻断后合并；行为和测试证据见 docs/reviews/pr-2871-client-usage-analytics-20261203.md |

2026-12-02 Lite补充复核：修复旧turn关闭后隔离、旧用户cursor部分读取、scope错误类型、完整响应预算及空范围完整性；能力定时远程刷新意见与原有连接建立协商/本地状态轮询契约不符，记录依据而不新增热刷新功能。原41条AC不变。
