# Design：客户端提交事件增加正文、附件标记及明细读取

**版本**：D1，2026-12-03，已经用户“确认”批准，两仓代码及开发验证完成；实际结果与环境限制见 [validation](./validation.md)。
**需求**：[spec S2](./spec.md)、[需求基线](./requirements.md)。S1 已确认；S2 按用户“事件还没发版，不考虑兼容”的明确修正更新。
**约束**：[版本契约](../release-contract.md)、[constitution](../../../docs/constitution.md) C1–C8；流程遵循 [SDD Guide](../../../docs/SDD-Guide.md)。tasks 和 QA 用例在设计确认后生成。

## 1. 目标与非目标

在现有 `dsh_user_submission` 事件上直接增加 `query_text`、`has_attachment` 两个字段，与原 `submission_id` 一起采集上报。服务端继续写入原始埋点，现有 T+1 任务把两个字段带入活动明细表，新增接口按授权租户读取用户主动提交明细。

事件尚未发布，直接修改两仓契约，不增加正文能力协商、协议降级或新增字段历史兼容；不涉及模型审计。保留既有历史缺 tenant 默认 1 的统计规则。不增加新统计表、生产任务、Gateway 逻辑、持久采集队列、投影版本或强一致快照。

## 2. 本功能关键约束

- 观察 Harness `0.2.2-rc.5` 公开 `agent/inbox/inserted`；当前锁文件及已有安装中的公开类型一致，用户输入在该位置仍有 `text`、`file`、`image` 结构。
- 新字段只属于用户主动提交事件，不能进入执行跨度或采集检查点。总体采集仍使用现有 `usage_telemetry.version=1` 和后端 `client_usage_telemetry.enabled`，不新增正文专用开关。
- 一次提交仍以租户、用户、事件类型及原提交 ID 去重；正文、附件、同步时间不进入去重键。排队、失败、取消、后续模型调用均不改变已接受提交。
- 原上报上限保持每批 32 条 / 256 KiB，队列 256 条 / 512 KiB、60 秒 TTL、原网络重试次数不变；增加正文后必须同时按实际 JSON 字节选取批次。
- 正文 UTF-8 上限 64 KiB；采集端单个提交事件 JSON 上限 128 KiB。超限或提取失败时 `query_text=null`，保留同一提交和可确定的附件布尔值；不截断后伪装成完整原文，不影响业务发送。服务端直接验证正文上限和原 256 KiB 批次上限。
- 明细只查询已结束的上海统计日期；单次请求范围最多 31 天、每页 1–100 条（默认 50），完整 JSON 响应最多 2 MiB。上述是本接口边界，不改变原指标接口预算。

## 3. 方案对比与选定

### 决策 1：直接给原事件加两个字段

- **备选**：另发正文事件并关联、另建正文表；原提交事件携带两个新字段。
- **选定**：原事件携带正文及布尔附件标记，两仓同时修改严格 DTO。
- **原因**：接受输入时已有用户原文、附件结构和稳定提交 ID，单条上报即可关联；用户已明确这是尚未发布的埋点，不需要旧端兼容。无需额外来源、关联或内容状态事件。
- **重新考虑条件**：未来明确需要附件内容、独立内容保留期或新的业务数据来源。

### 决策 2：只取本次输入，正文完整或明确未取得

- **备选**：拼接会话上下文、读取文件、静默截断；只投影当前输入的文本块。
- **选定**：按内容块先后连接 `text` 的原字符串，分隔符为空字符串，不 trim、不补换行；只扫描 `file/image` 类型判断附件，不读取附件字节/名称。
- **原因**：当前客户端模型适配器的文本拼接也是 `join('')`；擅加分隔符或 trim 会改变用户实际文本。正文 `null` 表示未采到完整文本，`""` 表示已知没有文本，纯附件提交为 `""/true`。
- **重新考虑条件**：公开输入格式改变，或产品明确要求另一种多段文本表示。

