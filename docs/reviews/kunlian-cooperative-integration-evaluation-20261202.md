# 昆联、中数、毕昇协同对接方案评估

评估日期：2026-12-02。目标分支：`feat/v3.0.0/118-kunlian-integration`。已抓取远端，评估基线为 `778817048d79cd6b0c40fa119dd0df5f3d9e2113`，独立工作区 HEAD 与远端跟踪分支一致。

评估对象：[用户提供的方案](</Users/zhangguoqing/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_604p6sgbswrr21_ed66/temp/RWTemp/2026-11/d4529a8f1d0eafdaba53ba3bb0dfa4c7/昆联与中数、毕昇协同对接方案.docx>)。用户已确认没有配套《昆联、中数、毕昇 Redis 对接接口契约 v1》。本文依据本次附件和该分支源码，不把附件中的实施要求当作已经授权执行的操作，也不把历史验证记录当作当前部署状态。

## 结论

**REVISE：总体方向可行，适合作为三方职责和安全原则的讨论稿；目前不足以直接作为开发、联调或上线验收契约。**

该分支已有 SSO、租户／成员映射、Workflow 资产管理、代用户调用、权限变更和持久运行基础，值得复用。本方案新增的工作集中在 Redis 同步协议、统一分发治理、业务操作／数据范围强制执行和 Agent 版本授权，涉及生产端、消费端、权限变更、运行入口及结果读取的共同改造。不能按“配置一个共享 Redis”估算交付。

最需要解决的四项是：①补齐同步契约并选择事实更新入口；②区分本地所有权与昆联分发权；③统一现有两套执行协议的重试和认证合同；④把操作、数据范围及副作用限制落实到真实执行端。AGENT 独立授权和共享结果建议保持后续阶段。

独立架构评审的七维评分及逐项发现原文见 [初次架构评审](./kunlian-architecture-critique-20261202.md)。评审是建议，不代替实施决策。

## 方案中应保留的设计

- 昆联维护分发决定，资源方维护资源状态、版本与实际访问检查，职责合理。
- 将浏览器 SSO 与服务间业务执行区分，避免用门户登录替代运行授权。
- USER 默认、AGENT 显式批准且首期只读；按用户失败后不借服务身份扩大权限。
- 昆联撤销时先阻断新派发，对端投影生效和联合复测另行确认，没有把异步同步承诺为瞬时全局生效。
- 已考虑等待映射、明确拒绝、旧消息回放、结果未知、长任务复核和旧授权基线。这些原则应转成接口字段、状态和验收用例。

## 该分支实际可复用到什么程度

| 领域 | 已核对的分支能力 | 与本方案的差距 | 判断 |
|---|---|---|---|
| 身份与 SSO | 昆联身份、租户、成员、本地会话和停用检查已有独立模块；目录按 HTTP 分页拉取、暂存、整批发布。 | Redis 增量、回执及其与现有整批发布的切换未实现为本方案合同。`iss + sub`、成员标识与本地账号的映射仍要在契约中逐项对应。 | 基础可复用，同步链路需改造。 |
| Workflow 目录 | 已有快照／增量登记、游标、回执及资料推送的持久 outbox；资料推送使用签名 HTTP。 | 当前资料事件没有本方案所需的完整操作目录、范围标识、Agent 授权和修订信息；需同时改生产者和消费者。 | 可复用状态与恢复机制，不能只换传输。 |
| 代用户 API | 正式 `/api/v2/kunlian` 使用 Key 与 `user_account`，核对可信映射、Key 范围和当前用户权限；支持租户选择消歧。 | 没有按本方案形成 Agent 版本、操作、范围、参数摘要和短时凭证的统一执行包。 | USER 身份基础可复用。 |
| 资源授权 | Workflow 授权通过 F048 应用接口变更，有修订检查、持久回执及最终投影状态。 | 现行授权仍由有管理权限的实际用户发起，原生入口保留；并非“只有同步消费者可写”。 | 需要纳管策略与来源治理。 |
| 持久执行 | 冻结运行版本、状态／结果／取消／人工输入和节点边界重验均有基础。 | 正式 Key API 与候选 OIDC API 的幂等、查回及运行上下文不同；节点重验不等于每次业务副作用均完成新授权检查。 | 复用引擎，先统一合同。 |
| AGENT 独立授权 | 通用 F048 主体支持用户、服务账号；当前昆联运行主体和授权适配按自然人建模。 | Agent 发布版本授权、受众、每操作模式、结果受众与撤销读取闭环需新增；服务账号不等同于已实现这些业务语义。 | 后续特性。 |
| 工业小模型／中数 | 本次仓库可查到模型微调、部署等原生模块，昆联正式集成入口主要围绕 Workflow。 | 未核实工业小模型和中数实际服务、数据入口、独立凭据与三方适配合同。模型原生能力不能当成三方集成已就绪。 | 各资源方另行提供实现与验收证据。 |

