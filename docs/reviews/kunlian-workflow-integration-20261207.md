# 昆联工作流联调复测（2026-12-07）

代码已推送到 `feat/v3.0.0/118-kunlian-integration`，实现提交为 `e8f9a11544e6b593ddb76dc74c26000a24c0cf12`。新增 Redis 适配器默认关闭，104 实际后端尚无该模块，本轮没有部署或启用。

## 平台 Agent 403 的后续定位（最新）

使用现有租户管理员和当前发布版本 25 复测，测试准备仍 **403 / PERMISSION_DENIED**，最新 request_id=`a362a1a40c40e22ae581f836ffe4511d`；同步调用定义仍 **409 / STATE_CONFLICT**，request_id=`02c19377ed4ae883389b00bb24236113`。管理员 ACTIVE / TENANT_ADMIN，相关开发、调试、使用和资产读取权限范围均为 TENANT_ALL，平台 can_manage_access=true。正文、路径与实际前端一致，可用模型及 CSRF 一致性已验证；整个 console 工作流/Agent 列表均可读取，改用管理 API 前缀发起 tests 则 404。

本轮在 104 后端做 40 秒只读 v2 HTTP 元数据追踪，在同一窗口顺序发起管理读取、同步定义及测试准备。实际只捕获到平台 GET versions / **200**，user_account=毕昇-WORKFLOW；毕昇审计 trace_id=`47b6f8e7127f458e8b0e32d97f3805d9` 与之对应。未观察到目标 schema、候选 invoke 或正式 workflow-runs 请求。追踪不保存凭据或原始报文，覆盖认证前入口，但只代表该容器与该窗口，不能排除平台配置了其他下游地址。

真实身份解析得到管理员用户 2 和测试 Owner 用户 23，visible/edit/use 均通过；正常 schema 应用服务对当前版本 25 成功。旧版本 22 的服务检查仍为 10571 / 409，平台同时保留初始 22 与当前 25，但没有观察到实际 schema 调用，不能把 tool 的 409 直接归因为传了 22。

现有证据将失败定位到**平台测试准备链路，尚未进入目标 104 的正式执行接口**；没有证据支持“再给毕昇 Owner 权限即可修复”或“回显引擎有故障”。平台内部具体门禁、资源绑定或执行配置仍需其后端日志/代码判定，用户暂无此访问方式。未返回 test_id、执行票据或 session_id，实际接口受理及结果查询继续为 **NOT_RUN**，没有扩大权限或部署代码。

对方可直接复现的请求与处理项见 [403 最小复现与交接](../deployment-kunlian/platform-agent-403-handoff-20261207.md)，机器证据见 [platform-agent-403-diagnosis.json](./evidence/kunlian-workflow-20261207/platform-agent-403-diagnosis.json)。

## Owner 授权后的真实界面运行（最新）

按用户要求，通过正常 F048 资源授权应用服务，由现有 Owner 用户 2 为测试用户 **23 / 租户 2** 增加仅工作流 `7d51e7f9c84f4a2aac5decc77ff74456` 的 **owner** 模型。授权行 `1641319359378507145`、resource_version=2、projection_state=CURRENT；原创建者用户 2 的受保护 Owner 授权保留。测试用户 visible / edit / use 检查均通过，没有提升为租户或平台管理员。该单工作流 Owner 授权按本轮要求保留。

测试账号已从第三方前台「开发中心 → 工作流 → Workflow管理」完成正常 OIDC SSO，毕昇页面显示真实测试账号，并能看到该工作流。首次打开编辑页发现此前构造的版本 24 缺少输入节点 `tab.options`，导致 NodeTabs 的 map 调用报错。这是联调图缺失界面元数据；通过正常创建版本和发布服务补齐 `tab.options` 及表单项 `options`，生成并上线 **25 / e2e-echo-ui-20261207**，版本 22、24 均保留，回显业务逻辑未改，未修改或部署项目实现。新定义见 [界面兼容回显图](../deployment-kunlian/fixtures/workflow-7d51-echo-ui-20261207.json)。