### 决策 3：复用原始埋点与活动中间表

- **备选**：新内容生产链路、新表及持续消费；扩展现有字段和 T+1 转换。
- **选定**：原始 `base_telemetry_events` 及 `mid_dsh_client_activity_dtl_v1` 追加两个字段，继续使用 `sync_client_activity` 和原有租户/日期 bulk 替换。
- **原因**：与现有提交身份、接受日期和组织口径一致；满足用户“沿用其他开源中间表生产逻辑”的要求，不引入一致性协议。
- **重新考虑条件**：用户明确提出实时、独立内容生命周期或数据量超过现有 T+1 生产能力。

### 决策 4：明细独立读取，原聚合只读原字段

- **备选**：从原聚合响应夹带正文；新增固定明细入口。
- **选定**：新增提交明细查询服务，仅该入口输出正文；原聚合仓储显式排除 `query_text`，不在旧看板数据集登记正文维度/枚举。
- **原因**：原接口返回统计分组，正文不是指标。原仓储当前读取完整 `_source`，若不排除正文，原百万文档计算会无意义地加载大文本；权限和字段输出也应有明确边界。
- **重新考虑条件**：未来提出正文检索或专门内容分析，另行定义需求。

### 决策 5：普通稳定分页，租户及权限每页重验

- **备选**：深 offset、快照分页、独立签名凭证；复用已有上下文游标及 ES `search_after`。
- **选定**：按 `event_time_ms,doc_key` 升序，游标复用 `common.cursor`，绑定可信租户、读取人及固定筛选。每次请求重新认证、授权并加入租户过滤。
- **原因**：同毫秒多条提交需要唯一 tie-breaker；游标只指定当前授权范围中的读取位置，不是访问凭证，不需要另建签名密钥或会话系统。T+1 不保证补跑期间快照，补跑日期重新从首屏读取并按原提交身份去重。
- **重新考虑条件**：业务明确要求跨补跑不变快照或永久变更消费，当前不实施。

## 4. 当前实现

**核查基线**：毕昇 `017c8976c053a2cad10c6a6709fccae1f932a0e3`，客户端 `e2141da3245032affd99897edd75e05932d98fdd`；这两个提交仅合入 S1 文档。D1 确认后，已实现双字段采集/DTO、T+1 扩展与明细服务/API；代码分别本地提交为 `bb43f906db` 和 `35d32366`。自动验证及已有门禁问题见 validation，下面手动环境清单仍待执行。

### 4.1 主链路

```mermaid
flowchart LR
  A[运行端接受本次用户输入] --> B[dsh_user_submission 加 query_text / has_attachment]
  B --> C[原 POST telemetry/events]
  C --> D[认证身份注入 tenant / user]
  D --> E[base_telemetry_events]
  E --> F[原 T+1 sync_client_activity]
  F --> G[mid_dsh_client_activity_dtl_v1]
  G --> H[授权提交明细接口]
```

1. **已有**：`usage-harness.js` 在接受钩子过滤新用户输入、内部消息及技术重试，优先取 `rpcId`，否则取 `message.id`，记录接受时间及会话。
2. **本次实现**：同一监听器在异步解析主会话前，立即取得本次 `query_text` 和 `has_attachment`；与原提交对象一起发布，沿用连接代际检查。
3. **已有 + 扩展**：`usage-telemetry.js` 保留普通内存队列与重试，只扩展两个字段及按实际字节组批；Desktop broker 和 Headless 仍走既有认证传输，无正文能力发现或旧端降级。
4. **已有 + 扩展**：`UserSubmissionEventData` 接收两个必带字段；服务端从 principal 注入 tenant/user，原存储 ID 不变；ES `create` 重复冲突仍忽略，不改成按正文覆盖。
5. **已有 + 扩展**：`ClientUsageRawRepository` 解开事件名前缀，`sync_client_activity` 把两个字段写到同一提交记录；`capture` 行和其他两张表不增加正文。
6. **本次实现**：新明细服务经现有管理读取资格校验，读取活动表中 `record_kind=submission`；不查询当前有效成员名单来筛除离职或禁用用户。

