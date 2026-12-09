# 昆联工作流 Redis v1 适配器

代码默认关闭。2026-12-09 已在 104 为指定工作流 `7d51e7f9c84f4a2aac5decc77ff74456` 切换 managed，完成真实身份/目录 APPLIED、F048 授权和撤权验证；统一执行凭证及实际运行仍未验收，保持 `execution_enabled=false`。当前结果与具体阻塞见 [真实联调记录](../reviews/kunlian-redis-v1-integration-20261209.md)。

## 本次可启用的范围

只服务 `bisheng-workflow`，采用现有本地租户和用户的显式映射。身份、成员、角色与状态写入独立协议投影，作为当前准入的额外限制；不自动创建账号或复制外部管理员角色。未登记映射挂起，未登记的角色权限码拒绝。现有 Owner 仍负责本地账户、菜单与必要所有权。

首版目录只为可证明的线性文本表单流程声明 `READ_ONLY / USER / NONE`：输出只能包含固定文本或本次表单文本，不允许工具、代码、模型、知识、文件、创建者资料或自定义变量引用。运行前再核验冻结图。`EDIT`、`AGENT`、`SCOPED` 均未开放，分别按契约返回 `UNSUPPORTED_PERMISSION`、`EXECUTION_MODE_UNSUPPORTED`、`INVALID_DATA_SCOPE`。普通工作流原入口在适配器关闭时保持原合同。

纳管范围内的权限要同时满足协议事实与 F048。`DISTRIBUTE` 仅表示昆联分发资格，不能写本地授权。已登记的本地 `projection_user_id` 执行受信昆联决定，必须是仍有效、非全局超级管理员且确实拥有该工作流 F048 授权管理权的账号。真实操作者保存在 Inbox 和冻结计划中；F048 台账记录本地执行者。执行流程始终使用业务认证核实的真人，不能使用投影账号代替。

同一租户、用户、工作流保持一个稳定 grant_id。第二个标识占用同一边界会冲突并停止连接准入。适配器只撤销自己持有的 F048 assignee；遇到已有普通 DIRECT 来源要求先对账，创建者受保护来源保留。模型实际动作不得超出登记动作。未知投影结果查询原 F048 操作，只有 FINALIZED 才发送 APPLIED。

## 配置和进程

从 [配置示例](./redis-v1.example.yaml) 合并 `sso_sync.kunlian.redis_v1` 到现有配置，保留原有 OIDC/Workspace/Owner 配置。示例租户、用户、流程和模型均须替换；不包含可用凭据。专用 Redis DB0 使用应用独立 ACL、CA、客户端证书/私钥，服务器证书和主机名都必须验证，密码只接受 env 引用。不能使用内部任务 Redis。

新增表为 `kl_v1_*`，由现有模型发现和 `create_all(checkfirst=True)` 创建；按本版本正常升级数据库。无旧表结构或历史数据迁移。API 和所有执行 Worker 必须使用同一新版本，API、Worker 和独立 F048 业务装配都安装准入约束和目录生产者。

Beat 在开启后每 5 秒调度 `kunlian.redis_v1.tick` 到默认队列，控制租户头为 1。每次读取 COUNT50 / BLOCK2000；进程启动生成稳定消费名称，不按每次 tick 新建消费者。每 30 秒开始 XAUTOCLAIM 扫描，60000ms 空闲阈值、COUNT50，游标持久化，未扫完继续下一批。消费组由运维预建，从 0-0 开始；程序没有建组、删组、裁剪或删除消息权限。

## 影子验证和实写切换

1. 先使用独立测试租户、已有映射和 `e2e-kunlian-v1-` 流程。`enabled=true, mode=shadow` 只更新隔离协议投影；业务回执为 RECEIVED，不发送真实目录或授权生效，不写本地身份和 F048。
2. 核对真实租户/用户映射、角色码、工作流固定版本和模型动作。为本地授权执行账号登记最小必要的 F048 权限，并确认已有授权来源的归属。
3. 排空旧身份同步和在途执行，所有实例升级后冻结旧目录写入，再显式设置 `legacy_identity_writes_frozen=true, mode=managed`。配置检查不能代替实际停旧实例。代码同时停止旧 HTTP 目录任务、阻止直接 run_sync；纳管资源的旧 HTTP snapshots 任务标为 REDIS_MANAGED，不再发送。
4. 模式或登记改变会重新请求 IDENTITY 快照并生成 CATALOG 快照。身份整份提交、对方确认目录快照 APPLIED、连续 checkpoint 在 120 秒内，才允许新授权/调用。允许对端时钟最多超前 5 秒，超前更多仍拒绝，历史水位不能借此刷新。挂起的映射使用原事件重试。影子结果不能当作正式基线。
5. 最后验收额外执行凭证，才设置 `execution_enabled=true`。门户和直达 API、运行准入、节点边界与结果交付都受当前授权约束；缺号、隔离消息、未生效新修订、成员停用或水位过期均关闭受影响准入，未知影响范围关闭连接。

首版固定纳管版本不支持原生编辑。变更定义或版本时先按对账程序停止派发并调整登记，再发布目录和新的授权修订；不能用旧修订跨版本运行。`enabled=false` 只停止传输：只要 mode 仍为 managed，已登记范围继续拒绝准入，旧 HTTP 写源也不会自动恢复。离开 managed 或删除登记属于显式解除纳管，必须先核对/撤销原授权、排空在途操作并确认两侧来源。