本轮通过测试用户的真实浏览器会话点击 **Run**，填写并提交表单，页面实际返回：

```text
输入 question: e2e-kunlian-20261207-7d51-smoke
输出: e2e-kunlian-20261207-ok: e2e-kunlian-20261207-7d51-smoke
```

输出与预期完全一致，界面显示 Run Success 及 This chat has ended，成功结果页面已保留。**平台 SSO → 毕昇 Owner 权限 → 界面试运行 → 结果显示链路 PASS**。这不是此前的运维脚本直接调用引擎；也没有经过候选 `/api/v2/workflow/invoke` 的 workflow_execution 票据受理。本次为原生 Workflow Preview，服务端查询未发现对应 ChatMessage 持久行，候选 RunRepository 仍无记录，不编造正式委托 session_id。

用新 Owner 用户 23 发布版本 25 的原始通知被第三方拒绝：403，request_id=`dbffb217b15a69ef9272bf02d28af0ec`，原 Outbox FAILED 事实保留。随后使用原登记所有者用户 2 的真实身份，通过正常服务发送一次新的当前状态同步，event_id=`workflow-sync-ba7c96334f6b495baecf45696bf0b549`，**202 / DELIVERED**，request_id=`a277f6bf89803f14bac98ca4ebddf121`。没有重写原失败事件的 actor 或正文。第三方查询已确认 ONLINE、current_version_id=25、refresh_pending=false。

另在 Native Owner、平台 workflow.create / tenant.agent.debug 和该条登记 edit 共享都生效后，使用测试账号真实会话再次发起 Agent 测试准备，仍返回 **403 / PERMISSION_DENIED**，request_id=`c04c10207794b9a1b077ece1d6bd0806`。此接口没有返回测试 ID 或候选执行会话。平台临时的两个开发动作及登记 edit 共享在复测后已撤回，均读回确认；毕昇单工作流 Owner 保留。平台 Agent 委托接口和 Redis v1 业务链路不能计为通过。

完整证据：[Owner、界面运行及版本同步](./evidence/kunlian-workflow-20261207/owner-ui-execution.json)。

## 此前账号与候选 HTTP 准备（Owner 授权前）

公网前台 `/tenant/login` 已验证可访问，目标租户入口为 `/tenant/t/ec422b55dc3944b59420a5f29d32f49c`，已看到「登录 毕昇-Workflow」。原根路径 `/t/...` 的 404 不再作为当前联调阻塞。

用户确认租户管理员与所提供平台管理员使用同一密码后，`bisheng-workflow-tenant` 已通过正式租户登录接口认证，随后刷新会话确认 TENANT 域及租户管理员角色。没有重置或升级现有管理员账号。

已使用该租户管理员创建短期邀请，通过匿名注册正式创建测试统一账号 `kunlian-e2e-20261207@example.invalid`，加入「毕昇-Workflow」租户；邀请注册后已撤销。统一账号 ID 为 `085d98a1-e30e-48b6-8346-ed07161561d3`，租户成员／身份 ID 为 `43214aea-afb9-4cde-b662-12fb06704811`。已从公网前台输入该测试账号凭据登录，进入工作台，再从用户菜单切换到开发中心，页面与租户身份均已确认。

用户明确授权后，已临时增加 `workflow.create`、`tenant.agent.debug`，并仅对本工作流增加测试成员的 edit 共享，三项写入及读回均成功。测试账号刷新前台后已看到「功能测试101」、已上线及版本 e2e-echo-20261207；但菜单只有「编辑登记信息」「更换图标」，没有「在线测试」。正式资源响应为 can_edit_access=true、can_manage_access=false，且隐藏了源 workflow_id、version_id 与 source_origin。可确认该共享只给到登记编辑资格，未给到在线测试所要求的资源管理资格。

用该测试成员的真实会话，确认其包含上述两个开发动作、可读取实际可用模型后，提交与当前前端一致的测试准备入参，仍返回 **403 / PERMISSION_DENIED**，request_id=`2541baec99e48ec09b73af773cb33bee`，调用键为 `e2e-kunlian-authorized-member-test-20261207-01`。未返回测试 ID、票据或工作流会话。