### 4.2 事件及表字段

| 位置 | 字段 | 类型与含义 |
| --- | --- | --- |
| `dsh_user_submission` | `query_text` | 必带 `string / null`；字符串是本次完整文本，纯附件为 `""`；无法完整采到为 null |
| `dsh_user_submission` | `has_attachment` | 必带严格 boolean；file/image 内容块或当前输入中的规范 @文件引用任一存在即 true，普通文本为 false |
| 原事件 | `submission_id / agent_session_id / root_session_id / accepted_at_ms` | 沿用原字段、身份及时间口径，不另造 ID |
| 原始 ES `event_data` | `dsh_user_submission_query_text` | `text,index:false`；只保存于 `_source`，不建正文搜索索引 |
| 原始 ES `event_data` | `dsh_user_submission_has_attachment` | `boolean` |
| 活动中间表 | `query_text / has_attachment` | 同上；`query_text` 不索引；原 `doc_key/event_time_ms/stat_date/tenant_id/user_id/org_basis` 保持 |

DTO 继续 `extra=forbid`，`has_attachment` 不接受字符串或数字转换；`query_text` 验证 UTF-8 与字节大小。`schema_version/capture_version/batch.version` 仍为未发布的 v1，旧字段组合不作兼容要求。其他两类事件带这两个字段仍拒绝。

原始 ES 与活动表在原有初始化/更新 mapping 处追加字段，不能依赖首次动态推断建正文索引。无需 SQL DDL、Alembic、历史数据扫描或用户租户映射。

### 4.3 客户端提取和大小控制

- 在现有 `usage-harness.js` 内增加局部文本/附件提取函数，公开方法签名及声明保持；新增事件字段声明在 `usage-telemetry.d.ts` 同步。不引入 SDK 私有方法、底座修改或新依赖。
- 将本次输入的 text 块按原顺序连接，再按当前 Desktop 文件引用语法移除 `@path` / `@"path with spaces"`，并把附件标记设为 true；不读文件、不改变业务消息。连接后识别可覆盖跨 text 块的引用，同时避免将分块的邮件地址误识别为文件。规范 `@[label](dsh-session:...)` 会话引用、邮件以及未使用 @文件语法的普通路径仍作为正文。
- 引用之外的空格、换行和标点保留，不 trim 混合正文；只有文件引用及空白时正文为 `""`。剩余正文超过 64 KiB UTF-8 或无法完整取得时为 null，附件标记仍保留；不可识别内容记无正文的诊断计数。接受点只能得到规范化后的输入，文件引用两侧的空白不反推为用户或编辑器所加。
- 会话引用使用顺序扫描，已知无效闭合边界前的候选不重复扫描尾部；完整会话 token 一次跳过。这样保留允许嵌套 `[`、转义 `]` 及引号的会话标题，也避免未闭合 `@[` 重复输入造成正则回溯拖慢发送；不增加跨消息缓存。
- 结果连同原事件序列化后若超过 128 KiB，将正文置 null，附件标记保留。JSON 转义的字节开销同样计入；不只用字符串长度判断。
- flush 按队列顺序选择到期事件，逐条累计 `{version:1,events:[...]}` 的实际 JSON 字节及分隔符，满足 32 条且不超过 256 KiB。未选事件保留原 ID、等待下一批；网络重试不改变提交身份或正文。
- 不增加本地落盘、重新补发业务消息或另一套队列。账号/租户/连接切换沿用现有 generation/epoch 隔离，旧异步事件不能归属新账号。

### 4.4 T+1 与原看板

