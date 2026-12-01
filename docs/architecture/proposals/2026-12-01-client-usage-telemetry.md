# BISHENG 客户端使用分析：数据采集与查询技术方案

- 日期：2026-12-01
- 状态：调研与技术方案草案，供需求及技术评审；尚未实施
- PRD：[BISHENG 客户端使用分析｜后端数据开发需求](https://dataelem.feishu.cn/wiki/H40Iw894cietQdkLroac2Z9ynnd)，本次读取正文及评论，页面显示最后修改于 11 月 24 日
- 开发基线：`origin/feat/3.1.0-alpha2`，`e12fb7a59aaa158027568fb261672f9a9946f88a`，2026-12-01 从远端拉取
- 独立分支：`codex/alpha2-client-usage-telemetry`
- 已确认的中间表生产边界：新增中间表统一由 BiSheng 开源中间表链路生成（`telemetry/domain/mid_table` + BiSheng Celery），不放入 Gateway，也不由独立 `bisheng-telemetry` 服务生成。
- Demo 核对：2026-12-01 静态检查用户提供的 `BISHENG客户端使用分析-Demo-v16-离线版.html`，支持矩阵及口径差异见 §12。
- 本次交付仅为方案文档。后续正式开发按 [SDD Guide](../../SDD-Guide.md) 进入需求确认与 spec/design 流程；本文不代表已经通过这些确认点。

## 1. 范围与结论

本期保留三组数据能力：

| 数据能力 | 应交付的原始结果 | 时间归属 |
| --- | --- | --- |
| Token 总量与构成 | 已结算总 Token、含缓存输入、未命中缓存输入、缓存读、缓存写、输出；模型、触发来源及结算状态；Demo 三分图按“未命中 / 读缓存命中 / 输出”展示 | 模型调用开始时间 |
| 主动对话轮数 | 服务端已接受的用户主动提交次数 | 提交被接受的时间 |
| Agent 活跃时长 | 绝对活跃秒数、相对活跃秒数 | 有效运行区间与查询桶的实际交集 |

按用户要求，**不做“有使用人数与总人数”及“调整后轮数、无效与待判断轮数”**。不采集人工/AI 复核状态，不提供部门使用率分母，也不扩展复核页面。保留部门和成员维度，用于上述三组指标的筛选与对比。

建议：**沿用 DSH 计量事实和看板的存储、查询基础设施，增加提交事实和执行状态事实；不直接沿用旧看板指标的语义。**

1. Token 的唯一事实源仍为 `DshModelCall`，复用现有结算、去重和补偿投影；不能把底层 `model_invoke` 日志再加一遍。
2. 主动轮数使用 Harness 接受提交时的 `requestId`，与模型调用的 `request_id` 分开命名。一次提交可产生多个模型调用。
3. 活跃时长使用执行端状态区间。模型耗时、WebSocket 在线时长、Session 创建到结束的墙钟时长均不足以替代。
4. 新增一个固定语义的使用分析查询服务，返回同范围汇总、日/小时桶、成员/部门分组及可用性。现有看板展示层可接入；通用组件查询仅复用安全的过滤和聚合能力。
5. 中间表生产沿用 BiSheng 内置开源链路：定义 `BaseMidTable/BaseRecord` → 注册 Celery 生成任务与 Beat 调度 → 批量幂等写入既有 ES → 注册 dataset。两种时长的专用计算位于该链路和 BiSheng 查询服务内。

## 2. 已核查的现状与复用边界

### 2.1 BiSheng alpha2

以下结论来自上述 alpha2 基线的源码阅读，未验证客户环境的数据覆盖。

| 现有能力 | 核查入口 | 可复用部分 | 必须补齐或改变的部分 |
| --- | --- | --- | --- |
| 逐调用结算 | [model_call.py](../../../src/backend/bisheng/dsh/domain/models/model_call.py)、[usage.py](../../../src/backend/bisheng/dsh/domain/repositories/usage.py)、[projection.py](../../../src/backend/bisheng/dsh/domain/services/projection.py) | 请求主键、租户/成员/模型、开始/结束/结算时间、状态、Token 明细、用量来源、版本；Redis Stream → SQL，提交后 ACK、版本幂等 | 主对话/提交/执行尝试、触发来源和事件发生时组织归属；不能新增另一套计费事实 |
| 个人及部门用量查询 | [admin_queries.py](../../../src/backend/bisheng/dsh/domain/repositories/admin_queries.py)、[admin.py](../../../src/backend/bisheng/dsh/api/endpoints/admin.py) | `[start,end)`、UTC 存储、Asia/Shanghai 日/小时桶、成员分页和汇总结构 | `message_count` 是调用记录数；只支持单部门入口，成员范围按当前有效成员，部门显示取当前主部门；未聚合缓存读写、模型和来源维度 |
| 未知用量 | 同上 `_counted_usage_filter()`、[usage.py](../../../src/backend/bisheng/dsh/domain/schemas/usage.py) | 事实层已把未知用量保留为 NULL；可靠结算带 PROVIDER/RECONCILED | 现有查询先过滤 `usage_source`，未结算调用不能完整进入缺失数统计；新接口须从全部已准入调用统计覆盖，再单独累加已结算值 |
| 缓存归一化 | [usage_contract.py](../../../src/backend/bisheng/dsh/infrastructure/usage_contract.py)、[chat_adapter.py](../../../src/backend/bisheng/dsh/infrastructure/chat_adapter.py)、[responses_adapter.py](../../../src/backend/bisheng/dsh/infrastructure/responses_adapter.py) | 已有缓存读写字段，契约为 input 包含缓存读写、total=input+output；已适配多种供应商字段 | 各协议/供应商需样本对账，缺少缓存字段仍保持 NULL；不能把缓存再次加到现有 total 上 |
| 审计关联元数据 | [model_audit_context.py](../../../src/backend/bisheng/dsh/domain/schemas/model_audit_context.py)、[models.py](../../../src/backend/bisheng/dsh/api/endpoints/models.py)、[model_audit_request.py](../../../src/backend/bisheng/dsh/domain/models/model_audit_request.py) | `conversation_id`、`parent_conversation_id`、`session_origin`、`request_kind` 的命名、校验和能力协商 | 它们是调用级提示，不能证明一次主动提交已被接受，也不含完整执行状态。统计关联要独立保留，不能依赖审计正文或审计保留期 |
| 原始埋点 | [base_telemetry_schema.py](../../../src/backend/bisheng/common/schemas/telemetry/base_telemetry_schema.py)、[telemetry_service.py](../../../src/backend/bisheng/common/services/telemetry/telemetry_service.py)、[event_data_schema.py](../../../src/backend/bisheng/common/schemas/telemetry/event_data_schema.py) | 统计 ES、事件分类、部分用户和部门上下文 | 当前 envelope 无强制 tenant_id；event_id 默认随机、写 ES 未指定确定性 ID；异步发送失败只记日志。不能直接承担可对账新事实的可靠入口 |
| 通用看板查询 | [component.py](../../../src/backend/bisheng/telemetry_search/domain/services/component.py)、[search_engine_service.py](../../../src/backend/bisheng/telemetry_search/domain/services/search_engine_service.py)、[dashboard.py](../../../src/backend/bisheng/telemetry_search/domain/services/dashboard.py) | 数据集定义、过滤表达式、ES sum/分组/时间桶、F048 看板资源授权 | 组件可见权限不等于统计数据范围权限；现有通用查询未建立本期所需的强制 tenant/组织过滤、覆盖信息及区间并集算法 |
| 现有虚拟指标 | [MetricConfig](../../../src/backend/bisheng/telemetry_search/domain/models/dashboard_dataset.py)、`DataQueryService.query_one_metric()` | `is_virtual` 可声明预设聚合、两个聚合结果的加减乘除、结果索引及特定 distinct/cumulative 取值 | 不是任意计算器接口；没有按 root/user 合并精确运行区间的执行分支。仅新增虚拟指标配置不能实现两种活跃时长 |
| 开源中间表生产链路 | [base.py](../../../src/backend/bisheng/telemetry/domain/mid_table/base.py)、[mid_table.py](../../../src/backend/bisheng/worker/telemetry/mid_table.py)、[worker 注册](../../../src/backend/bisheng/worker/__init__.py)、[CeleryConf](../../../src/backend/bisheng/core/config/settings.py) | `BaseMidTable/BaseRecord`、确定性 es_id、`insert_records_sync()` bulk、BiSheng Celery/Beat、现有 ES 连接和 dataset 注册；现有任务默认每日 00:30 执行 | 新模型显式补 tenant_id、精确区间和投影版本；新任务维护摄入/变化游标，处理原业务时间早于当前游标的迟到数据，不能直接照搬按最大 timestamp 跳过历史的逻辑 |
| 平台运行事件流 | [run_event_stream.py](../../../src/backend/bisheng/linsight/domain/services/run_event_stream.py) | 可借鉴 run/seq、状态转换、ask_user 等设计 | 属于 Linsight，不能当作 Desktop Harness 的现成数据源；只保留当前 run，最多 2000 条，终止后默认 1 小时过期，不适合作历史统计账本 |

**特别注意两个同名 Session：** `DshModelCall.session_id` 来自 `DshPrincipal.session_id`，表示登录/设备认证会话；`audit_context.conversation_id` 才是客户端对话标识。新方案使用 `auth_session_id` 和 `root_session_id` 区分，禁止直接按结算表的 `session_id` 合并活跃时长。核查入口：[model.py](../../../src/backend/bisheng/dsh/domain/services/model.py)、[access.py](../../../src/backend/bisheng/dsh/domain/services/access.py)。

### 2.2 存量商业中间表与客户端参考

以下外部仓库仅用于核对存量指标和客户端数据覆盖；本期中间表生产以 §2.1 的 BiSheng 内置开源链路为准。

| 核查对象 | 观察到的行为 | 本期决定 |
| --- | --- | --- |
| `bisheng-telemetry` 本地 main `eb2ba51760513098e205c952a560324055909724` | `mid_model_call_dtl` 把一次调用展开到多条分钟记录；`mid_session_run_dtl` 使用 application_alive/process；任务默认每天补前一天 | 用于核对旧数据语义；不直接把分钟行相加当调用量/Token/精确时长。本期不接入该独立服务 |
| BiSheng 查询对分钟展开的兼容 | `SearchDSLBuilder._build_bool_query()` 对部分 `total_token` / `first_token_cost_time` 聚合选择单条结束分钟行 | 这是旧索引的兼容规则，不是本期逐调用多字段去重和开始时间归桶的统一契约；新数据集不再分钟复制 Token |
| Gateway 看板迁移分支 | `codex/unified-commercial-license` 的 Gateway `750cddecaab37cb98a8082391f4c38e97a89dd91` 已实现旧任务等价转换；配套 BiSheng `bfd183089f` 不在本次 alpha2 基线的祖先链上 | 属于存量商业看板的独立方案；本期新增中间表不放入 Gateway，不依赖该迁移或其授权状态 |
| Desktop 本地源码快照 | `/Users/zhangguoqing/works/bisheng-work`，main `a7a982cf1804549fc6347284c965ddb49e97916e`；已检查的 enterprise 元数据/adapter 文件无工作区差异 | 可沿用企业认证传输、现有会话血缘提示和 Host 扩展机制；此快照不代表客户安装版本 |
| 本地安装的 Harness `0.2.1-rc.2` | `session/prompt` 在 Host 校验后调用 `agent.followup/steer`，返回 `accepted:true`；通过 `requestId` 与 `source.rpcId` 检查 inbox/历史避免重复。`sessionProjections` 已用于 Desktop 完成通知 | 复用原生 requestId 和持久事件序号；在 Host 接受边界增加采集。完成通知只统计成功完成，不能直接复用它的 count 作为主动轮数 |

跨仓源码入口：

- [Telemetry 分钟模型明细](https://github.com/dataelement/bisheng-telemetry/blob/eb2ba51760513098e205c952a560324055909724/telemetry/jobs/mid_model_call_dtl.py)、[运行明细](https://github.com/dataelement/bisheng-telemetry/blob/eb2ba51760513098e205c952a560324055909724/telemetry/jobs/mid_session_run_dtl.py)。PRD 引用的 `acc484d…` 是它此前核对的版本，本文以上述本地快照和在途迁移代码为补充证据。
- [Gateway DashboardTransforms](https://github.com/dataelement/bisheng-gateway/blob/750cddecaab37cb98a8082391f4c38e97a89dd91/src/main/java/com/dataelem/gateway/dashboard/DashboardTransforms.java)、[迁移模块说明](https://github.com/dataelement/bisheng-gateway/blob/750cddecaab37cb98a8082391f4c38e97a89dd91/docs/dashboard-module.md)。
- [Desktop enterprise adapter](https://github.com/dataelement/dsh-desktop/blob/a7a982cf1804549fc6347284c965ddb49e97916e/packages/dsh-desktop-enterprise/openai.js)、[会话血缘读取](https://github.com/dataelement/dsh-desktop/blob/a7a982cf1804549fc6347284c965ddb49e97916e/packages/dsh-desktop-enterprise/index.js)、[完成通知投影](https://github.com/dataelement/dsh-desktop/blob/a7a982cf1804549fc6347284c965ddb49e97916e/packages/dsh-desktop-client-ui/completion-projection.js)。Host 接受逻辑另外核对了本地 `node_modules/@deepseek-ai/dsh-api-session-controller/lib/types/{commands,index}.js`，版本为 `0.2.1-rc.2`；这不是 BiSheng 仓库内的代码。

## 3. 事实模型与整体链路

```mermaid
flowchart LR
    Host[Desktop / 云端 Harness Host] -->|已接受提交、状态、检查点| Ingest[认证事件接收服务]
    Ingest --> RuntimeFacts[(提交与执行事实 SQL)]
    Model[BiSheng DSH 模型入口] --> Ledger[现有计量 Stream 与 SQL 投影]
    Ledger --> Calls[(DshModelCall)]
    Org[组织事实与版本] --> RuntimeFacts
    Org --> Ledger
    RuntimeFacts --> Projector[BiSheng Celery 中间表任务 / 区间合并]
    Calls --> Projector
    Projector --> ES[(开源中间表 ES 新数据集)]
    RuntimeFacts --> Query[固定口径使用分析查询]
    Calls --> Query
    ES --> Query
    Scope[租户与组织授权范围] --> Query
    Query --> Board[看板：单位、比例、趋势、热力图]
```

SQL/计量 Stream 是可追溯事实，ES 是可重建的读模型。初期可由 SQL 事实提供有界查询，ES 投影完成后按同一算法提供历史查询。**同一次响应选定同一快照和读路径，不把“最新 SQL 总计”和“滞后 ES 分桶”拼接。**

中间表生产任务与现有开源任务共用 BiSheng worker/Beat 进程及配置，ES 读写沿用 `BaseMidTable` 与 `SearchEngineService` 的既有连接。不新增 Gateway 任务、独立统计服务或该链路的商业授权依赖。

至少区分以下业务标识：

| 标识 | 含义与唯一性 | 关联关系 |
| --- | --- | --- |
| `submission_id` | 一次用户主动提交的 UUID；复用 Host prompt `requestId`，唯一键为 tenant + user + submission | 一个主对话可有多次提交；一次提交可触发多次模型调用和执行尝试 |
| `request_id` / `call_id` | 当前 BiSheng 一次受控模型调用的 ID；对应既有结算主键 | `provider_request_id` 仅作核验线索，不能作为跨供应商全局去重键 |
| `root_session_id` | 业务主对话 ID，按 tenant + user 命名空间解释 | 主 Agent 与任意层级子 Agent 归并到同一 root |
| `agent_session_id` / `parent_session_id` | 当前执行会话及直接父会话 | 主会话 parent 为空；校验无环、归属一致，无法解析 root 时标记未归因 |
| `run_id` / `attempt_id` | 一次执行及其重试/恢复尝试 | 恢复新 attempt，沿用原 submission；新 attempt 不增加主动轮数 |
| `auth_session_id` | 登录设备会话，仅供身份绑定与排障 | 不参与业务对话去重和时长计算 |

调用 ID 与供应商实际尝试数必须对账：chat wrapper 已明确配置 `max_retries=0`；仍需核查目标 native Responses/SDK 和上游代理的隐藏重试。若一次平台请求会产生多个独立计量调用，必须关闭隐藏重试，或为每次尝试分配 `call_attempt_id` 并逐次计量；仅保留最终响应无法声称满足“实际模型调用去重”。

## 4. 明确采集哪些事件、哪些字段

建议四类业务事件。名称为**本期拟新增规范**，不是声称现有接口已经支持。

### 4.1 公共 envelope

| 字段 | 要求、来源与用途 |
| --- | --- |
| `schema_version`、`event_type` | 必填；区分契约版本和下列四类事件，旧客户端通过 capability 协商 |
| `event_id` | 必填；同一个事实的重传不变。调用快照按 request_id + event_version，执行事件按 producer_epoch + stream_id + seq 生成 |
| `tenant_id`、`user_id` | 平台根据认证身份写入；不信任客户端自填。后台触发也必须绑定业务租户和归因成员；不能确认成员时进入租户未归因项 |
| `producer_id`、`producer_epoch` | 执行端实例及其日志世代；用于区分重装、日志重建和重启，不能用可重复的本地自增序号单独去重 |
| `stream_id`、`seq` | 事件流及严格递增序号；接收端检查缺口、重传和乱序。调用事实以 event_version 作为实体版本 |
| `occurred_at`、`received_at` | 事实发生时间、平台接收时间，UTC 毫秒或带时区 RFC3339。重传不改变 occurred_at；received_at 由平台填写 |
| `client_version`、`runtime_version`、`capabilities` | 执行端版本与支持的事件/状态；用于覆盖范围判定，不作为业务分组默认展示 |
| `org_snapshot_id`、`org_basis` | 平台解析的组织快照及其口径：event_time / current_at_ingest / unrecorded；客户端不能选择统计部门 |
| `trace_id` | 可选；排障使用，不承担提交或模型调用去重 |

只上报标识、状态、时间、计数与组织归属；本需求不需要 query/回答正文、文件内容、工具参数或 JWT。`producer` 与原企业账户绑定；切换账户后不得用新账户凭证把旧队列重归因给新成员。

### 4.2 `dsh.model_call_updated`：逐调用完整快照

**采集位置：**现有 `UsageEvent` 准入、终态结算和 RECONCILED 补偿投影。复用可靠 Stream 和 SQL 投影，不从 `record_settlement()` 的日志或底层 `model_invoke` 重建正式计量。

| 专属字段 | 必填/可空与来源 |
| --- | --- |
| `request_id`、`event_version` | 必填；原结算标识与版本，同调用更新覆盖旧状态而非新增消耗 |
| `model_id`、`provider_id`、`provider_request_id` | 模型必填；供应商标识由平台模型快照提供，上游请求 ID 可空 |
| `started_at`、`ended_at`、`settled_at` | started 必填；后两者随状态可空。Token 始终按 started 归桶 |
| `status`、`usage_source` | 原 RUNNING / SUCCEEDED / FAILED / CANCELLED / USAGE_UNKNOWN；来源 PROVIDER / RECONCILED / NULL |
| `input_tokens`、`cache_read_tokens`、`cache_creation_tokens`、`output_tokens`、`total_tokens` | 原始归一化计数，整数或 NULL；`input_tokens` 含缓存读写，`total_tokens` 为实际 Token，不使用 billed_tokens/积分换算值 |
| `usage_normalization_version`、`cache_detail_status` | 新增；记录归一化版本及读/写明细各自的 COMPLETE / PARTIAL / UNAVAILABLE，追溯映射差异；写缓存未知不直接使已知的读缓存三分图不可用 |
| `root_session_id`、`agent_session_id`、`parent_session_id` | 从现有审计提示与执行端血缘关联读取；历史缺失可空，不能使用 auth_session_id 补成 root |
| `submission_id`、`run_id`、`attempt_id` | 新增可空；执行上下文透传。自动任务无用户提交时 submission 为空，仍记录调用消耗 |
| `trigger_source`、`trigger_id`、`request_kind`、`association_status` | 新增/复用；来源见 §4.6。无法确认的来源为 unknown；关联状态区分 verified / pending / unassociated |

元数据扩展必须贯穿 `UsageEvent`、Redis 序列化/Lua、SQL 投影和回放兼容；不改既有配额/计费公式。调用准入时冻结组织与归因上下文，不能等异步投影时按“现在的部门”回填为历史事实。关联事件后到时可补关联投影，但不能重新生成一笔 Token 消耗。补关联使用独立的 `association_version`，保留原始上报提示，不回写同一 usage event_version 的源 payload，也不改变已经可靠结算的用量。

### 4.3 `dsh.submission_accepted`：主动提交已接受

**采集位置：**实际执行的 Harness Host 完成身份、Agent、附件等校验，确认 `followup/steer` 接受提交的节点。前端按钮点击、发送尝试和开始调用模型均不作为接受事件。

| 专属字段 | 要求 |
| --- | --- |
| `submission_id` | 必填；复用 prompt requestId，技术重传沿用；显式新提交生成新 ID |
| `accepted_at` | 必填；Host 接受时间。接受后排队、取消或执行失败不撤销计数 |
| `root_session_id`、`target_session_id` | 必填；主对话及本次实际投递目标，允许用户主动向子会话发送消息并归入 root |
| `source_kind`、`trigger_source`、`trigger_id` | 必填分类；从 Host 调用上下文和 message source 判断，不能仅凭模型输入中的 role=user 判断 |
| `delivery_mode` | queue / steer 等实际接受方式；排队中的主动提交在接受时计一轮 |
| `source_event_seq`、`acceptance_basis` | 指向持久接受事实或日志；标识正常实时采集或历史恢复，不携带正文 |

必须覆盖“已进入 inbox、尚未写 user/message 就取消/崩溃”的情况。现有 requestId 去重可复用，但新增采集仍需验证它的**持久接受边界**：在 Host 的同一持久 admission/WAL 中保存提交接受记录与可恢复投递状态，再返回接受确认；用同 submission_id 的恢复流程补投递/补上报。仅订阅最终 `user/message` 或在返回 `accepted:true` 后 fire-and-forget 不能满足本 PRD。

该事件记录用户主动动作；Agent 自动继续、工具回传、重试、压缩、标题生成、计划任务和子 Agent 自己构造的消息不增加主动轮数。用户回复待回答问题若只是完成既有 RPC、没有接受一条新的对话提交，也不另计；若产品把这类回复视作主动消息，需要在正式 spec 中单独明确。

### 4.4 `dsh.agent_state_changed`：执行状态变化

**采集位置：**Host 调度、Agent 执行、工具执行/等待、用户交互、暂停/恢复和重试管理节点；主/子 Agent 统一映射到下面的标准状态。

| 专属字段 | 要求 |
| --- | --- |
| `root_session_id`、`agent_session_id`、`run_id`、`attempt_id` | 必填；attempt 在重试/恢复时更新，root 不变 |
| `parent_session_id`、`submission_id`、`trigger_source`、`trigger_id` | 血缘与触发关系；后台任务 submission 可空 |
| `previous_state`、`state`、`reason` | 状态及原因；首事件 previous 可空，终止原因 completed / failed / cancelled / crashed 等明确区分 |
| `state_at`、`clock_id`、`monotonic_ms` | 状态边界 UTC 时间，以及同一 Host/epoch 的单调时钟；用于排除系统时钟跳变 |
| `source_event_seq` | 对应执行端原始持久事件的位置；可从源日志复算，不发送文本流 |

| 标准状态 | 计入活跃时长 | 说明 |
| --- | --- | --- |
| RUNNING、WAITING_MODEL、WAITING_TOOL、WAITING_SUBAGENT | 是 | 包含模型响应、工具响应和等待子 Agent；父子重叠取并集 |
| QUEUED、WAITING_USER、PAUSED、RETRY_BACKOFF | 否 | 排除调度排队、待用户、暂停和重试退避 |
| SUCCEEDED、FAILED、CANCELLED、CRASHED | 否，关闭前一区间 | 故障前已经确认的有效运行仍计入 |
| UNKNOWN | 不补造精确值 | 序号缺失、无法映射的状态或无法确定结束时间，返回覆盖缺口 |

“等待模型”包括请求发出后等待供应商响应；无法从外部观测的供应商内部排队不能被猜测扣除。这里排除的 QUEUED 指可观测的 Host 调度排队。

不得把 `turn/start → turn/end` 整段全部视为有效时间；该段可能包含 WAITING_USER 和 RETRY_BACKOFF。现有原生 turn/step、inbox、retry、tool 事件能复用的先适配，未暴露的状态在拥有该状态的运行节点补埋点。**状态映射覆盖检查未通过的客户端只返回 partial/unsupported，不能声称时长已经完整。**

### 4.5 `dsh.agent_heartbeat`：持久检查点与完整性

| 专属字段 | 要求与用途 |
| --- | --- |
| `root_session_id`、`agent_session_id`、`run_id`、`attempt_id` | 当前存活尝试 |
| `state`、`checkpoint_at`、`clock_id`、`monotonic_ms` | 已确认状态及边界时间；建议活动期间每 15 秒一次，为待压测初值 |
| `last_durable_source_seq`、`earliest_available_source_seq` | 声明源日志持久化进度与可恢复起点；接收端据此检查缺口 |
| `dropped_event_count`、`capture_started_at`、`state_capabilities` | 上报采集丢失和状态覆盖。没有丢失报告也不能绕过接收端的 seq 连续性检查 |

心跳不是“增加 15 秒”的累计事件。它只确认连续完整状态流的边界。断连后不把状态延长到 now；缺结束事件时最多确认到最后一个连续检查点，并标记未完成/覆盖不足。后续补到真实终态再重算。不能用超时时间伪造真实结束时间。

### 4.6 触发归因与兼容

- `trigger_source` 建议枚举：user / scheduled / automation / system / unknown；`trigger_id` 为任务或触发实例 ID。
- `request_kind` 沿用现有 chat / compaction / session-title 等调用用途；它与触发来源正交。一次主动提交触发的子 Agent、技术重试和压缩仍可关联原 submission；独立自动标题/后台任务按实际触发来源记录，不冒充主动提交。
- 由 Host 在执行上下文中传递 submission/root/run，不从“请求正文最后一条用户消息”反推。多次调用和重试可复用归因标识，每次真实计量调用保留独立 call_id。
- 老客户端继续按现有协议调用模型；无新字段时保留 Token 总量，相关来源/提交/时长维度标记 unavailable，不能把 unknown 默认成 user。
- 若先收到模型调用、后收到提交/血缘上报，先保留 pending/unassociated，再补关联；不丢弃调用，也不依赖审计正文内容完成关联。

## 5. 如何从事件得到指标

### 5.1 Token

对同一 `(tenant_id, request_id)` 仅使用已落地的最新合法 `event_version`。状态为 FAILED/CANCELLED 但有可靠用量的调用也计入；RUNNING/USAGE_UNKNOWN 不记为 0。重报同一调用不重复，真正重新请求并产生用量的重试是另一笔调用，照常累计。

Demo 的缓存栏文案是“命中缓存的输入”。按这个展示口径，对读缓存明细完整的一笔调用定义：

```text
I = input_tokens               # 包含缓存读与写
R = cache_read_tokens
W = cache_creation_tokens
O = output_tokens
未命中输入 N = I - R           # 包含本次新写缓存的输入
命中输入   C = R
总量       T = N + C + O = I + O
校验：N >= 0，T == total_tokens；W 已知时另校验 R + W <= I
```

若 I=1000、R=600、W=100、O=200，Demo 三分图应为 N=400、C=600、O=200，T=1200；**不是 1900**。W=100 另作为缓存写明细返回，已经包含在未命中输入 400 中，不重复叠加。

此前草案将读缓存和写缓存合为“缓存输入”，能保持总量正确，但不能原样对应 Demo 的“命中缓存”栏，本轮据 Demo 修正了展示口径。若需要供应商计价式四分图，另返回互斥的 `I-R-W / R / W / O`，对应纯新输入、缓存读、缓存写和输出，不能与三分图字段混用。

缓存读缺失时：可靠 I/O/T 仍可累计；N/C 拆分为 NULL，并返回不可用原因与读缓存明细完整调用数。只有 W 缺失而 R 已知时，三分图仍可用，缓存写及四分图不可用。不能把 NULL 当 0，也不能产生负数后截断为 0。供应商明确不支持某类缓存且已验证映射时才能写入明确的 0。归一化异常保留证据并标记覆盖问题，不在查询阶段静默修正计费事实。

模型、来源分组从调用事实聚合；缺来源的消耗进入 unknown 分组，使各组已知值之和能对回同范围总量。不要使用 token_cost、billed_tokens 或积分替代 total_tokens。

### 5.2 主动轮数

```text
active_submission_count = COUNT(DISTINCT tenant_id, user_id, submission_id)
条件：已接受 + source_kind 为用户主动来源 + accepted_at 在 [start,end)
```

先选事实再用 EXISTS 做组织筛选，避免组织关联 JOIN 把一轮复制多行。关系型实现可在具有唯一约束的提交事实表上精确 count；不得用 ES cardinality 的近似值承担可对账次数。

同一 Session 提交 3 次，其中一次触发 8 个模型调用和 2 次重试，轮数仍是 3。接受后立即取消仍是 1；附件校验失败或 Agent 拒绝、未接受则是 0。后台任务可以有 Token 和活跃时长，主动轮数为 0。

### 5.3 绝对与相对活跃时长

把每个 attempt 的标准状态转换为半开区间 `[s,e)`，保留有效状态对应的区间。先校验时间和事件连续性，再进行并集合并。

```text
valid(agent, attempt) = 所有有效状态区间
S(user, root) = Union(该 root 下所有主 Agent / 子 Agent / attempt 的有效区间)
Absolute(Q) = Sum_user Sum_root Length(S(user, root) ∩ Q)
Relative(Q) = Sum_user Length(Union_root S(user, root) ∩ Q)
```

Union 实现：按 start、end 排序，合并有交集或首尾相接的区间；最后求长度。嵌套子 Agent 沿血缘找到 root；子 Agent 不额外叠加一份时长。若主流程已覆盖子 Agent 的整个运行时间，其加入对结果没有增量，符合 PRD 评论中的解释。

每个日/小时桶 B 使用 `Q ∩ B` 同样计算。用真实区间交集分配秒数，不按触及分钟数量估算；毫秒精度计算，最后统一转秒，不能逐段取整造成汇总不一致。

| 样本 | 绝对时长 | 相对时长 |
| --- | --- | --- |
| 同一成员，两个 root 都运行 10:00–10:10 | 1200 秒 | 600 秒 |
| 同一成员，A 10:00–10:10，B 10:05–10:15 | 1200 秒 | 900 秒 |
| 一个 root 主 Agent 运行 10 分钟，其子 Agent 在中间运行 5 分钟 | 600 秒 | 600 秒 |
| 两个不同成员各运行同一小时 | 7200 秒 | 7200 秒；不能跨成员合并成 3600 秒 |
| 23:55–次日 00:05 连续有效运行 | 当天 300 秒、次日 300 秒 | 同样按日切分 |
| 10:00–10:02 工作，10:02–10:07 等用户，10:07–10:10 工作 | 300 秒 | 300 秒 |

正常运行检查 `Relative <= Absolute`。相对时长不能先对各 Session 求和，也不能对同一成员跨 root 的秒数直接相加。按来源或重叠组织范围分别查询的相对时长通常不可直接相加；总计必须在所选事实并集上重算。

### 5.4 时间、修正及上一周期

- 所有事实以 UTC 存储，API 强制带时区；桶固定 Asia/Shanghai，范围 `[start,end)`。这里采用 PRD 时区，与开发电脑时区无关。
- Token 按 started_at，轮数按 accepted_at；时长查询应读取所有与范围有交集的区间，不能只选 started_at 落在范围内的执行。
- 上一等长周期为 `[start-(end-start),start)`；使用相同组织、成员、维度和算法。两个周期分别返回覆盖信息，前端不能把未覆盖的上期当 0 算增长率。
- 迟到结算/事件写回原开始/接受/运行时间所在桶，不挪到 received_at 当天。投影按摄入游标发现变化，标记受影响历史桶重算。时长先重建受影响 root 的区间，再对该成员的相关桶重算跨 root 并集；不能简单把迟到 Session 的时长加到旧 relative 值上。
- Host 用单调时钟测量区间，用服务端握手锚点校准 UTC；记录时钟误差/回拨。跨设备求并集依赖可比的 UTC，超出校准误差阈值时标记 clock_uncertain，不能悄悄承诺精确相对时长。校准协议及阈值需在运行端接入时验证。

## 6. 部门、成员和数据权限

**人数指标不做，不等于可以省略组织归属。** Token/轮数/时长仍须按部门筛选与比较。

1. **建议每笔事实只归属一个主部门。** 冻结主部门 ID、当时祖先链和组织版本，保证主部门之间可加。直属只匹配该主部门；含下级匹配冻结祖先链。如果产品希望一个人同时计入多个任职部门，需明确分组可重叠，总计仍按事实去重，不能直接相加。这是待确认的产品口径。
2. Token 在调用开始、轮数在接受、状态区间在生效时确定归属。已有可靠调岗生效时间时，跨调岗的时长在生效点切段。离职/调岗后历史调用仍属于事件当时的租户/部门，不能先过滤“当前有效成员”导致历史消失。
3. 冻结祖先链用于抵御部门移动后的历史漂移；当前组织树用于展示和解析当前授权范围，不能改写已经冻结的历史路径。无主部门和归属无法取到分别标记 `unassigned` / `unrecorded`。
4. 老数据可明确使用 `current_at_query` 口径按当前组织归属，但必须单独声明；不把它混成 `event_time`。采集开始前没有历史快照的部分不能伪造调岗历史。
5. Runtime 事件异步到达且没有可信历史组织时，服务端只能确认接收时组织，标为 `current_at_ingest`。必须披露这一缺口；如要求严格按接受时归属，需要事件发生时获取/绑定平台组织版本，并保留该版本对应的历史组织事实。
6. 多选部门包含父/子重叠时，对事实集合做 OR/EXISTS 去重。返回各部门行的同时说明是否重叠；总计独立计算，不能把父行和子行相加。部门/成员条件同时给出时取交集。

权限路径：查询身份来自平台认证；先确定唯一目标租户，再计算请求组织与授权组织的交集。先授权、再对同范围计算汇总/桶/成员明细，枚举与导出也应用相同范围。越权部门/成员明确拒绝或返回服务端规范化范围，不能通过空结果掩盖越权。

现有 `/dsh/admin/usage-*` 要求租户管理员，并不直接支持部门经理。第一阶段可复用该权限供租户管理员访问；要满足 PRD 的授权组织范围，需要接入已有组织管理范围能力并为统计读取建立明确能力授权。可参考 [department/application/business_scope.py](../../../src/backend/bisheng/department/application/business_scope.py) 和 [audit_dept_scope.py](../../../src/backend/bisheng/department/domain/services/audit_dept_scope.py) 的边界，但**部门管理权/审计菜单权不能未经产品授权直接转换成使用分析读取权**。

资源授权走现有 PermissionService/F048 应用接口；SQL 遵守 tenant context，ES 不受 ORM 自动过滤保护，必须由服务端强制附加 tenant_id 与已验证组织范围，客户端不能覆盖或删除。缺少授权范围或缺少可安全归属的历史数据时 fail closed，不用仅按 user_id 限制替代租户隔离。

## 7. 存储、幂等与可恢复性

### 7.1 建议的数据落点

| 落点 | 内容与关键约束 |
| --- | --- |
| 既有 `dsh_model_call` + UsageEvent | 保留计量字段；增加 §4.2 的可空归因、组织快照及归一化版本字段。原 request_id 主键与 event_version 语义不变 |
| 新 `dsh_usage_submission` | 一行已接受提交；唯一 tenant/user/submission；按 tenant/accepted_at/user 和 root 索引。不同 event_id 重报同 submission 仍只计一次 |
| 新 `dsh_usage_execution_event` | append-only 状态与检查点；唯一 tenant/user/producer_epoch/stream/seq，并验证 event_id 的 payload hash；保存源 UTC/单调时间和血缘 |
| 新 `dsh_usage_interval` | 可重建的有效区间投影；保存 root/user/attempt/组织快照、起止、源事件边界、projection_version、完整性。索引 tenant/user/start 和 tenant/root/start；重算替换旧投影 |
| 新 `dsh_usage_org_scope` | 组织快照的规范化关系，键 snapshot_id + scope_department_id，含主部门、祖先深度、org_version、basis；使用 EXISTS 过滤，避免业务查询依赖 JSON_EXTRACT |
| 新 `dsh_usage_projection_state` | 按租户/生产者/分区维护连续接收游标、投影游标、缺口、覆盖起点、版本和更新时间；后台扫待处理分区可恢复投影 |

具体 SQL 类型、迁移和约束在正式设计阶段落定；计数用 BIGINT，状态边界使用已有 `PreciseDateTime` 或等价毫秒精度类型，兼容 MySQL/DM8。新增租户表需接入既有 tenant filter 注册与插入约束。根标识、关联字段使用显式列；扩展信息可用 JsonType 存储，但不能靠数据库 JSON 运算完成必要筛选。

按开源中间表方式在 `telemetry/domain/mid_table/` 新建模型，并注册下列 ES 数据集（名称为拟定）：

- `mid_dsh_model_call_dtl_v1`：每 call 一行，确定性 ID，按 started_at 聚合；不做 Token 分钟复制。
- `mid_dsh_submission_dtl_v1`：每 submission 一行；精确轮数优先 SQL count 或已去重文档精确桶计数，不能用近似 distinct。
- `mid_dsh_active_interval_v1`：保存精确有效区间及完整性；root 绝对并集、user 相对并集分别计算。不能对尚未合并的区间直接 sum，更不能简单累加每个 Session 的相对时长。
- `mid_dsh_activity_hour_v1`：按固定、已声明组织口径生成的可选成员小时结果，供同语义的常用查询加速；筛选改变去重集合时回到精确区间重算。

这些是拟新增读模型；复用旧 dataset 注册机制时增加新代码，不覆盖旧 `mid_*` 指标定义。

### 7.2 与开源中间表一致的生产方式

1. **模型与写入：**在 `bisheng/telemetry/domain/mid_table/` 定义对应 `BaseRecord/BaseMidTable` 子类，显式声明新增字段和 mapping，使用确定性 `es_id` 与 `insert_records_sync()` 批量覆盖写。此处的“中间表”是 ES 索引；DSH SQL 表保留事实与投影进度。
2. **任务入口：**在 `bisheng/worker/telemetry/` 增加 `sync_mid_dsh_*` 任务，并在 `worker/__init__.py` 注册。任务通过 DSH 所属模块的服务/应用接口分页导出已持久化事实、构建区间或读取已确认区间，不在任务层另写计量规则。
3. **调度与进程：**沿用 `CeleryConf.beat_schedule` / `worker/config.py` 的配置及既有队列路由，未单独路由时走默认 Celery 队列。现有开源中间表默认每日 00:30 生成；新任务的配置频率结合刷新要求确定，仍由同一套 Beat/worker 调度，不另起统计服务。
4. **增量与补算：**保留该生产链路，但对新任务使用持久摄入/变化游标和受影响历史桶重算。原 `get_yesterday_date_range()` 按 ES 最新业务 timestamp 推进，不能直接承接本期的迟到结算、补报和覆盖修正。重跑同范围使用相同业务键，避免重复累加。
5. **多租户：**调度先通过既有跨租户入口枚举目标租户，再逐租户设置 context 并读取事实；中间表显式写 tenant_id。不能照搬某些旧表无 tenant 字段的结构，也不能在 bypass 中无范围读写新事实。
6. **查询接入：**在 `telemetry_search/domain/init_dataset.py` 注册新 dataset、维度与指标。Token/精确提交计数沿用标准聚合；两种时长按 §8.1 使用专用计算服务或可验证的预计算结果。

### 7.3 可靠性规则

- **接收 ACK 必须在事实与接收进度事务提交之后。** 接收后依靠持久待投影状态推进 ES，失败不丢弃；复用既有 commit-before-ACK 原则。
- 相同业务键/版本且 payload 相同是幂等成功；相同键/版本但内容不同是冲突，记录并拒绝，不用最后到达者覆盖。乱序先存事实，按 seq/version 重放，未补齐的流标记 partial。
- 对已有结算重放必须读取既有唯一事实，不再发起模型调用、不再结算扣费。新增分析投影不参与配额决定。
- 不仅按业务发生日扫描“昨天”；消费持续摄入/变化游标，发生迟到数据时回补历史桶。游标不是 `max(occurred_at)`，而是已提交的连续消费进度。
- 执行端使用持久源日志与可重放上报队列；崩溃恢复按 source seq 补报。多个服务进程共享的权威状态放 SQL/Redis/MinIO，不依赖某台机器本地文件；Desktop 本机 WAL 只负责其 Host 的采集与重传。
- 后台心跳丢失不写伪终态；没有源结束事件的部分返回 open/incomplete。可展示已确认小计，不把未知尾部当 0 或无限延长。
- producer 在企业登录/绑定时登记身份、版本、capabilities 与采集起点，服务端维护覆盖清单；只有全部相关已登记来源的连续进度得到证明，才能声称范围完整。未升级设备、未上报的来源或无法枚举的历史来源都要披露覆盖不足。不能因为“没有收到事件”就推断该成员没有使用；这份采集完整性清单不对外提供人数指标。
- Token、轮数、执行事件各自有可追溯起点和保留期。建议统计事实与现有审计正文生命周期解耦；确切保留期和容量需评估，删除前不得把已失去重算依据的区间继续标为完整可追溯。
- 新中间表仅由 BiSheng 内置 Celery 任务生成，沿用开源生产链路；Gateway 与独立 `bisheng-telemetry` 均不注册或写入这些新索引。

## 8. 对看板提供什么查询能力

拟新增 `POST /api/v1/dsh/usage-analytics/query`；该路径为方案占位，尚不存在。现有 usage-summary/overview 保持旧返回契约，内部可逐步共享计算函数；不要把旧 message_count 静默改为主动轮数。

### 8.1 复杂时长指标在哪里执行

**两种活跃时长使用专用计算逻辑，不能仅依靠现有虚拟指标配置。** 当前 `MetricConfig.is_virtual=true` 只分派到 formula、sum_field、index 或预设 aggregations；没有自定义 handler/calculator 字段和执行入口。此前“复用看板查询”的范围限于安全过滤、标准聚合、dataset 与展示协议，不包含现成的区间算法。

推荐本期由 DSH 使用分析应用服务接收规范化查询，完成数据范围授权后，调用专用的活跃时长计算服务：

```text
使用分析查询接口
  → 验证租户、组织/成员范围及支持的维度
  → 活跃时长计算服务：取相交区间、裁剪、并集合并、分桶
  → absolute_active_seconds / relative_active_seconds + 覆盖信息
```

如果产品还需要在现有自定义看板编辑器里选择这两个指标，可以将它们作为虚拟指标展示，但必须新增一个受控的计算类型字段（如 `calculator`）和指标分派适配器；现有代码并没有这个字段。适配器调用同一个使用分析服务，不能在 `query_one_metric()` 另写一套时长公式或直接绕过数据授权。该扩展仅在明确需要通用看板接入时实施，不是固定查询接口的前置依赖。

| 指标 | 专用计算 | 什么情况下可以沿用普通 SUM |
| --- | --- | --- |
| 绝对活跃时长 | 同成员、同 root 内主子 Agent/attempt 区间先合并；多个 root 累加 | 读取已按 root 去重、切桶且满足查询范围/组织筛选的结果；原始 Agent 区间不能直接 SUM |
| 相对活跃时长 | 先限定所选事实，再按成员合并跨 root 区间；不同成员累加 | 只有预计算结果覆盖完全相同的筛选语义且桶不重叠时才可 SUM；不能把任意 Session/重叠部门分组的 relative 值相加 |

性能优化放在计算服务内部：先压缩同 root 的有效区间；常用日/小时查询可按已声明的组织口径预计算成员桶结果。跨桶区间先精确切开，查询边界落在桶内时按原始精确区间重算边界；新筛选改变去重集合、存在组织重叠或缓存维度不足时回到有界的区间计算。不能用已按全范围合并的成员区间去响应任意更窄的授权/组织筛选。

**不采用“每条原始事件写一个 duration 字段，再在旧虚拟指标里 SUM”的方式。** 同成员两个 root 都运行同一小时，绝对时长是 2 小时，相对时长是 1 小时；一旦先按 root 求和丢掉时间位置，单靠这些标量不能恢复相对时长。

### 8.2 请求与返回

```json
{
  "start_at": "2026-11-30T00:00:00+08:00",
  "end_at": "2026-12-01T00:00:00+08:00",
  "department_ids": [10, 11],
  "include_descendants": true,
  "user_ids": [101, 102],
  "granularity": "hour",
  "group_by": "department",
  "metrics": ["tokens", "active_submissions", "agent_active_seconds"],
  "token_filters": { "model_ids": [1, 2], "trigger_sources": ["user", "scheduled"] },
  "include_previous_period": true
}
```

`token_filters` 只影响 Token 指标，并在返回中明确各指标的 effective_filters。轮数/时长没有天然模型归属，不能因为一个 root 用过某模型就把整个 root 的时长分配给该模型；若调用方要求所有指标共用模型筛选，应拒绝不支持的组合。触发来源分组按 PRD 用于 Token/主动提交，时长默认只按成员/部门/时间聚合。

为覆盖 Demo，查询契约还需显式支持：

- `department_scopes`：逐项声明 department_id + DIRECT/SUBTREE，支持“某部门直属”与“下级部门含全部下属”同时作为不同分组行；原 department_ids + include_descendants 可保留为统一范围的简写，两种请求格式互斥。
- `include_zero_members`：按已有组织目录补齐范围内无用量的成员行，已覆盖时返回 0；它不新增人数埋点或使用人数指标，未知覆盖仍按 availability 返回。
- `sort`：按 tokens / active_submissions / absolute_active_seconds / relative_active_seconds 全范围升降序排序，再分页；同值按 subject_id 稳定排序。不能只对当前成员分页做排序来冒充全范围排名。
- 概览、热力图、部门/成员对比各自发起独立查询，分别携带自己的日期和组织范围。不能把三个组件的筛选误绑定成一个全局 scope。

| 返回部分 | 必须包含 |
| --- | --- |
| `scope` | 唯一 tenant、实际部门/成员范围、直属/下级选项、org_basis、timezone、range、各指标实际筛选条件 |
| `totals` | 同范围 Token 各分项、主动轮数、absolute_active_seconds、relative_active_seconds；全量范围汇总不能取当前分页行求和 |
| `buckets` | 桶起止及同口径指标；精确范围的首尾可以是不完整小时/天。零桶仅在确认被覆盖时填 0 |
| `groups` | 成员/部门 ID、名称、指标、范围是否重叠、游标；Token 可单独按 model/trigger/token_type 明细分组 |
| `group_buckets` | 部门/成员 × 日/小时的二维结果，每格包含值及完整性，供热力图使用；同时按同一 scope 返回行合计与列合计，分页时不把当前页列和当成全范围列合计 |
| `token_breakdown` | 同范围按模型、按 Token 三分类型、按触发来源的独立聚合；auto_tokens 为已知自动来源的小计，unknown 单列，不能混入人工或自动 |
| `previous` | 上一等长周期的同口径结果与独立覆盖信息 |
| `availability` | 每指标的 supported_from、traceable_from、updated_at、completeness、缺失/未知原因、未结算调用数、未归因数、open_attempt_count、source_gap_count、cache_detail_known_call_count |
| `snapshot` | 同一响应的 ingest_cutoff / projection_version / as_of 与来源游标；用于汇总、桶和对账样本一致读取 |

Token/次数返回整数；秒数保留至毫秒精度的数值，汇总后统一换算。单位、占比、人均、趋势计算和热力图样式由看板负责。本期不提供在范围外的人数分母；前端如需人均指标必须另有已确认分母，不能从本次返回的“有记录成员行数”冒充总人数。

### 可用性约定

| 场景 | 返回约定 |
| --- | --- |
| 已覆盖，范围内确实无事实 | 值为 0，completeness=complete |
| 有已结算调用，也有未结算 | 返回已确认 Token 小计，completeness=partial，单列 pending/unknown 调用数；不能把小计展示成完整总量 |
| 所有调用尚未结算 | Token 为 NULL，原因 pending/usage_unknown，调用数可返回；不返回假 0 |
| 总 Token 已知，缓存明细不齐 | 总 Token 可用；按缺失的读/写字段分别标记拆分可用性；R 缺失则 Demo 三分图不可用，只有 W 缺失不阻断三分图 |
| 老客户端未接提交/状态采集 | Token 按实际覆盖返回；轮数/时长为 NULL、unsupported，分别给出起点 |
| 状态流有缺口或尚未结束 | 仅返回已确认时长小计，标记 partial/provisional 和缺口，不补造尾部 |
| 查询跨越支持起点或事实保留边界 | 标记 partial，给出实际覆盖子区间；完整未覆盖的指标为 NULL |

`updated_at` 是投影/事实读取的实际新鲜度，不能只取查询执行时间；`as_of` 不能替代覆盖完整性。迟到数据会形成新 revision，同范围重查允许修正原桶。

一次 SQL 查询使用同一受支持的一致性读取事务；一次 ES 查询使用同一 PIT 或已发布的固定投影代。只有相关数据集投影达到声明的摄入截点，才发布该截点；响应附带各来源连续游标。多源数据不存在仅靠一个最大时间戳就能证明的全局完整水位。

查询预算建议先沿用现有服务对日粒度最长 366 天、小时最长 7 天的有界约束作为初值，结合 PRD Demo 的实际时间范围压测后确认。成员/部门分组分页、批量 ID 限制及区间数上限在正式设计中给出；超限明确报错或走已有异步任务能力，不返回截断后的假全量。

## 9. 实施拆分与影响范围

| 阶段 | 改动与可验收结果 |
| --- | --- |
| A：确认契约与样本 | 确认 §10 的口径；拿目标版本的逐调用、prompt 接受、并行/等待/重试、组织样本核验字段覆盖；形成正式 spec/design |
| B：Token 数据能力 | 扩展调用元数据与组织快照；复用结算投影；实现总量/构成/来源/模型/日小时查询，完整揭示未知用量；先对账可用历史 |
| C：主动提交 | Desktop/Harness 接受节点、持久接受与重传；平台摄入和唯一约束；接通主动轮数查询，拒绝/取消/重试样本对账 |
| D：执行时长 | Host 状态适配、缺口检查与时钟校准；区间投影；主子、跨 root、跨成员、跨日并集查询 |
| E：中间表生产与联调 | 在 BiSheng 内置 `telemetry/domain/mid_table` 和 Celery/Beat 链路接入新中间表；注册 dataset、安全范围、覆盖信息与统一快照；输出脱敏可复算样本，由看板侧接入 |

主要代码改动预计落在：

- BiSheng `dsh/domain/{schemas,models,repositories,services}`、`dsh/api/endpoints` 与 runtime 组装；Alembic 增量迁移；组织事实与授权通过所属模块应用接口获取。
- Desktop enterprise 插件/Host admission 与运行状态扩展；现有企业认证 broker 透传新事件，避免渲染器独立统计造成漏报和重复。
- BiSheng `telemetry/domain/mid_table/` 新中间表模型，`worker/telemetry/` 生成任务、`worker/__init__.py` 注册及既有 Beat 调度配置；`telemetry_search` 新 dataset/查询适配。旧 `mid_*` 继续承担旧指标。

架构约束按 [constitution.md](../../constitution.md) 执行：分层调用、MySQL/DM8 兼容、租户 Context、PermissionService/F048、统一错误码、凭证不入埋点、跨进程权威状态不存本地磁盘。本方案未申请新的模块错误码，也未把看板购买授权视为组织数据读取授权。

## 10. 产品口径与现场证据待确认

这几项不影响提出技术路径，但影响正式验收，不能靠现有代码推断为已确认：

1. **“服务端接受”的服务端指谁。** 推荐以实际执行的 Harness Host 为准，Desktop 本地后台进程也是 Host，云端执行则以云端 Host 为准；平台事件接收时间不替代接受时间。如果要求“中央 BiSheng 先接受才计数”，需额外增加中央提交准入协议，当前模型 API 无法承担该语义。持久 admission 边界必须在运行端实现并验证。
2. **部门归属。** 建议事件时唯一主部门；需确认是否允许多任职部门重复归属、老数据当前组织口径是否接受，以及异步上报期间无法证明历史归属时如何展示。人数分母与全员历史名册均不纳入本期。
3. **主动动作边界。** 普通新消息、queue/steer 计入；纯 RPC 问答、显式重新生成、手工继续子 Agent 是否作为新提交，需要在 spec 中列举。技术重试与自动任务不计主动轮数已由 PRD 明确。
4. **覆盖与容量。** 目标 Desktop/Harness 版本、实际使用的供应商/协议、自动任务类型、统计开始日、事实保留期、可接受延迟和查询规模需用目标环境样本确认。建议 15 秒检查点与有界查询只是技术初值。

## 11. 对账与验收样本

本表是方案的验证清单，不是已执行测试；正式 `test-cases.md` 在 SDD 设计确认后按项目 QA 模板生成。

| 验证点 | 样本和预期 |
| --- | --- |
| 调用去重与补结算 | 同 request/version 重报 3 次只计 1 次；未知变已知更新原桶；合法新尝试有新 call_id，已结算失败/取消也累计 |
| 缓存构成 | 1000 输入含读 600、写 100，输出 200，Demo 三分结果 N=400/C=600/O=200/T=1200；四分结果 300/600/100/200；读/写缺失分别处理 |
| 多协议覆盖 | chat 与 native Responses；缓存不支持/未返回/明确为 0；未结算、RECONCILED；核查供应商隐藏重试与上游账单 |
| 提交计数 | 同会话 3 次接受、多个模型/子 Agent/重试仍为 3；接受后失败/取消仍计；拒绝不计；自动任务 0 轮但保留 Token |
| 接受与崩溃窗口 | accepted ACK 丢失后同 ID 重发、inbox 中取消、接受记录持久化后进程崩溃；恢复后不丢轮数、不重复投递/计数 |
| 并行合并 | 同成员两 root 各 10 分钟同起止：绝对 1200、相对 600；不同成员不互相去重；多层子 Agent 不重复叠加 |
| 等待和恢复 | 模型/工具等待计入，排队/用户等待/暂停/退避扣除；新 attempt 不增加主动轮数；断连无结束只报确认小计 |
| 时间边界 | 23:55–00:05 两天各 300 秒；小时跨桶；查询开始前已运行的区间仍计交集；恰好 end 的新调用/提交不进入本期 |
| 组织与历史 | 直属/全部下级、多选父子去重、调岗/部门移动、离职后历史、无部门/无历史归属；总计不由重叠组行累加 |
| 权限 | 两租户同用户/类似 session 标识；非管理员/部门范围角色；伪造 tenant、部门、snapshot；列表/汇总/桶/枚举均不越界 |
| 可靠性 | seq 乱序/缺口、冲突 payload、账号切换、客户端重启、SQL/ES 失败及补跑、日志保留起点、时钟回拨/跨设备误差 |
| 一致性 | 同 snapshot 的总计与分桶可对账；分页不改变总计；来源含 unknown 可对回总量；上一周期覆盖不足不当 0 |
| 兼容和部署 | 老客户端只提供 Token 时明确不可用项；与其他开源中间表共用 BiSheng Beat/worker/ES 链路；任务注册/调度、双数据库迁移及回滚、现有旧看板契约回归 |

联调交付：查询入口及字段/单位说明、每指标覆盖起点和更新时间、脱敏逐调用与提交关联样本、状态区间及并集复算脚本、组织与权限样本。当前只有源码层调研，未连接目标 DSH、供应商账单或客户数据库，未执行本表中的功能/部署验收。

## 12. Demo v16 查询能力逐项对照

### 12.1 核查依据与结论

- 文件：用户提供的 `/Users/zhangguoqing/Downloads/BISHENG客户端使用分析-Demo-v16-离线版.html`，入口 `#/dsh?tab=usage`。
- SHA-256：`47038a81fa0101c32f765a08c80b8bbed9c864ed2deb6bdb85f8f1d1492d69fd`。
- 方法：静态解析本地 HTML 的 inline module、组件连接关系、中文文案与内嵌模拟数据；未执行该 HTML 的脚本。浏览器 file 协议访问被安全策略拒绝，因此未进行页面交互/样式验收。
- 核对计算入口：`Co`（范围汇总）、`UJ`（成员小时值）、`UM`（上期）、`D6e`（概览）、`N6e`（Token 构成）、`oee`（热力图）、`YJ`（部门/成员对比）、`Qc`（日期选择）。这些名称来自该构建产物，仅用作本次定位证据。

**本方案可以覆盖保留范围内的核心查询，但现有 alpha2 并未实现这些新增能力，也不能不改接口就完整照接 Demo。** 需要落实本期事件采集、中间表、两种时长专用计算和以下查询契约补充。人数/复核相关展示按已排除范围收缩；人均模式有分母依赖，单独标为待确认。

### 12.2 支持矩阵

| Demo 展示或查询 | 本方案能否覆盖 | 数据/查询条件与调整 |
| --- | --- | --- |
| Token 总量、主动对话、绝对/相对时长卡片 | 可覆盖保留指标 | 同范围 totals；轮数返回原始已接受主动提交。Demo 当前固定 effective，会扣人工无效；本期不能沿用这个口径或把无效数伪装成 0 |
| 三张每日趋势图，时长两条曲线 | 可覆盖 | 日桶分别返回 tokens、active_submissions、absolute_active_seconds、relative_active_seconds；前端换算万 Token、轮、小时 |
| 较上一等长周期变化 | 可覆盖 | previous 使用同一范围和算法；前期为 0 与前期未覆盖要区别返回，不生成误导的百分比 |
| 模型 Token 构成、占比及排序 | 可覆盖 | 同范围按 model_id 精确聚合，保留名称；占比由前端除以同范围已确认总量 |
| 未命中输入 / 缓存命中输入 / 输出三分图 | 可覆盖，已修正映射 | 必须按 §5.1 映射 I-R / R / O；原结算 input 是 inclusive，不能直接塞进 Demo.input，也不能把缓存写并入命中栏 |
| 自动任务 Token 占比 | 可覆盖，需新归因字段 | trigger_source=user 映射 manual；已知 scheduled/automation/system 归入 auto，unknown 单列。分母包括所有已确认 Token，自动任务没有主动轮数但有消耗 |
| 活跃热力图：按部门 / 按成员，按天 / 单日 24 小时 | 可覆盖，需二维返回契约 | group_buckets 同时表达行对象和时间桶；Demo 实际可选指标是 tokens / runtime，runtime 必须映射 relative_active_seconds，不是 absolute |
| 热力图部门直属单列、直接下级各含其全部下属 | 可覆盖，需逐行范围 | 以 DIRECT/SUBTREE 分组描述生产行，不能只用一个 include_descendants 布尔值表达所有行；父子重叠只影响展示行，总计按事实集合去重 |
| 日期格下钻小时，部门小时格下钻成员 | 可覆盖 | 点击后携带明确日期、小时范围和该行 DIRECT/SUBTREE scope；小时视图只查询所选一天，兼容现有方案的小时有界范围 |
| 行周期/单日合计、范围峰值及固定色阶 | 可覆盖 | 返回全范围行/列合计或在完整二维结果上计算；峰值是列合计最大值，不能从分页局部行求“全范围峰值”。固定色阶由前端使用 Demo 阈值，不新增埋点 |
| 部门对比：多选部门、父子组织同时比较 | 可覆盖 | 每行独立按该部门的 subtree 求指标；标记父子关系和重叠。不能把重叠比较行相加当选中范围总量 |
| 成员列表：全部下属 / 仅直属、零使用成员 | 可覆盖，复用组织目录 | 成员和组织元数据来自现有目录，按成员补零；未覆盖指标是 NULL。无需新增“使用人数”埋点，也不能只按有事实的成员生成列表 |
| 部门/成员按 Token、轮数、两种时长排序 | 可覆盖，需补 sort 契约 | 在全范围结果上稳定排序后分页；时长排序走同一专用计算/预计算结果，不在旧虚拟指标里另写公式 |
| 部门对比“人均”模式 | 有条件，待确认 | Demo 分母是筛选范围内全部成员，包含未使用成员。若允许复用现有目录的当前成员数，可计算但必须声明当前组织口径；若“总人数不做”也排除该分母，则人均模式一并隐藏。本期不新增人数/名册历史采集 |
| 使用人数/总人数、部门覆盖文字 | 本期排除 | 概览副标题、部门比较行和热力图人数副标题中相关统计展示应按范围收缩，不输出伪人数 |
| 调整后/无效/待判断轮数、复核按钮与复核明细 | 本期排除 | 主动轮数卡片改用 raw；移除 pending/invalid 提示及复核入口，不把 Demo 当前复核后结果作为本期对账标准 |
| AI 分析中的模型用量差额 | 基础数值可覆盖 | 同模型本期/上期 Token 差额由现有聚合得出；自然语言分析流程由看板侧负责 |
| AI 内容主题、无效 query 判断、人工复核内容 | 不由本期统计埋点提供 | Demo 使用虚构 theme/text/context；本期只采集元数据，不能从 Token/时长推断主题和工作质量，也不新增内容复核采集 |

Demo 的成员行显示模拟岗位名，但当前实际组织查询调用都使用 `Gc(..., "all", ...)`，没有接入岗位筛选参数。不能因为文案里提到岗位，就把现有权限角色直接当业务岗位或宣称已支持岗位维度；未来需要时另行定义岗位来源。

### 12.3 与 Demo 对接时的字段及单位

| Demo 字段 | 平台字段/转换 | 单位与说明 |
| --- | --- | --- |
| `tokens` | total_tokens | 原始整数；概览/对比前端除以 10000，热力图可显示 Token |
| `input` | non_hit_input_tokens = input_tokens - cache_read_tokens | 未命中读缓存输入，含缓存写；平台 inclusive input 不能直接绑定 |
| `cache` | cache_hit_input_tokens = cache_read_tokens | 命中缓存输入；cache_creation_tokens 单独保留 |
| `output` | output_tokens | 原始整数 |
| `rounds` | active_submission_count | 本期固定 raw 主动提交，不应用复核扣减 |
| `absolute` | absolute_active_seconds | Demo 内部分钟；显示小时除以 3600 |
| `relative` | relative_active_seconds | Demo 内部分钟；显示小时除以 3600 |
| 热力图 `runtime` | relative_active_seconds / 60 | 分钟；先逐成员跨 root 去重，再按成员相加，不跨成员去重 |
| `autoTokens` | 已知自动来源的 total_tokens 小计 | 不能将无法归因的调用默认归入 auto |

固定色阶、万 Token 显示、百分比和图条长度由前端计算。热力图、概览、对比组件各自持有日期/组织状态，必须分别请求；不能拿概览响应去响应一个不同范围的比较或热力图。

### 12.4 模拟数据静态复算

读取 Demo 内嵌的两组各 2758 条模拟记录/运行区间，以默认销售中心含下级、2026-11-11 00:00 至 2026-11-18 00:00（Asia/Shanghai）为例，按源码算法独立复算：

| 值 | 结果 |
| --- | --- |
| Token 总量 | 8,240,137 |
| 未命中输入 / 命中缓存输入 / 输出 | 5,850,509 / 906,429 / 1,483,199，合计等于总量 |
| 原始主动提交 | 571 轮 |
| Demo 调整后轮数 | 570 轮；本期不采用这个值 |
| 自动任务 Token | 559,937 |
| 绝对活跃时长 | 385,560 秒 |
| 相对活跃时长 | 277,320 秒 |

逐日、逐小时切分后的绝对/相对时长之和分别等于整周期值。这只证明本次对 Demo 样例算法和单位的理解一致，不代表业务代码、查询接口、真实运行端采集或客户环境已经通过验收。