本轮联调结束已撤回这三项临时权限，两次撤回接口均为 200，读回确认 workflow.create、tenant.agent.debug 均不存在，工作流 visibility=private、grants=[]。测试成员保留默认 MEMBER 及原有的入口、工作流菜单、资产读取三项自定义角色权限；前台再次刷新后「新建工作流」禁用、列表为空。没有给测试账号授予平台管理员、租户管理员或资源所有者角色。

此前用现有租户管理员及其既有权限发起同一正式工作流在线测试准备，也返回 **403 / PERMISSION_DENIED**：

```http
POST http://ai-gateway.comlansh.com:30001/tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests
Content-Type: application/json
Idempotency-Key: e2e-kunlian-admin-workflow-test-20261207-01
```

```json
{"model":"model-166f91d8-575b-4e08-aabe-2ab3fccd0f0b","model_source":"platform"}
```

`request_id=c9e1d5b0baaa7d7af42395193e255d09`。同一管理员读取工作流列表、目标资源授权及模型列表均为 200；会话已有 `workflow.create` 和 `tenant.agent.debug`。目标条目显示 ONLINE、当前版本 24、can_manage_access=true，且模型来自该租户实际可用列表。请求未返回测试 ID 或正式工作流会话，不能把此结果解释为运行引擎失败；需对方按请求标识核对测试准备的服务端权限判断。

还使用现有租户管理员执行前台正常的「同步调用定义」动作：

```http
POST http://ai-gateway.comlansh.com:30001/tenant/api/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tool
Content-Type: application/json
Idempotency-Key: e2e-kunlian-7d51-tool-definition-20261207-01
```

```json
{}
```

返回 **409 / STATE_CONFLICT**，request_id=`c652b9983c7275141d6545e8e2d56892`，未返回工具或资源定义。该阶段需要对方核对当时版本 24 的调用定义状态及测试准备的服务端权限判断；当时仅增加登记编辑权限未解决拒绝，没有继续扩大账号权限。

104 的只读复核显示目标连接批次 7491 / 7491、PUBLISHED，检查时距完成约 125 秒，小于 600 秒有效期；新测试成员已映射为本地用户 23，admission=ACTIVE、projection=SUCCEEDED。真实工作流 Worker 就绪，版本 24 的正式运行记录仍为 0。日志中另有目录未就绪告警，但本次目标连接的批次和映射已核验，不据此直接归因为这两次平台接口拒绝，也不以日志缺少访问行断言请求未到达。

先前自动审批拒绝的权限变更，在本轮用户明确授权后已获准、执行并撤回，已无该项待确认。原先误在 PLATFORM 域创建的同名测试员工仍无平台角色或权限，不能与已创建的租户统一账号混淆。

该阶段版本 24 保持上线，完成了真实账号开通、前台登录和直接引擎回显，尚未完成实际界面运行。后续 Owner 授权及版本 25 的界面成功结果见本文最新章节。

证据：[账号与前台核查](./evidence/kunlian-workflow-20261207/frontend-account-onboarding.json)、[正式测试准备](./evidence/kunlian-workflow-20261207/formal-test-preparation.json)、[本轮授权、复测和撤回](./evidence/kunlian-workflow-20261207/authorized-test-and-revocation.json)。

## 历史：版本 24 上线与直接引擎执行

用户随后授权上线 `7d51e7f9c84f4a2aac5decc77ff74456` 并继续实际执行。发现原版本 22 为无节点、无连线的空定义；原空白版本保留，在同一工作流下通过正常管理服务创建并上线 **24 / e2e-echo-20261207**。该阶段工作流状态为 2、当前版本为 24。

已从 104 后端实际原生引擎运行该发布图，输入 `e2e-kunlian-20261207-7d51-smoke`，得到精确回显 `e2e-kunlian-20261207-ok: e2e-kunlian-20261207-7d51-smoke`。此为运维侧直接引擎探测，未经过昆联签票、HTTP 受理与正式运行会话；不能记为完整外部端到端通过。