- `sync_client_activity` 直接复制本事件的两个必带字段，原 ID 和按接受时点的日期不变；不做旧版本字段补齐、正文反推或分离内容任务。
- 活动原始读取批大小由当前 1000 调整为 100，限于含提交正文的 activity 扫描，减少一次批量装载的文本内存；跨度扫描保留原大小。
- `UsageAnalyticsRepository.fetch` 显式排除 `query_text`，原指标 reducer 和看板适配器维持固定统计字段及原计算。现有数据集静态维度、指标和枚举不登记正文。
- 新明细仓储使用字段白名单；每条返回记录再次核对实际 tenant。历史缺/null tenant 只在请求租户 1 下视为 1，显式其他或非法值不得回落，沿用 `TelemetryReadScope` 和 mapping 校验。

### 4.5 模块职责

| 位置 | 当前职责 | 边界 |
| --- | --- | --- |
| 客户端 `usage-harness.js/.d.ts` | 当前接受输入投影为两个字段 | 不读取附件或会话历史 |
| 客户端 `usage-telemetry.js/.d.ts` | 新字段严格校验、字节组批 | 不做新旧端降级或落盘 |
| `common/schemas/telemetry/client_usage.py` | 提交 DTO 的两个必带字段 | 不依赖 domain/api |
| `common/services/telemetry/telemetry_service.py` | 原始 mapping、原统计接收 | 不建立正文关联系统 |
| `telemetry/domain/{repositories,services,mid_table}/client_usage*` | 原 T+1 活动记录增加两个字段 | 不另建表、任务或投影 |
| `telemetry_search/domain/schemas/submission_details.py`（新增） | 请求、明细行、分页响应 DTO | 不允许用户传 tenant 或 ES DSL |
| `telemetry_search/domain/repositories/submission_details.py`（新增） | 固定索引、租户过滤及 ES 分页 | 不进行权限推断、目录过滤或业务写入 |
| `telemetry_search/domain/services/submission_details.py`（新增） | 条件、游标、字段输出及响应预算 | 不直接访问 ORM，不把游标当权限 |
| `telemetry_search/application/submission_details.py`（新增） | 组装仓储、原同步说明读取与服务 | 只导出已授权调用入口 |
| `dsh/api/endpoints/usage_analytics.py` | 共用现有管理授权，新增明细 handler | 不从请求或游标决定租户 |

## 5. 已知坑与处理位置