## 实施前需要补齐的决策

### 1. 明确“统一分发”与现有所有权、管理权的关系

方案第 2 节要求关闭本地授权写入以及自动赋权创建逻辑。当前创建 Workflow 必须先完成创建者所有权投影，才能标记创建完成；所有者又属于受保护来源。直接停用这一逻辑会让创建进入待恢复状态。[创建完成条件](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_workflow_creation.py:47)、[受保护所有者投影](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/api/services/f048_application_permission.py:195)

需明确纳管资源如何标记，哪些资源、租户和入口适用；本地所有权及必要管理权保留哪些动作；分发权、执行权是否全部由昆联决定。现有租户管理员快捷允许和组授权等有效来源也必须列入基线，不能只删除某条直接授权就推断资源已不可访问。[权限快捷判定](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/permission/domain/services/permission_action_service.py:799)、[直接授权来源检查](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/permission/application/resource_api.py:725)

建议把“只允许同步消费者写入本地权限表”改为准确的架构约束：**对纳管资源的昆联分发授权，由认证同步适配器调用现有 F048 application 接口实施；其他分发写入口按纳管规则拒绝。所有权等来源另行定义，所有实际访问仍走统一权限运行时。** 不直接写权限表或另造一套与 OpenFGA 并行的访问判断。

### 2. 补齐同步契约，并处理旧链路的切换

当前身份侧按 HTTP 拉取完整目录后发布，资料侧使用 HTTP outbox；在本次检查的昆联身份、工作流和开放接口范围内未发现本方案的 Redis Streams 接入实现。[目录整批发布](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/sso_sync/domain/services/kunlian_directory.py:224)、[资料事件字段](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_snapshot_sync.py:64)、[HTTP 发送](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/domain/clients/kunlian_snapshot.py:100)

契约至少需要定义：应用／方向与 ACL、事件及业务对象稳定标识、对象修订、全量快照与增量的衔接点、撤销／删除墓碑、重复与乱序判定、等待映射后的重放、缺号修复、死信、回执关联、保留与裁剪、故障恢复责任。现有整批同步和新增增量不能无规则地同时修改同一事实。