角色码集合必须与 role_bindings 的登记集合完全一致才提供准入。减少权限码或停用角色都会重新阻断引用该角色的成员；未知码拒绝，不借本地管理员角色补足。

## 统一执行凭证

入口仍为 `POST /api/v2/workflow/invoke`。保留原生业务 `Authorization`，额外携带 `X-Kunlian-Execution-Token`。本次 v1 请求正文只接受 `workflow_id`、`workflow_version_id`、`input` 三项，版本固定，input 为字符串字典；操作取登记的 operation_id。Idempotency-Key 如提供，必须等于内省返回的 call_id。

内省为 `/oidc/introspect` 的 confidential client Basic + token 表单，原生 OAuth JSON；普通 token 或 inactive 响应不能替代 integration_execution。核对 issuer、单一 audience、120 秒以内生命周期、发送方证书、真人、资源/版本/操作、grant 修订、范围、审批和请求摘要。签名摘要对象为 `{resource_type,resource_id,version_id,operation_id,arguments}`，arguments 等于 input。字符串子集的转义、UTF-16 属性排序及拒绝无效 Unicode 对照 [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html#section-3.2.3) 实现，不支持数值参数的隐式转换。

managed 模式的原生入站票据 audience 取 native_audience，缺省使用本工作流 OIDC client_id，与出站调用昆联 Agent 的 resource_audience 分开；额外执行票据使用独立登记的 execution_audience。不可把出站 Agent 的受众当作毕昇入站受众。

call_id 的永久唯一性记录独立于现有按用户分区的运行键，摘要还固定本地用户绑定、主体、授权、目标和范围。运行使用连接稳定命名空间；重试关联原 session，不重复启动。结果保留至少 30 天；过期后仍保留调用墓碑，不能换键猜测重跑。现有原生查询/取消凭据查询原操作或会话；额外 INVOKE 头不能被用作查询/取消用途。

### 受控网关证明

业务网关必须实际完成 mTLS 验证，再生成内部证明。此证明是毕昇内部适配约定，不是让外部调用者自行填写的凭据。没有网关证明生产端时保持 execution_enabled=false；该部署依赖尚未实测。

网关清除外部同名证明头，验证客户端证书并计算其 DER 的 SHA256 base64url 无 padding 指纹。用独立、至少 32 字节的内部秘密生成 HMAC-SHA256 小写十六进制值，签名 UTF-8 内容为以下五行，以单个 LF 连接、末尾无换行：

```text
<10位Unix秒>
<大写HTTP方法>
<原始URL路径，若有查询串则附?查询串>
<X-Kunlian-Execution-Token的UTF-8字节SHA256小写十六进制>
<实际已验证客户端证书的x5t#S256指纹>
```

网关分别传递 `X-Kunlian-Peer-Timestamp`、`X-Kunlian-Peer-Thumbprint`、`X-Kunlian-Peer-Signature`。毕昇校验直连来源在 gateway_networks 中、30 秒时间窗口、唯一头和签名，再与内省 cnf、发送方登记交叉验证。不要让任意 X-Forwarded-For 改写这条内部入口的直连来源；部署时禁用该入口的 proxy-headers 重写或保留真实传输来源。普通客户端证书转发头不能替代该证明。

## 恢复、保留和观察

SQL 入箱提交后才 XACK；数据库故障不确认。Outbox 的序号、对象变化和固定原文字节在同一 SQL 事务提交。一次有限时 XADD 跨越 SQL 流锁，发送结果未知则重发原事件。首次失败后最多六次自动重试，退避 2/5/15/30/60/300 秒并附 0–20% 抖动；预算耗尽保留 FAILED，出箱不能跨过失败序号继续发送。

对端 checkpoint 不确认超过两个周期，按原日志每批最多 100 条重发。水位单调且不超过已分配上界；重放旧 checkpoint 不刷新新鲜度。processing.result 按 result_revision 合并，旧回执不能覆盖新结果。

当前代码不自动删除 Inbox、Outbox、调用唯一性或删除/撤销墓碑，满足至少 30 天及未结业务保留要求。新增清理策略必须另行覆盖最长重放窗口。隔离消息保留全体字节摘要、至多 64KiB 的原始样本，未知序号不推进水位。不要直接清除 conflicted 或跳过序号；先用发送日志补原事件，无法恢复的历史须双方重新建立获准基线，不能借一次 checkpoint 恢复授权。

运维在已初始化应用上下文中，通过 `RedisIntegrationRepository.state()` 观察 allocated/received/highest_received、peer_received、peer_checkpoint_at、conflicted；通过原事件号核对 `kl_v1_inbox` / `kl_v1_outbox` / F048 操作。不要打印 raw、plan、凭证或业务返回值。`retry_failed(direction, event_id)` 仅重排原 FAILED 记录，保留原文/计划，不清除隔离屏障。

## 还未验证

2026-12-09 已在 104 验证真实专用 Redis 消费/发布、身份及目录基线、SQL 持久状态在进程重建后保留，以及单工作流授权/撤权的 OpenFGA FINALIZED。未验收项仍包括 DM8、多副本锁与故障、目录专用 Key、统一凭证签发、HTTP mTLS 网关证明及 managed 实际执行/结果恢复，须继续按 [QA 用例](../../features/v3.0.0/134-kunlian-redis-v1/test-cases.md) 验收。平台工具记录 TOOL_NOT_DISPATCHED 时，即使 run succeeded，也不能计作业务 E2E 通过。