| 事实 | 不处理的后果 | 处理位置 |
| --- | --- | --- |
| Desktop 非图片文件在输入阶段即成为 @文件引用文本，图片和 Web 上传则保留结构化内容块；并非所有附件在接受点都是 file/image | TXT 被记为 has_attachment=false，文件路径混入 Query | `usage-harness.js` 在接受点同时处理规范 @文件引用与 file/image；只改采集字段提取，不读模型投影或附件内容 |
| 用跨整段文本的会话引用正则处理重复未闭合 @\[，64 KiB 本机诊断同步耗时约 947ms | 非关键采集拖慢用户发送 | 同文件顺序扫描并复用无效闭合边界；同一诊断约 2.75ms，仅为本机测量而非 SLA；覆盖带引号/嵌套括号标题和后续文件 |
| 当前文本适配器 `textContent` 使用 `join('')` | 用 trim 或另加换行会改写原文 | 同一提取函数使用原顺序、空分隔符 |
| 32 条 64 KiB 正文约 2 MiB，远超当前 256 KiB 批次 | 保留 slice(0,32) 会使整批失败 | `usage-telemetry.js` 同时按事件数和实际 JSON 字节组批 |
| 64 KiB 控制字符转义后正文 JSON 可超过 384 KiB | 只限制 UTF-8 字节仍可能单条超限 | 单事件 JSON 预算；超限正文置 null，原文不截断 |
| 原聚合读取完整 `_source` | 原看板计算无谓装载大文本 | `UsageAnalyticsRepository.fetch` 排除正文 |
| 同毫秒可有多次用户提交 | 只按时间翻页会漏记录 | 新仓储按 `event_time_ms,doc_key` 排序 |
| `SyncResultsRepository` 是普通同步说明，不是强一致账本 | 当作版本屏障会改变原 T+1 机制 | 新服务只说明已知同步状态，补跑后按日期重读 |
| 原事件 ID 是 create-only 的首次写入身份 | 重复统计或用正文变更另造 ID | 保留原 storage_id/doc_key，重复冲突不覆盖 |
| 首屏精确 total 与请求大小可以确定应返回的 hits 数量 | 部分短页可能误报已结束并跳过提交 | 仓储首屏检查 `len(hits)==min(total,limit+1)`；后续页仍检查分片、排序及来源 |
| 首次 T+1 之前活动索引可能不存在 | 将 queued 接收误当成已完成空日 | 明细返回依赖不可用；已有事实但普通同步说明缺失时返回 unknown |
| 基线请求范围产物未登记 F001 接收/聚合两个路由 | 仅手工加本次路由会继续与真实应用不符 | 用原生成器一次生成，登记 F001 两路由和 F002 新路由 |
| Desktop main 动态导入外置企业 contract，字段解析不内联在 main bundle | 仅搜索 main 的字段名会误报缺失，也可能忽略旧 node_modules 包 | 核对真实 resolve 属于本工作树，并用其 contract 及 Web 分发 contract 验证新版 DTO |

## 6. 对外契约与依赖

### 6.1 采集入口（原路由扩展）

`POST /api/v1/dsh/telemetry/events`，原 Desktop bearer、批次和 queued 响应不变。例如：

```json
{"version":1,"events":[{"event_type":"dsh_user_submission","submission_id":"submit-1","agent_session_id":"session-1","root_session_id":"session-1","accepted_at_ms":1796256000000,"query_text":"帮我整理这份会议纪要","has_attachment":true}]}
```

新字段缺失或类型错误返回现有 17020/HTTP 400；上报体超限使用 17021/HTTP 413；总体开关关闭仍为 17025/HTTP 503。不增加错误编码、正文能力字段或新的采集路由。

### 6.2 提交明细查询

`POST /api/v1/dsh/usage-analytics/submissions/query`，`RequestScope.TENANT`，沿用现有使用分析管理读取资格及完整数据范围。PR #2871 将页面及固定统计入口收口为系统管理员，明细共用同一个 helper，租管及普通成员均拒绝；数据范围收窄仍先于管理员判断。新服务另外取得已认证的读取人 ID，用于游标上下文。浏览器调用该 POST 与聚合 POST 一同走现有管理上下文确认，不由 body 或游标决定租户。

| 请求字段 | 限制 |
| --- | --- |
| `start_at/end_at` | 带时区 ISO 时间，毫秒精度，左闭右开，范围大于 0 且最多 31 天，end 不晚于上海当天零点 |
| `user_ids` | 可选，最多 1000 个正整数；仅在已授权租户内筛选 |
| `submission_id` | 可选，沿用提交 ID 约束；不能据此绕过租户过滤 |
| `limit` | 默认 50，1–100 |
| `cursor` | 可选，最长 4096 字符；固定同一范围、筛选和页大小 |

请求不接受 `tenant_id`、任意索引、任意字段或 ES DSL。无需新增部门筛选，返回记录中已有部门信息与 `org_basis` 即可。

成功使用现有 `resp_200`，data 继承 `PageData[SubmissionDetail]`：

- `data/total`：明细数组及同条件精确总数，ES `track_total_hits=true`，检查 total 的 relation 为 eq。
- 行字段白名单：`submission_id,tenant_id,user_id,user_name,accepted_at_ms,accepted_at,agent_session_id,root_session_id,query_text,has_attachment,user_department_infos,org_basis,stat_date,processed_at_ms`。`accepted_at` 为带 `+08:00` 的时间；接受毫秒取活动表 `event_time_ms`，不取处理时间。
- `has_more/next_cursor`：当前固定范围的分页；2 MiB 响应预算可能令本页少于 limit，下一页从最后实际返回记录继续，不能越过未返回行。
- `start_at/end_at/timezone` 和 `sync`：说明本次范围及已有活动表同步结果，不新增同步记录。成功响应的 sync 为 success/unknown，并附已知截止日/更新时间；已知 failed 返回 503，unknown 不作为空日已完成证据。

游标复用 `common.cursor.encode_cursor/decode_cursor`。context 为版本标识、可信 tenant、读取人和规范化筛选的摘要；key 为 `[issued_at_ms,event_time_ms,doc_key]`，ES 只使用后两项。有效期 24 小时，续页保留原 issued_at；验证结构、时间范围、64 个十六进制字符的 doc_key、上下文和有效期。游标未签名且不承担授权，每页认证、管理资格、数据范围及实际 tenant 校验独立执行；不会因可自行构造定位值而授予任何额外数据权限。

参数/游标错误使用现有 17023/HTTP 400，越权使用 17022/403，预算超限使用 17024/422，ES 缺索引、超时、分片失败、不完整页或已知同步失败使用 17025/503。依赖失败不伪装成空页。普通同步说明缺失时可返回现有事实并明确 `sync=unknown`，调用方不得将其当作已完成日期推进；不因说明缺失建立新的强一致读取屏障。

日期已同步且分页数据不变时保证不漏页；历史补跑期间不保证快照，调用方从该日第一页重读，按 `(tenant_id,user_id,submission_id)` 去重。本接口不维护独立消费水位或持续变更日志。

### 6.3 内部接口、依赖与发布

- 新应用入口：`query_submission_details(scope, reader_user_id, query)`；由已授权 handler 调用。仓储 `page` 只接受可信 scope、固定 DTO 和已验证排序位置，禁止把请求 cursor 直接拼成 DSL。
- 依赖原 `TelemetryReadScope`、ES mapping 检查、`get_sync_results`、普通 T+1 任务、`common.cursor` 及 `PageData`；它们变更时需复测字段、分页、失败和租户规则。不增加系统二进制、SQL 表、密钥或第三方库。
- 使用原 statistics ES 存原始事件、原业务 ES 存中间表、原 Redis 保存可缺失的同步说明；不新增节点本地共享文件。
- 新路由加入时运行现有 `scripts/export_request_scopes.py` 更新 `src/frontend/packages/api-client/src/requestScopeRoutes.json` 并验证注册表；这属于接口范围声明，不新增 Web 页面。
- 事件未发布，客户端与服务端作为同一变更交付。两个新字段缺失的旧事件形态不在支持范围，生产不做新字段历史回填；既有 tenant 读兼容规则继续保留。

## 7. 测试与可观测

以下为设计后的验证计划，当前尚未执行新版功能测试：

- 客户端在既有 `test/enterprise-usage-harness.test.mjs` 验证纯文本、原空白/换行、多段、纯图片、纯文件、混合输入、内部消息/重试及跨账号迟到回调；在 `enterprise-usage-telemetry` 和 `enterprise-usage-transport` 验证两个必带字段、null 异常、64/128/256 KiB 边界、批次重试和两形态 bearer 归属。
- 后端在 `test/telemetry/` 扩展 DTO、原始 mapping、T+1 转换和重复/跨租户 ID；在 `test/telemetry_search/` 验证明细过滤、同毫秒跨页、游标误用/过期、响应预算、已知失败和未知同步说明；原聚合与看板回归必须验证不读取/返回 Query。
- `test/dsh/` 覆盖真实 router 的认证、租管/普通成员/受限凭证、合法跨租户上下文、非法 tenant 参数、错误及 no-store 响应。按项目 `/e2e-test` 完成 API 端到端验收，再执行合入前审查。
- 实现后手动链路：准备租户 1 与租户 2 的测试管理员及普通用户；用新客户端发送带文件文本、纯附件、同文再次提交；运行原活动表日期同步；使用平台管理员凭证查询该日明细，比较原提交 ID、正文、附件、两个租户以及首末页。再查原看板主动轮数和 Token/时长，确认含义不变。
- 测试环境的现有同步任务名为 `bisheng.worker.telemetry.client_usage.sync_client_activity`，参数为 `tenant_id/start_date/end_date`，必须限定测试租户和已结束日期。实现后可设置测试环境的 `BISHENG_BASE_URL`、`BISHENG_ADMIN_TOKEN`，按下例读首屏（日期替换为刚才同步的测试日期），然后携带返回 cursor 翻页；此命令尚未执行：

```bash
curl --fail-with-body "$BISHENG_BASE_URL/api/v1/dsh/usage-analytics/submissions/query" \
  -H "Authorization: Bearer $BISHENG_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"start_at":"2026-12-02T00:00:00+08:00","end_at":"2026-12-03T00:00:00+08:00","limit":2}'
```

- 客户端按仓库要求运行 `npm run verify:boundary`、相关企业测试、`npm run typecheck`、`npm run build`、`npm run web:pack` 及要求的完整回归；后端按影响运行上述模块测试、Ruff、arch-guard、路由注册表检查。实际运行环境与中间件验收边界单独记录，不把基线探针写成新版测试通过。
- 诊断仅记录提交采集失败类型、丢弃/超限计数、同步及读取状态；不打印正文、附件信息对象、请求体或凭证。DshRoute 已统一返回 no-store；新 handler 继续使用有限 JSON 读取及静态错误，不回显校验输入。

## 8. 本期保留的限制

仍为普通尽力而为的埋点，断网、队列溢出、TTL 到期或进程退出可能丢记录；接受确认不是持久落盘保证。文本超过采集预算为 null，不进行内容截断或另外存大文本。T+1 日期补跑由现有方式执行，调用方管理日期重读；不新增自动补偿、全历史消费或快照。

设计已确认，已生成八列 QA 参考和 tasks。两仓实现和开发自动验证已完成，功能复核未发现未修复的高优先级缺陷；完整客户端回归及全仓边界的既有阻断仍保留。QA 用例由测试工程师执行，实际环境及交付边界见 validation。

## 修订历史

| 日期 | 改动 | 触发原因 |
| --- | --- | --- |
| 2026-12-03 | 修正 Desktop TXT 已在输入阶段序列化为 @文件引用的假设；采集字段提取去除文件引用并标记附件，保留其他正文及空白，补真实 Harness 与真机复测 | 109 U07/U09 暴露同一客户端代码缺陷 |
| 2026-12-03 | D1 初稿：原提交事件两个字段、原始及 T+1 活动表扩展、授权固定分页明细；未实现 | S1 确认及用户明确“事件未发布，不考虑兼容” |
| 2026-12-03 | 用户确认 D1；完成 QA 参考、任务拆解，开始双仓实现和行为测试 | 用户“确认” |
| 2026-12-03 | 实现原事件双字段、严格 DTO、原 T+1 扩展及租户明细 API；补齐真实路由范围产物和首屏短页检查，明确同步失败响应 | 已确认 D1 的实现及逐层、跨仓行为验证；无新增兼容或生产机制 |
| 2026-12-03 | 两仓源码本地提交、后端 387/5、客户端专项 67 通过，Desktop/Web 构建及分发核验完成；记录客户端 2 项基线 UI 失败和全仓边界既有漂移 | SDD 开发收尾；QA、真实中间件、Windows 和部署验收不冒充已通过 |
| 2026-12-03 | 随 PR #2871 使用分析看板整合，两个固定读取接口共用系统管理员资格；保留 F002 正文、附件、T+1 和逐页 scope/权限校验，补浏览器明细 POST 管理上下文及对应负例 | 同一端点文件并行修改产生冲突；按 PR 权限定义整合，未新增兼容或采集机制 |