正常上线通知已 **202 ACCEPTED / DELIVERED**，event_id=`workflow-sync-3ef9dc8c1e8e4da98ceda1abbedaabf9`，request_id=`74489ffe6135e0cb29498abd93841f5b`。真实 Worker 的运行任务及 workflow_celery 队列已核对就绪。

用户提供的平台账号已成功登录，身份为 platform 管理域。最初后台登记的内网入口不可达；后续用户提供 `/tenant/login` 后，正确的公网目标租户入口及测试账号登录均已验证。用户优先选择界面运行，由平台处理签票，无需手工交付票据；当前正式测试准备的 403 及测试账号权限限制见上文。正式请求、固定调用键、预期输出及交接资料见 [执行联调登记](../deployment-kunlian/kunlian-7d51-execution-handoff-20261207.md)。

证据：[上线和引擎结果](./evidence/kunlian-workflow-20261207/workflow-online-native-probe.json)、[平台与租户入口](./evidence/kunlian-workflow-20261207/platform-ticket-access.json)。没有修改平台账号权限或工作流服务连接。

## 替换工作流 ID 后的资料回调验证（上线前）

用户指定 `7d51e7f9c84f4a2aac5decc77ff74456` 后，已在 104 确认其属于同一内部租户 2 / 用户 2，名称「功能测试101」，当前版本为 `22 / v0`，状态为 **1（下线）**，此前没有本地 snapshots Outbox。先通过当前可信身份与 F048 `edit` 检查，再通过既有 SnapshotSyncService 发送当前真实资料；没有改动工作流定义、发布版本或上下线状态。

| 项目 | 结果 |
|---|---|
| 新逻辑事件 | `workflow-sync-6ba6de2e088f4a00bf9a461ac6bb160a` |
| 正文时间 | `2026-12-07T05:59:28Z` |
| 当前资料 | workflow_id=`7d51e7f9c84f4a2aac5decc77ff74456`，version=`22`，version_name=`v0`，status=1 |
| 正常 Outbox → Celery → 签名 HTTP 投递 | **202 ACCEPTED**，Outbox **DELIVERED**，attempts=1 |
| 首次响应 request_id | `e3feb185baf6589a37931e36bde5cb04` |
| 原事件、原正文重新签名重试 | **202 ACCEPTED**，`request_id=ad31a265d8e54e118276071e1dff41c1` |
| 再次对照原测试工作流 | 同一地址、同一 Key ID，原事件与原正文仍 **404**；`request_id=b8b54f866bb450ffcaadefc0d8f4f1f3` |

对照结果支持原测试 ID `adf7417245304f7e839be985a7cd7a90` 在第三方未登记、记录不完整或来源绑定未就绪的判断。它是毕昇侧新建的联调工作流，原发布事件虽已发送，但一直 FAILED / 404；不能说其资料已同步给对方。具体 404 分支仍由对方按请求标识核查。

本次已验证已知工作流的资料回调持久接收及同事件重试。202 表示接收方持久收件，目录展示最终刷新仍需对方核对；新工作流当前下线，未执行实际委托运行。详见 [新旧工作流对照证据](./evidence/kunlian-workflow-20261207/alternate-workflow-callback.json)。

## 原测试工作流及基础检查

104 初次 SSH 连接被拒绝；用户确认凭据未变后，使用显式 password 认证成功连接。下列带凭据检查来自 **192.168.106.104 实际后端**，不再受 SSH 阻塞。此前本地工作站的公网预检另行保留。

