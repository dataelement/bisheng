# BISHENG 客户端使用分析：数据采集与查询技术方案

- 日期：2026-12-01
- 状态：SDD 调研输入；按用户本轮反馈简化，范围以 [Discovery](../../../features/v3.1.0-alpha2/001-client-usage-telemetry/discovery.md) 为准，尚未实施。
- PRD：[客户端使用分析｜后端数据开发需求](https://dataelem.feishu.cn/wiki/H40Iw894cietQdkLroac2Z9ynnd)；用户修正优先于 PRD/Demo。
- BiSheng 基线：`origin/feat/3.1.0-alpha2` / `21c0c9a0843b497e1c3ca74b2f155b220facab4f`；分支 `codex/alpha2-client-usage-telemetry`。
- 客户端基线：`origin/V1.4.0` / `25173d401471f6e15e5b8cfe3d1d03d913a8ed24`；分支 `codex/v140-client-usage-telemetry`。
- 当前决策：**普通埋点 + 现有 T+1 开源中间表同步 + 指标查询**。不新增统计 SQL 账本、投影进度表、CDC/摄入游标、投影版本发布或 PIT 一致性协议；不要求接受 ACK 前落盘。
- 本文是技术路径输入，不替代 [SDD Guide](../../SDD-Guide.md) 的 spec/design 阶段。

## 1. 范围与统计保证

本期提供 Token、原始主动对话轮数、绝对/相对活跃时长及其部门/成员、日/小时维度查询。

明确排除“有使用人数与总人数”“调整后/无效/待判断轮数”、自动任务分类及占比。人均模式建议复用现有目录，具体口径见 Discovery P-01；不新增人数采集。

用户已明确这是 T+1 统计。沿用普通埋点的异步写入与失败日志，接受业务执行、埋点和中间表之间的延迟，不建设与业务事务一致的统计账本。按已收到数据统计；保留正常去重、单位、时间切分和区间并集算法，不增加崩溃后精确恢复每条埋点的保证。

轮数在**运行端服务端成功接收用户新消息/附件**后产生埋点。推荐以 Host 的 `session/prompt` 接受结果或等价公开接受事件为依据，不能仅凭 UI 按钮点击计数；不等待本地磁盘、平台 SQL 账本或模型执行成功。

## 2. 已核查的复用入口

| 能力 | 源码入口 | 本期复用与必要改动 |
| --- | --- | --- |
| 公共用户上下文与事件 | [base_telemetry_schema.py](../../../src/backend/bisheng/common/schemas/telemetry/base_telemetry_schema.py) | `user_id` 在 `UserContext` 中；建议同级增加 `tenant_id`，全部默认埋点共用，不在每类 event_data 重复定义 |
| 普通埋点写入 | [telemetry_service.py](../../../src/backend/bisheng/common/services/telemetry/telemetry_service.py) | 现有异步任务/线程池写 ES、异常记日志的机制符合本期保证；补服务端租户注入、租户维度缓存和新事件的稳定 ID |
| 开源中间表基类 | [base.py](../../../src/backend/bisheng/telemetry/domain/mid_table/base.py) | `BaseRecord` 已继承 `UserContext`，中间表自然携带同级 tenant/user 字段；补 common mapping 与实际生产代码的赋值 |
| T+1 同步任务 | [mid_table.py](../../../src/backend/bisheng/worker/telemetry/mid_table.py)、[CeleryConf](../../../src/backend/bisheng/core/config/settings.py) | 沿用分页、bulk、任务注册和每日 00:30 调度；新增相应中间表任务，不放 Gateway 或独立商业 telemetry 服务 |
| 既有 Token 计量 | [model_call.py](../../../src/backend/bisheng/dsh/domain/models/model_call.py)、[usage.py](../../../src/backend/bisheng/dsh/domain/repositories/usage.py) | 从现有 DshModelCall 读取租户、用户、模型、时间和已取得的实际 Token；不再累计一份 model_invoke，不改变已有计费/配额及其内部处理 |
| 看板查询 | [component.py](../../../src/backend/bisheng/telemetry_search/domain/services/component.py)、[search_engine_service.py](../../../src/backend/bisheng/telemetry_search/domain/services/search_engine_service.py) | 复用 dataset、标准 sum/分组/时间桶；所有访问入口补不可覆盖的服务端租户条件，时长另用区间算法 |
| 旧查询入口 | [dashboard.py](../../../src/backend/bisheng/telemetry_search/domain/services/dashboard.py) | 组件查询目前只验看板 visible 后调用 DataQueryService；枚举另有按当前租户成员过滤的兼容逻辑。新字段上线后统一按事件 tenant 过滤，不能只保护新增 API |
| 客户端 V1.4.0 | enterprise 插件、锁定 Harness 0.2.2-rc.5 及相应 patches | 复用公开接受/执行事件；append 不等落盘是已核查事实，本期无需改变此契约。遵守企业插件白名单，支持 Desktop 与 Headless Web |

`DshModelCall.session_id` 是认证会话，不是业务对话。业务对话使用 `root_session_id / agent_session_id`，不能据认证会话合并时长。现有 `message_count` 是模型调用数，不改名冒充主动轮数。

## 3. 简化后的链路

```mermaid
flowchart LR
    Host[运行端服务端接收消息 / 执行状态] --> Ingest[BiSheng 认证埋点入口]
    Context[服务端 UserContext / tenant_id] --> Ingest
    Ingest --> Raw[(现有原始埋点 ES)]
    Raw --> Task[现有 BiSheng T+1 Celery 中间表任务]
    Calls[(既有 DshModelCall)] --> Task
    Task --> Mid[(开源中间表 ES)]
    Mid --> Query[指标查询 / 时长并集计算]
    Scope[租户过滤 + 既有访问权限] --> Query
    Query --> Board[看板或 Demo 调用方]
```

原始运行埋点进入现有 ES；Token 来自已有计量表。新统计查询只读取 T+1 中间表，不拼接当日实时业务数，也不建设另一套 SQL 统计事实及投影链路。

## 4. 默认埋点租户字段与旧数据兼容

### 4.1 字段放置与可信来源

建议增加 `UserContext.tenant_id`，与 `user_id` 同一级。原始事件的路径为 `user_context.tenant_id`；`BaseRecord` 展平后是中间表顶层的 `tenant_id`。

以下仅示意新事件拟定字段；event_data 保留现有序列化时加事件名前缀的规则，公共 timestamp 仍为 epoch 秒：

```json
{
  "event_id": "stable-submission-event-id",
  "event_type": "dsh_submission_accepted",
  "timestamp": 1796086800,
  "user_context": {
    "tenant_id": 18,
    "user_id": 1001,
    "user_name": "example",
    "user_group_infos": [],
    "user_role_infos": [],
    "user_department_infos": []
  },
  "event_data": {
    "dsh_submission_accepted_submission_id": "prompt-request-id",
    "dsh_submission_accepted_root_session_id": "root-session-id",
    "dsh_submission_accepted_agent_session_id": "agent-session-id",
    "dsh_submission_accepted_accepted_at": "2026-12-01T09:00:00+08:00"
  }
}
```

- HTTP 入口从已验证身份和该次请求的租户上下文取值；不能接受客户端指定另一个 tenant_id。
- 后台/Celery 路径显式携带所属业务对象或任务的租户；当前任务跨租户扫描时，每条记录保留源对象租户，不能统一填 Beat 默认租户 1。
- 缺租户的历史反序列化兼容可用 `None`；新写入必须显式解析。无法解析的普通后台事件可保留为未知，不影响主业务，不进入任意租户的统计。
- 现有用户上下文缓存按 user_id 索引且 TTL 60 秒；增加租户字段后改为 `(tenant_id, user_id)`，并在创建异步任务/线程前捕获已解析身份，避免账号/租户切换后错配。
- 新 ID 仅用于统计去重，不承担持久化承诺。新消息事件优先按 tenant/user/submission 形成稳定 ID；普通旧事件原 ID 行为保持兼容。

### 4.2 兼容方案

| 数据情况 | 处理方式 | 租户查询行为 |
| --- | --- | --- |
| 已有 tenant_id，或可由原业务记录/可靠映射确认事件租户 | 保留或一次性回填，保留原事件时间及 ID | 按已确认 tenant_id 查询 |
| 能证明某段旧数据全部属于指定单租户 | 显式指定该租户回填；不能只因当前关闭多租户就认定全部历史属于 1 | 回填后正常查询 |
| 只有 user_id，历史归属唯一且可确认 | 通过服务端确认的 user→tenant 映射回填，含离职/禁用用户；不只查当前有效成员 | 回填前允许限定范围的兼容查询，回填后按 tenant_id 查询 |
| 发生迁租等情况，事件时租户存在歧义 | 用可核对的业务记录、已有迁移记录或运维确认的归属映射处理；不直接套当前租户 | 单独列出待确认范围，不静默算作 0；不能无依据开放给任意租户 |
| 旧客户端没有主动提交/状态事件 | 保留已有 Token 能力 | 不从调用数/在线时间回填轮数和时长，标记该能力起点 |

兼容重点：

1. **结构兼容：**旧文档缺字段仍可读取；不能用默认租户 1 或反序列化时的当前请求租户填补它。
2. **索引兼容：**原始 ES 的 `user_context.tenant_id`、中间表 common_properties 的 `tenant_id` 都补显式 mapping。当前 ensure_index 仅在新建索引时建 mapping，因此已存在索引还需要补 mapping 操作，不能只改 Python 字典。
3. **生产兼容：**修改基类不等于所有中间表已有租户；扫描已有生产调用，把业务记录或原始埋点的租户显式传入。旧数据按可确认范围回填或重建，不做无依据全量归属。
4. **查询兼容：**历史回填与过渡查询属于本次交付，不能只加 tenant_id 条件后把全部旧数据滤掉。过渡分支只允许“缺字段 + 服务端确认属于目标租户的历史记录”；不能增加“tenant 缺失就全部返回”的 OR 分支，不能覆盖已有非空 tenant_id。
5. **组织口径：**现有埋点已带部门/角色快照；沿用已记录信息和现有目录能力。不建设新的组织历史库或 org_snapshot SQL 表。当前租户成员关系只能用于当前目录，不能单独证明历史事件租户。

### 4.3 回填、过渡查询与上线顺序

**历史兼容必须随租户过滤一起交付。** 默认方案是先补齐正在被看板查询的历史中间表，再切换查询；原始埋点同时按批次回填，使后续日期补跑不会再次产出缺 tenant_id 的中间表。只补 mapping 或只让新事件带字段都不算完成历史兼容。

1. **盘点历史：**逐个受影响的原始/中间索引统计已有 tenant、缺 tenant、可确认归属及待确认范围。通过现有 user_tenant 全部相关记录、业务对象及已有迁移记录生成一次性归属映射，包含离职/禁用成员。不能把一条当前 active 关系直接解释为该用户全部历史都属于该租户。
2. **先改新写入：**公共上下文及所有中间表生产路径带真实 tenant_id，确保回填期间不再持续产生同类缺字段记录。HTTP/Celery 来源分别按现有可信上下文取值。
3. **批量回填：**保留原 _id、业务时间与指标数值，只补可确认的租户。原始索引和中间表都处理；以确定性的业务键支持普通失败重试，不新增投影进度表或长期历史归属系统。
4. **过渡期兼容：**尚未回填的可确认旧记录，按下述双分支查询。已有 tenant_id 的记录始终按其字段隔离，不能因为 user_id 属于当前租户而重新放行。
5. **核对后切换：**按目标租户、日期与指标核对“已回填 + 可确认旧分支”的数值和遗漏清单；回填完成的索引转为纯 tenant_id 查询。仍有歧义的数据需完成一次性归属确认或在交付记录中明确处理范围，不能把历史数值突然下降作为默认兼容结果。

过渡查询语义：

```text
其他日期/部门/成员条件
AND (
    tenant_id = 服务端已验证的目标租户
    OR (
        tenant_id 不存在
        AND 已确认属于目标租户的旧记录条件
    )
)
```

归属唯一且已确认未跨租户的用户，旧记录条件可直接用服务器生成的 user_id 集合；需要按时间区分的迁租用户只能加入已确认的时间段或记录 ID，尚未确认者不进入此集合。同一份归属规则用于回填和过渡查询，前端不能提交或扩大该集合。原始索引字段路径为 user_context.tenant_id/user_id，中间表为顶层 tenant_id/user_id。

现有 get_dataset_field_enums() 已按 UserTenantDao.aget_active_user_ids_by_tenant() 对无 tenant 的旧索引过滤，可复用其服务端 terms 查询形态；它仅覆盖当前有效成员，不能原样充当完整历史归属方案。固定统计接口、旧组件查询、虚拟指标的各子查询和枚举需统一应用上述规则，避免一个入口补齐而另一个入口仍漏数据或越界。

这只是一次性历史补字段与短期读兼容，T+1 同步节奏及普通埋点保证不变。当前尚未连接客户 ES/数据库，不能宣称全部旧数据都已能唯一归属或回填完成。

## 5. 采集事件与字段

沿用 `BaseTelemetryEvent` 的公共 event_id、event_type、timestamp、user_context、trace_id、event_data。公共字段新增 tenant_id；不要求 producer epoch、严格 seq、持久游标、日志世代或落盘检查点。

| 数据来源 / 事件 | 触发点 | 专属字段与用途 |
| --- | --- | --- |
| 既有 DshModelCall | T+1 任务读取调用记录 | request_id、tenant/user、model_id/名称、started_at、状态、用量来源、input/output/total、cache_read/cache_creation。读取已有值，不新增计量事件或结算链路 |
| 新 `dsh_submission_accepted` | 服务端成功接收一条用户新消息/附件 | submission_id（复用 prompt requestId）、root_session_id、agent_session_id、accepted_at、可选 delivery_mode。接受后排队、失败或取消仍计一轮 |
| 新 `dsh_agent_state_changed` | 运行端公开执行状态发生变化 | root_session_id、agent_session_id、parent_session_id、run/attempt 标识（可取得时）、previous_state、state、state_at。只上报时间与状态，不上传消息/工具内容 |

普通新消息和附件计入；空内容继续、纯工具问答 RPC、技术重试、标题/压缩、子 Agent 内部消息不新增轮数。相同 prompt requestId 的重传只计一次；fork 复制的历史输入不当新提交。

状态映射的目标口径：

| 状态 | 是否计入时长 |
| --- | --- |
| RUNNING、WAITING_MODEL、WAITING_TOOL、WAITING_SUBAGENT | 计入；主子重叠取并集 |
| QUEUED、WAITING_USER、PAUSED、RETRY_BACKOFF | 排除可观测的相应等待 |
| SUCCEEDED、FAILED、CANCELLED | 结束前一状态区间 |
| 缺少起止或无法映射 | 不补造精确时长，保留数据不足说明 |

模型响应等待包含供应商内部不可观测排队，不猜测扣除。公开事件到状态的具体映射仍需在正式 design 中核实；不能直接把 running 或 turn 的整段墙钟时间当有效时间。运行端只使用企业插件公开接缝，确有缺口再提出具体上游依赖，不预设新增 Host admission/WAL。

## 6. 指标算法

### 6.1 Token

每个 request_id 只使用已有计量表的一条调用记录。失败/取消但已有实际用量也累计；未知用量不充当 0；实际 total 不使用 billed_tokens/积分替代。

设 I 为包含缓存读写的输入，R 为缓存读，W 为缓存写，O 为输出：

```text
Demo 未命中输入 = I - R
Demo 命中缓存输入 = R
Demo 输出 = O
总量 = I + O = (I - R) + R + O
```

I=1000、R=600、W=100、O=200 时，三分图为 400/600/200，合计 1200；W 已含在未命中输入内，不再叠加。四分明细如需提供则为 I-R-W / R / W / O，对应 300/600/100/200。

R 未知时保留可靠总量，三分拆分标为不可用；只有 W 未知不影响已知 R 的三分图。禁止将缺失缓存明细当 0 或把负数截断掩盖问题。按模型聚合可对回同范围已取得总量，不按任务来源拆分。

### 6.2 主动轮数

按 `tenant_id + user_id + submission_id` 去重，accepted_at 落在查询范围内的一条已收到提交事件计一轮。一次提交多次调用、多层子 Agent和技术重试均不加轮数。

不要求用户消息或统计事件先写入本地持久日志；服务器成功接收后即可埋点，上报失败按现有普通埋点语义处理。发送失败、服务端拒绝或仅 UI 点击不计。

### 6.3 两种时长

将已采集的状态起止还原成有效区间。先按主对话合并其所有主/子 Agent 区间，再按成员跨主对话合并：

```text
S(user, root) = Union(该主对话下有效执行区间)
Absolute(Q) = Sum_user Sum_root Length(S(user, root) ∩ Q)
Relative(Q) = Sum_user Length(Union_root S(user, root) ∩ Q)
```

| 样例 | 绝对秒数 | 相对秒数 |
| --- | --- | --- |
| 同一成员两主对话同时运行 10 分钟 | 1200 | 600 |
| 同一成员 A 10:00–10:10、B 10:05–10:15 | 1200 | 900 |
| 同一主对话主 Agent 10 分钟、子 Agent 内部重叠 5 分钟 | 600 | 600 |
| 两个不同成员同时各运行 1 小时 | 7200 | 7200 |
| 23:55–次日 00:05 有效运行 | 每日 300 | 每日 300 |

同成员才合并，不跨成员去重；相对值不大于同范围绝对值。日/小时桶先裁剪真实区间再求并集，毫秒精度计算、最后换算秒数。查询范围开始前已运行的区间仍需计交集，不能仅按 start_at 落入范围筛选。

Token 按调用开始，轮数按接受时间，时长按交集；UTC 存储、Asia/Shanghai 桶、范围 `[start,end)`。跨日运行需要读取相邻状态边界，缺少边界不补到 now。跨设备按采集到的 UTC 计算，不建设服务端时钟校准协议。

## 7. 沿用 T+1 中间表同步

拟新增三个 ES 中间表，均使用现有 BaseMidTable/BaseRecord：

| 中间表 | 内容 | 查询用途 |
| --- | --- | --- |
| `mid_dsh_model_call_dtl_v1` | 每 request 一行，已有实际 Token/缓存/模型/租户/成员及开始时间 | Token 总量、构成、趋势与模型维度 |
| `mid_dsh_submission_dtl_v1` | 每提交一行，稳定业务 ID、tenant/user/root、接受时间 | 精确原始提交计数 |
| `mid_dsh_active_interval_v1` | 按主对话/日期保存有效区间集合、租户与成员，字段形态在 design 落定 | 主对话绝对值，以及跨主对话重新求成员并集 |

生产方式：

1. 在 `telemetry/domain/mid_table` 定义模型，在 `worker/telemetry` 增加任务，并经现有 worker 注册和 Beat 调度。
2. 沿用现有每日 00:30 的 T+1 节奏、分页读取、bulk 写入及普通稳定业务 ID。同步可以跨租户执行，但每条结果保留真实 tenant_id。
3. 查询按各中间表实际同步结果返回，接受批次间/执行期间短暂差异。记录普通任务结果、last_sync_at 和 data_through 即可；不引入投影代、全局水位、PIT、跨表原子发布或 SQL 实时回退。
4. 迟到结算、迟到日志、失败批次按日期范围补跑处理，不新增持续消费和自动历史修正机制。新任务显式重跑 start/end 时应尊重该范围，不能让现有 helper 的最大 timestamp 推进覆盖指定起点。
5. 普通重跑覆盖相同业务键；时长集合按固定 root/date 键整体更新，避免变长区间行留下旧残项。这是普通中间表写入规则，不附加版本发布协议。
6. 默认显示已同步到的历史日期；当日/未同步范围明确给出数据截止日，不伪装成实时统计。已有 Token 计费内部机制不受新统计简化影响。

不新增此前拟定的 submission/execution_event/interval/org_scope/projection_state 等统计 SQL 表、可靠接收账本或生产者覆盖清单。

## 8. 查询与租户隔离

拟提供固定语义的使用分析查询入口，路径仍为占位 `POST /api/v1/dsh/usage-analytics/query`；旧 usage-summary/overview 保持现有字段含义。

查询支持：

- 同范围总量、日/小时趋势、上一等长周期、模型/Token 三分构成。
- 部门/成员 × 日/小时二维热力图，runtime 对应 relative_active_seconds。
- DIRECT/SUBTREE 部门行、多选和父子重叠、直属/全部下属成员、目录零值行。
- 按 Token、轮数、绝对/相对时长全范围稳定排序后分页；父子重叠行不能直接相加当总量。
- 概览、热力图和对比各自请求各自范围。人均如确认保留，使用当前目录全员分母，本期/上期相同分母。
- 响应返回 scope、totals、buckets、groups、group_buckets、token_breakdown、previous，以及 last_sync_at/data_through、支持起点和必要的缺失原因；不要求它们来自全局一致快照。
- 秒数返回至毫秒精度，展示层再换算分钟/小时。模型筛选只作用于 Token，不把整个 root 时长归给其中某模型。

**权限修订的主要目标是租户数据隔离。** 写入 tenant_id 只解决归属，ES 不经过 ORM tenant filter，所有统计读取仍需由服务端追加不可由客户端覆盖的 tenant 条件。

- 原始埋点用 `user_context.tenant_id`，中间表用顶层 `tenant_id`。
- 组件查询、指标计算、成员/部门分组和字段枚举均经过同一租户限制；前端传来的可编辑筛选不能删除或放宽它。
- 已有 tenant_id 的记录严格按字段隔离；无字段旧记录仅在 §4.3 的受限兼容分支使用服务器确认的归属条件，不能直接用当前成员集合代替历史归属。父租户资源可见性不自动授予子租户统计读取权。
- 沿用已有看板可见权、DSH 管理接口访问规则和已验证的管理租户上下文；本期不建设部门经理角色或新部门级统计授权体系。部门只是已有授权租户内的分析筛选。
- 若某旧入口暂不能注入租户条件，先禁止其访问新统计数据集，不能以菜单/看板 visible 代替数据隔离。

Token 和提交 count 可复用标准聚合；两种时长仍需受控专用计算，不能仅配置 is_virtual=true。若接入通用看板指标，适配器调用同一时长服务并携带服务端租户范围，不另写一套公式或绕过权限。数据生产和查询都留在 BiSheng。

## 9. 验证范围与实施边界

正式设计和任务中应覆盖：

| 验证点 | 预期 |
| --- | --- |
| 默认 tenant 字段 | 新增字段覆盖同步/异步埋点、线程/Celery、缓存和 BaseRecord，服务端身份覆盖客户端伪造值 |
| 老数据 | 缺字段可读，原始与中间索引回填，包含离职/禁用用户；过渡查询只放行缺 tenant 且归属确认的旧记录，不能串入显式属于其他租户的数据；回填前后按租户/日期/指标对账，歧义单列 |
| 查询隔离 | 同租户汇总/桶/分组/枚举一致受限，旧组件入口也不能跨租户；保留既有看板可见权 |
| 主动轮数 | 新消息/附件成功接收计一轮，发送失败或服务端拒绝不计，后续执行失败仍计；同 ID 重报去重，多模型/子 Agent/重试不加轮数；不做强持久化故障恢复验收 |
| Token | 缓存 400/600/200 样例、未知字段、失败/取消有用量、多模型合计；不重复计 model_invoke |
| 时长 | 主子/同成员多 root/不同成员、等待、跨日小时、缺边界；相对不大于绝对 |
| T+1 同步 | 既有任务注册调度、正常分页 bulk、指定日期补跑、数据截止日期；不验跨表原子发布 |
| 双端兼容 | V1.4.0 企业插件边界、Desktop 与 Headless Web、旧客户端仅有 Token 时不伪造新增指标 |

若只改埋点 schema/ES mapping，不新增 SQL 表迁移；若正式 design 涉及既有 SQL 查询适配，仍遵守 MySQL/DM8 与租户上下文规范。架构法律引用 [constitution.md](../../constitution.md)。

## 10. Demo v16 对接与核对

Demo 文件为用户提供的离线 HTML，SHA-256：
`47038a81fa0101c32f765a08c80b8bbed9c864ed2deb6bdb85f8f1d1492d69fd`。
此前仅静态解析源码和样例，未执行 HTML 脚本或页面交互。

| Demo 能力 | 本期处理 |
| --- | --- |
| Token/主动轮数/绝对与相对时长、每日趋势、上期变化 | 支持保留指标，按 T+1 数据截止日展示 |
| 模型构成、未命中输入/命中缓存/输出 | 支持，字段映射 I-R / R / O |
| 部门/成员 × 日或单日 24 小时热力图 | 支持，runtime = relative_active_seconds / 60 |
| DIRECT/SUBTREE 行、多选父子比较、完整范围排序 | 支持，重叠选中范围去重 |
| 零用量成员、人均 | 复用当前目录；人均分母口径仍是 Discovery 建议项 |
| 使用人数/总人数、调整后/无效/待判断轮数 | 已排除，轮数使用 raw |
| 自动任务 Token 占比 | 按用户修正排除，不新增来源分类 |
| 业务岗位、AI 内容主题和人工复核页面 | 不因 Demo 模拟文案新增采集；数据接口交付不包含整套页面迁移 |

字段映射：`tokens=total_tokens`、`input=I-R`、`cache=R`、`output=O`、`rounds=active_submission_count`、`absolute/relative` 从秒换算显示单位。不能使用旧 message_count、完成轮数或 sessionStats.llmMs/toolMs 冒充新指标。

默认销售中心含下级、2026-11-11 至 2026-11-18 的 Demo 静态样例复算：
Token 8,240,137；三分 5,850,509 / 906,429 / 1,483,199；raw 571 轮；绝对 385,560 秒、相对 277,320 秒。该结果只是样例算法核对，不是实现或客户环境验收。

## 11. 评审与当前阶段

此前 [独立评审](../../../features/v3.1.0-alpha2/001-client-usage-telemetry/architecture-critique.md) 针对修订前 `f8bb1d054c` 的方案：

- B1 的 ACK 前持久保证：按用户修正取消该要求，采用服务端成功接收后普通埋点；同时纠正“现成日志已保证持久”的原表述。
- S2 的强一致发布：按用户修正取消新投影/PIT/跨表一致性机制，沿用 T+1 同步。
- S1 的查询入口：保留必需的租户隔离改动，沿用已有访问权限，不扩展部门授权体系。

本轮是需求范围及技术输入修订，不是重新评审通过，也不是 Discovery/spec/design 已获阶段确认。正式实现、E2E、功能及部署验收仍未开始。
