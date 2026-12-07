# 昆联工作流联调复测（2026-12-07）

代码已推送到 `feat/v3.0.0/118-kunlian-integration`，实现提交为 `e8f9a11544e6b593ddb76dc74c26000a24c0cf12`。新增 Redis 适配器默认关闭，104 实际后端尚无该模块，本轮没有部署或启用。

## 前台账号与正式执行（最新）

公网前台 `/tenant/login` 已验证可访问，目标租户入口为 `/tenant/t/ec422b55dc3944b59420a5f29d32f49c`，已看到「登录 毕昇-Workflow」。原根路径 `/t/...` 的 404 不再作为当前联调阻塞。

用户确认租户管理员与所提供平台管理员使用同一密码后，`bisheng-workflow-tenant` 已通过正式租户登录接口认证，随后刷新会话确认 TENANT 域及租户管理员角色。没有重置或升级现有管理员账号。

已使用该租户管理员创建短期邀请，通过匿名注册正式创建测试统一账号 `kunlian-e2e-20261207@example.invalid`，加入「毕昇-Workflow」租户；邀请注册后已撤销。统一账号 ID 为 `085d98a1-e30e-48b6-8346-ed07161561d3`，租户成员／身份 ID 为 `43214aea-afb9-4cde-b662-12fb06704811`。已从公网前台输入该测试账号凭据登录，进入工作台，再从用户菜单切换到开发中心，页面与租户身份均已确认。

测试成员保留默认 MEMBER 角色，另有自定义角色「工作流联调20261207」，仅包含 `tenant.entry.studio`、`tenant.studio.menu.assets.workflows`、`asset.read`。当前工作流列表为空；源工作流仍为原管理员私有资源。前台源码明确“在线测试”入口要求 `workflow.create` 及资源管理资格，测试面板实际提交还要求 `tenant.agent.debug` 和可用模型；当前未为测试成员增加这些开发动作或工作流编辑授权。

尝试用现有租户管理员、其既有权限发起正式工作流在线测试准备，返回 **403 / PERMISSION_DENIED**：

```http
POST http://ai-gateway.comlansh.com:30001/tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests
Content-Type: application/json
Idempotency-Key: e2e-kunlian-admin-workflow-test-20261207-01
```

```json
{"model":"model-166f91d8-575b-4e08-aabe-2ab3fccd0f0b","model_source":"platform"}
```

`request_id=c9e1d5b0baaa7d7af42395193e255d09`。同一管理员读取工作流列表、目标资源授权及模型列表均为 200；会话已有 `workflow.create` 和 `tenant.agent.debug`。目标条目显示 ONLINE、当前版本 24、can_manage_access=true，且模型来自该租户实际可用列表。请求未返回测试 ID 或正式工作流会话，不能把此结果解释为运行引擎失败；需对方按请求标识核对测试准备的服务端权限判断。

额外申请给新测试账号增加 `workflow.create`、仅对指定工作流授予编辑权限时，自动审批因缺少这两项具体权限的明确授权而拒绝，未执行该变更，已向用户请求范围确认。若继续走 Agent 测试面板，还需先确认实际所需的 `tenant.agent.debug`，不能以已申请的两项代替完整授权。原先误在 PLATFORM 域创建的同名测试员工仍无平台角色或权限，不能与已创建的租户统一账号混淆。

版本 24 保持上线；当前完成了真实账号开通与前台登录，直接引擎回显通过，第三方正式调用和结果返回仍未完成。

证据：[账号与前台核查](./evidence/kunlian-workflow-20261207/frontend-account-onboarding.json)。

## 上线与实际引擎执行

用户随后授权上线 `7d51e7f9c84f4a2aac5decc77ff74456` 并继续实际执行。发现原版本 22 为无节点、无连线的空定义；原空白版本保留，在同一工作流下通过正常管理服务创建并上线 **24 / e2e-echo-20261207**。当前工作流状态为 2，当前版本 24。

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