| 检查 | 当前结果 | 说明 |
|---|---|---|
| 原生 OIDC client_secret_basic 内省失效票据 | 200 / active=false，PASS | 验证已登记客户端认证及原生失效响应 |
| 应用用户目录 | 200，首批 20 条，PASS | 使用既有应用专用目录凭据及正式 SDK 解析 |
| 身份同步批次 | PUBLISHED，7404 / 7404 | 本次观察时请求及完成修订一致 |
| 专用 Redis mTLS / 账号 PING | PASS | CA、主机名和客户端证书校验均开启 |
| 本应用入站组 | XPENDING 0 | 未读取、认领或确认业务消息 |
| 跨应用 / 反方向 ACL | NOPERM，PASS | 从实际后端验证 |
| 专用测试工作流与当前身份 | PASS | 内部租户 2、用户 2，当前 F048 use 检查通过 |
| 固定发布版本 | PASS | 工作流在线，版本 23；仅 start / input / output / end 文本节点 |
| 原事件、原正文、有效签名 snapshots 回调 | **404，FAIL** | request_id `09fb05d82ddc23b95281841bbeaf8a3c`；第三方修复尚未验证通过 |
| 同一正文的无效签名反例 | 401 | request_id `6916989e0916926056aef81f0e34deb5` |
| 原 Outbox | FAILED，attempts=1 | 本轮使用原正文直接诊断，没有重置或改写持久失败事实 |
| 真实委托工作流执行 | NOT_RUN | 尚无昆联按真实运行意图签发的 workflow_execution 票据 |

## 提供对方排查的原始入参

调用地址：`POST http://ai-gateway.comlansh.com:30001/api/v1/integrations/bisheng-workflow/snapshots`。

请求头使用 `Content-Type: application/json`、`X-Request-ID: workflow-sync-a26b50da36204517b012b425ae5f6eef`、`X-Workflow-Key-Id: bisheng-workflow-test-20261117`，以及本次发送时新生成的 `X-Workflow-Timestamp` 和 `X-Workflow-Signature`。

```json
{
  "event_id": "workflow-sync-a26b50da36204517b012b425ae5f6eef",
  "workflow_id": "adf7417245304f7e839be985a7cd7a90",
  "actor_sub": "a190cff1-7ec7-4dd3-90c2-53f6a25deda7",
  "occurred_at": "2026-12-04T09:20:21Z",
  "current_version_id": "23",
  "current_version_name": "v0",
  "status": 2
}
```

实际发送的是无额外空白的 JSON，263 UTF-8 字节，SHA-256 为 `fc34df50f678161ffbae4ba4dca0bfcb99f80369151c8c55ba3dae7a67456534`。字段、类型、版本字段配对和状态值均通过现有文档校验。`occurred_at` 是原事件时间；十位 Unix 秒签名时间戳在重试时重新生成，不复用 12 月 4 日的签名。

签名按文档使用交付十六进制密钥解码后的 32 字节，对 `timestamp + "." + raw_body` 做 HMAC-SHA256 并编码为小写十六进制。记录不包含密钥、签名值或票据。401 / 404 的区别不能单独证明对方在具体哪个处理环节失败；需对方结合请求标识检查路由、来源/工作流登记及资料回查。

机器可读证据：[104 后端检查](./evidence/kunlian-workflow-20261207/server-104-retest.json)、[回调复测](./evidence/kunlian-workflow-20261207/callback-retest.json)、[请求参数](./evidence/kunlian-workflow-20261207/callback-request.json)、[当前联调状态](./evidence/kunlian-workflow-20261207/integration-status.json)。此前本地 [公网预检](./evidence/kunlian-workflow-20261207/public-preflight.json) 中，身份域 Redis 查询入口为 401、回调域为 404，均未完成带凭据业务验收。

## 验收边界

本地回归 **280 passed / 1 项既有基线失败**，67 项新增适配器测试通过，54 个 Python 文件 Ruff 和架构检查通过，见 [本地验证](./evidence/kunlian-redis-v1-20261207/local-validation.json)。本轮没有改动实现代码。

当前身份及 F048 use 检查、Redis 连接/ACL、资料回调和真实委托执行分别记录。没有消费共享 Redis 业务消息，新的授权投影、MySQL/DM8 多副本锁、网关证明和统一执行凭证尚未验收；不能将当前检查写成完整工作流端到端通过。
