# 昆联工作流联调复测（2026-12-07）

代码已提交并推送到 `feat/v3.0.0/118-kunlian-integration`，实现提交为 `e8f9a11544e6b593ddb76dc74c26000a24c0cf12`，已用 `git ls-remote` 核实远端。新增 Redis 适配器默认关闭，本轮没有部署或启用。

## 复测结果

本轮公网探测来自本地工作站；因 104 的既有 SSH 凭据被服务器拒绝，不能把本轮结果写成实际后端出站验证。

| 检查 | 结果 | 范围 |
|---|---|---|
| OIDC discovery / JWKS | 200，PASS | 发行方、公钥基本结构 |
| 工作流健康 / 能力发现 | 200，PASS | 固定版本、原操作查询能力声明 |
| 工作流原操作 / 会话无票据查询 | 401，PASS | 未授权请求拒绝 |
| 原生用户目录无 Key | 400，PASS | 保留原认证拒绝语义 |
| 专用 Redis mTLS + 账号 PING | PASS | 严格 CA、主机名和客户端证书校验 |
| 本应用入站消费组 | XPENDING 0 | 没有读取或消费业务消息 |
| 跨应用 / 反方向读取 | NOPERM，PASS | 应用及方向 ACL |
| 身份域 Redis `/platform` | 401 | 相比 12 月 4 日的 404 有变化；仍需独立目录凭据，不能据此确认完整接口已可用 |
| 回调域 Redis `/platform` | 404 | 此域仍未提供该查询入口 |
| 104 SSH | BLOCKED | 原有 root 凭据被拒绝；没有修改服务器配置或数据 |
| 原始有效签名 snapshots 重投 | NOT_RUN | 需要 104 已有签名配置及原 Outbox；第三方修复结果尚未验证 |
| 真实委托工作流调用 | NOT_RUN | 尚无登记的 `workflow_execution` 票据 |

原测试工作流为 `adf7417245304f7e839be985a7cd7a90`、版本 `23`；原事件为 `workflow-sync-a26b50da36204517b012b425ae5f6eef`。恢复访问后应沿用原事件和原正文，重新生成时间戳及 HMAC，再核对持久收件和昆联实际目录落地。同次工作流调用继续使用原逻辑调用键，不能靠改号重发绕过未知结果。

机器可读证据：[公网预检](./evidence/kunlian-workflow-20261207/public-preflight.json)、[联调状态](./evidence/kunlian-workflow-20261207/integration-status.json)。真实 Redis 收发、业务授权投影及统一执行凭证本轮均未验收。

## 本地回归

恢复独立工作区后重跑同组 281 项：**280 passed / 1 failed**；67 项新增适配器测试全部通过。唯一失败仍为已在原基线复现的 `SkillPermissionAdapter._loader`；54 个 Python 文件 Ruff 和架构检查通过。详见 [本地验证](./evidence/kunlian-redis-v1-20261207/local-validation.json)。
