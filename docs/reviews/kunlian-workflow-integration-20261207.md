# 昆联工作流联调复测（2026-12-07）

代码已推送到 `feat/v3.0.0/118-kunlian-integration`，实现提交为 `e8f9a11544e6b593ddb76dc74c26000a24c0cf12`。新增 Redis 适配器默认关闭，104 实际后端尚无该模块，本轮没有部署或启用。

## 当前结果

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