三应用消费拓扑要明确。Redis 官方说明同一个消费组中的消费者分摊消息；不能把三应用放进一个组就当成三方广播。消费者故障后还需要处理 pending 记录与接管。[Redis XREADGROUP 文档](https://redis.io/docs/latest/commands/xreadgroup/)、[XAUTOCLAIM 文档](https://redis.io/docs/latest/commands/xautoclaim/)

**基于现有 F048 状态机的建议：消息收到、消息确认与授权最终生效分别记录。** 授权事件的 APPLIED 应绑定原事件／修订及 F048 的确定最终结果；SQL 已写入或 Redis 已确认都不能单独作为投影已生效的证明。结果不明先查原操作，待 F048 修复收敛。[最终状态读取](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/permission/application/resource_api.py:757)、[APPLIED／PENDING 映射](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_workflow_authorization.py:216)

### 3. 选择正式执行协议，保留已交付接口的明确边界

| 现有入口 | 当前认证与执行语义 | 需作的选择 |
|---|---|---|
| `/api/v2/kunlian/workflow-runs` | 正式 Key + 账号；每次 HTTP 请求生成新 UUID；取得响应后可凭 `session_id` 查询。 | 不能直接承诺按同一次上游调用跨 HTTP 去重。 |
| `/api/v2/workflow/invoke` 与 `/invocations/{operation_key}` | 候选 OIDC 内省协议；接收调用键，支持原操作查回。 | 有可复用基础，但需收敛成正式合同并补齐本方案的约束。 |

[正式运行入口](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/open_endpoints/api/endpoints/kunlian_workflow_api.py:265)、[候选调用键](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/open_endpoints/api/endpoints/kunlian_workflow_candidate.py:189)、[候选查回](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/open_endpoints/api/endpoints/kunlian_workflow_candidate.py:263)

方案第 3 节的“同一次调用持久去重，超时先查原调用”与正式 Key API 当前合同不同；本次测试再次确认重复旧请求头仍产生不同内部操作键。正式 API 取消客户端幂等键是该分支已记录的既有交付决策，评估方案不意味着可以直接改回所有接口。[现行规格说明](/private/tmp/bisheng-kunlian-review-20261202/features/v3.0.0/133-kunlian-workflow-openapi/spec.md:120)

建议明确新协议版本或受控适配入口，复用持久运行与查回能力，定义稳定 `call_id`、请求摘要、冲突和保留期，再决定现有入口访问纳管资源的限制。不能把 Worker 重投去重当成 HTTP 请求去重，也不能通过换入口、身份模式或版本重新执行结果未知的写操作。

### 4. 将操作与数据范围约束传递到真实数据和副作用入口

当前昆联授权 DTO 主要描述用户、权限模型及修订，运行准入检查 Workflow 的 `use`。它们不能直接表达“查询 A 工厂设备”与“修改设备”的全部语义。[授权 DTO](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_workflow_authorization.py:47)、[运行权限检查](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_workflow_invocation.py:38)

首期需要一个有限、明确的操作清单：每个操作对应资源和固定版本、读写分类、可执行范围、真实过滤位置、下游身份上下文、批准要求、调用状态查询及可取消性。范围不能由模型生成或仅由普通业务参数声明。不能强制范围或无法确定写入行为的能力继续拒绝。

现有正式运行允许核心 tool、code 等节点，不能仅凭操作名称或“只读”标签认定任意 Workflow 没有副作用。AGENT 只读准入需要核对固定图及其下游能力。[现有核心节点准入测试](/private/tmp/bisheng-kunlian-review-20261202/src/backend/test/workflow/test_kunlian_runtime.py:12)

### 5. 将短时凭证与长任务复核变成完整的执行约束

当前候选协议已有在线内省，但 `aud` 和版本等字段存在时才检查不匹配，不能据此声称本方案要求的必填约束已经实现。[内省校验](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/domain/clients/kunlian_resources.py:444)

新合同需明确必填并核对：接收应用、服务身份、租户、自然人发起者、受权主体、Agent 发布版本、资源及版本、操作、范围、授权修订、参数摘要、调用标识与有效期；实际哪些信息放凭证、内省或持久运行记录，由双方共同定案。正式执行的 mTLS 还需明确证书校验发生在哪一跳、代理如何传递可信身份、如何阻断绕过代理的访问，不能用任意客户端自填请求头替代。

现有运行有节点边界重验，值得保留；但它主要复核当前身份和 Workflow 使用资格。应补接本方案新增的 Agent 授权、受众及批准有效性。若一个节点内部会多次读受限数据或写外部系统，节点边界检查不足以证明每个副作用前均已复核。[重验钩子](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_runtime.py:108)、[候选恢复身份检查](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_runtime.py:164)

需要约定同步中断多久后门户与直达 API 拒绝、每类撤销的最大传播窗口、执行中节点的停止边界。文档已经区分昆联先阻断与对端 APPLIED，这一设计应保留；具体时效仍待契约和环境验收。

### 6. AGENT 授权与结果受众单独交付

当前昆联运行记录以自然人为主体，结果查询限制原接入方与原用户；它并非共享结果受众模型。[运行主体](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/domain/schemas/kunlian_workflow_invocation.py:50)、[查询归属检查](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/workflow/application/kunlian_workflow_invocation.py:91)

AGENT 阶段需要独立的发布版本授权事实、允许操作／范围／受众及撤销生命周期。通用服务账号可以作为评估技术映射的候选，但不能把网络调用服务的身份自动当成 Agent 的受权主体，也不能替代自然人发起者审计。无需预先建设一套通用权限平台。[现有权限主体类型](/private/tmp/bisheng-kunlian-review-20261202/src/backend/bisheng/permission/domain/services/permission_action_service.py:40)

USER 首期建议保留个人结果归属；若 AGENT 阶段开放共享结果，必须说明结果、文件、会话和下载链接由谁写入约束，哪些读取入口复核当前受众，撤销后原链接如何失效。生成时记录受众名称不足以完成撤销。

## 推荐交付顺序

| 阶段 | 可验收闭环 | 主要交付物与完成条件 |
|---|---|---|
| 0：合同定案 | 三方对同一资源与一次调用有相同理解。 | 最小同步／执行契约、各类标识映射、纳管与权限来源规则、首期操作清单、时效指标、旧链路切换方案。 |
| 1：身份与目录 | 一个真实租户、两个权限不同用户、一个 Workflow 的新增／发布／下线及身份停用。 | 复用现有 SSO、身份 Owner、目录状态和 outbox；新增 Redis 适配及恢复，完整链路可对账。其他两类应用分别提供自己的闭环证据。 |
| 2：统一分发与 USER | 昆联分配／缩权／撤销后，门户、正式 API 与持久任务表现一致。 | 纳管服务端写入口关闭、旧授权基线、F048 最终回执、操作／范围适配、统一运行与未知结果查回。先验收可强制范围的只读操作，写操作逐项加入。 |
| 3：AGENT 只读 | 有效受众可执行独立批准范围，其他用户和范围被拒绝。 | Agent 版本授权、每操作模式、下游只读约束与结果读取受众；更换版本、缩小受众和撤销均有验证。 |

不建议在缺少接口契约和资源方操作清单时承诺人天或三应用同时上线日期；主要成本来自业务适配与权限切换，而非 Redis 连接本身。

## 联合验收至少覆盖的场景

| 场景 | 应观察到的结果 |
|---|---|
| 快照完成前后并发增量、重放旧授权／旧快照 | 新撤销不被覆盖，版本和游标可对账。 |
| 授权等待映射期间又被撤销，之后补齐映射 | 旧等待事件不能重新激活已撤销授权。 |
| SQL／OpenFGA 部分失败、消费者在回执前后崩溃 | 无虚假 APPLIED，按原事件和原投影恢复，不重复新增授权。 |
| 直接调用原生授权 API、批量入口、创建逻辑 | 按纳管规则拒绝分发绕过，同时资源创建和规定的必要管理能力正常。 |
| 同一用户属于不同租户、两个用户数据范围不同 | 租户、身份与范围不混用；范围由真实执行系统强制过滤。 |
| 同一次调用并发提交、响应丢失后查询与重试 | 查回原运行或确定拒绝；不能因换请求或入口重复产生副作用。 |
| 凭证缺字段、错受众／版本／操作／参数、错调用服务 | 到真实执行入口前拒绝，不能通过可选字段或代理绕过。 |
| 写操作批准后修改参数、批准过期、写结果未知 | 重新确认或查原调用，不直接重复执行。 |
| 排队、等待输入及执行中失权 | 分别拒绝启动／恢复／后续副作用，并准确报告已发生的结果。 |
| AGENT 名称为只读但下游包含写入、非受众读取结果 | 写入受阻；共享结果、文件和链接遵守当前受众与撤销。 |

## 本次验证与边界

已阅读附件完整 OOXML 正文、5 个表格及概念图；使用 bundled LibreOffice 渲染并检查了 4 页。该运行环境的中文字体渲染缺失，语义核对以 OOXML 全文和原始概念图为准，没有据此评价源文档的排版。

在目标分支独立工作区运行以下已有测试，使用当前本地 Python 3.11 虚拟环境和单独的空白合成配置，**17 passed，exit 0**：

```text
test/open_api/test_kunlian_no_client_key.py
test/workflow/test_kunlian_runtime.py::test_formal_rejects_nodes_without_runtime_context_before_admission
test/workflow/test_kunlian_runtime.py::test_formal_worker_stops_at_node_boundary_after_identity_revocation
test/workflow/test_kunlian_workflow_authorization_changes.py
```

这些测试证明现行正式 HTTP 操作键语义、缺运行上下文节点的拒绝、节点边界失权阻断以及现有授权变更行为；测试使用隔离替身和测试数据库，不代表新 Redis 接入、真实昆联／中数／工业小模型、MySQL／DM8、OpenFGA 或独立部署进程已通过验收。

本次只生成评审材料，未改业务代码、未提交推送、未部署或变更真实权限。当前主工作区的既有未提交改动未作修改。
