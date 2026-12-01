# F088 千问办公免登换票：设计

状态：已实现，待评审。更新：2026-12-01。依据：[spec.md](./spec.md)。

## 1. 流程

```mermaid
sequenceDiagram
    participant Q as 千问办公
    participant C as 调用方<br/>(内嵌页 / 套件脚本)
    participant Z as 知源 换票接口
    participant S as 企业统一认证<br/>userinfo
    Q->>C: SSO 访问令牌<br/>(auth.getToken / QWENWORK_SSO_TOKEN)
    C->>Z: POST /api/v1/open-api/qwenwork/exchange<br/>Authorization: Bearer <SSO 令牌>
    Z->>S: GET userinfo（同一把令牌）
    S-->>Z: {账号号: ..., 工号: ...}<br/>（候选字段都取一遍）
    Z->>Z: source + external_id 精确匹配<br/>不开户、不改部门
    Z-->>C: grant=pat：只读令牌（qwenwork 位）<br/>grant=session：网页会话
```

身份只来自统一认证对令牌的应答。调用方不传员工号；即使传了也不会被读取（请求体 `extra="forbid"`，只认 `grant`）。

## 2. 为什么不复用已有入口

| 候选 | 不用的原因 |
|---|---|
| `/internal/sso/login-sync` | 由统一认证网关以 HMAC 调用，**会更新账号与部门**：缺省主部门会把员工挪回根租户。换票只需"认人"，不应改组织数据。 |
| `/me/mcp-token` | 依赖浏览器里的知源登录 Cookie。免登场景下调用方没有知源会话。 |
| 服务账号代签 | 要让持有服务账号密钥的组件代任意员工签令牌，权限过大；本方案把"谁是谁"交给统一认证判断。 |

## 3. 配置

`open_api.qwenwork_sso`（`core/config/open_platform.py`），默认关闭：

| 字段 | 默认 | 说明 |
|---|---|---|
| `enabled` | false | 总开关 |
| `userinfo_url` | 空 | 统一认证 userinfo 地址，带 Bearer 调用 |
| `user_id_field` | `sub` | 员工号在应答 JSON 里的点分路径；可写多个候选（逗号分隔），按顺序尝试；候选中命中「有有效租户归属的账号」的那一个才生效，多个都命中则拒绝（不猜）；每个候选都须是组织同步写入过的 `external_id` |
| `user_source` | `wecom` | 匹配 `user.source`；默认值即平台 SSO 同步写入的值（`DEFAULT_SSO_SYNC_SOURCE`），与网关组织同步写入的一致；置空则不按来源过滤（多条命中时拒绝，不猜） |
| `timeout_seconds` | 5 | userinfo 超时 |
| `cache_seconds` | 60 | userinfo 应答缓存，键为令牌 SHA-256 |
| `pat_ttl_hours` | 12 | 只读令牌有效期上限，另受租户设置约束 |
| `allow_session` | false | 是否允许 `grant=session`；默认关，开启网页免登是显式决定 |
| `session_ttl_minutes` | 120 | 网页会话有效期，不超过平台 JWT 有效期 |

## 4. 错误码

| 码 | HTTP | 含义 | 调用方处置 |
|---|---|---|---|
| 26060 | 403 | 未开启（或不允许会话） | 改走连接器授权 |
| 26061 | 401 | 统一认证不认这把令牌 | 提示员工重新登录千问 |
| 26062 | 403 | 知源没有对应的有效账号 | 联系管理员，不重试 |
| 26063 | 503 | 统一认证不可用或应答不合约定 | 稍后重试；运维核对 `user_id_field` |

26050 已被 `feat/cofco-pat-only` 占用，因此从 26060 起编。

## 5. 令牌与会话

- **只读令牌**：`PersonalTokenService.issue(purpose="qwenwork", max_ttl=...)`。`max_ttl` 只能缩短不能延长租户设置的有效期。重复换票只作废 `qwenwork` 位的旧令牌（F087 的分位机制）。
- **会话**：复用 `LoginUser.create_access_token`，放行判断与密码登录一致（`_reject_login_if_user_has_no_usable_access`、租户状态）；不调用 `UserTenantSyncService.sync_user`，因为它有改租户归属的副作用。租户取员工当前有效的 `user_tenant`。

## 6. 前端落地页

`/qwenwork/sso`（client，放在 `AuthLayout` 之外，否则会先被跳到登录页）。逻辑在 `pages/QwenworkSso/qwenworkSignIn.ts`，页面只负责展示：

1. `window.qwBridge` 不存在 → 提示"需要在千问办公里打开"，不尝试其他方式；
2. `auth.getToken` → `grant=session`（`credentials: include`，Cookie 由响应写入），本地登录标记同密码登录；
3. `app.getEnv` 读管理员在自定义链接上配置的变量：`ZHIYUAN_CONNECTOR_SYNC=off` 跳过连接器；`ZHIYUAN_CONNECTOR_NAME`（默认 `zhiyuan`）、`ZHIYUAN_MCP_URL`（默认本域名 `/api/v2/mcp`）、`ZHIYUAN_CONNECTOR_DISPLAY_NAME`；
4. `grant=pat` → `connector.saveConfig({servers: {<名字>: {type:"http", url, headers:{Authorization}}}})`（客户端源码 `validateCustomServers` 核实接受 `headers`）；连接器这一步失败不影响网页登录；
5. 按只读令牌剩余有效期的一半定时刷新（WebView 切走时只隐藏、不卸载）；
6. 跳转到 `redirect` 参数（只接受站内相对路径）或首页。

SSO 令牌不写日志、不进 URL、不存 localStorage（jsBridge 文档要求）。

## 7. 风险

| 风险 | 处置 |
|---|---|
| 统一认证令牌是签给千问的，知源拿来认人存在"借用令牌"问题 | 只用于 userinfo 认人，不转发给其他系统；中粮统一认证没有内省接口（design §10），只能确认令牌有效、属于谁，无法确认签给哪个客户端；控制手段是短时只读凭据、网页免登默认关、审计记来源 IP |
| 环境变量通道下模型能读到令牌 | 千问官方文档已提示该变量敏感；套件技能禁止读取或回显，令牌只由脚本使用 |
| userinfo 被频繁调用 | 60 秒缓存；套件脚本按令牌缓存换来的只读令牌 |
| `saveConfig` 写入的是成员自定义连接器，可能受千问「成员自行添加连接器」访问策略限制 | 中粮确认：成员自行添加仅用于测试，正式部署走千问专属市场，不受该策略限制；仍保留 `ZHIYUAN_CONNECTOR_SYNC=off` 兜底 |

## 8. 测试

- 后端 `test/open_api/test_qwenwork_exchange.py`：25 例，覆盖 AC-01 至 AC-09（userinfo 用 `httpx.MockTransport` 模拟）。
- client `pages/QwenworkSso/qwenworkSignIn.test.ts`：13 例，覆盖 AC-10。

## 9. 评审处置（codex，2026-12-01）

| 发现 | 处置 |
|---|---|
| 会话 24 小时、与 SSO 令牌有效期脱钩 | 会话改用 `session_ttl_minutes`（默认 120 分钟），落地页续期；`AuthJwt.create_access_token` 增加只能缩短的 `expires_in` |
| 默认允许签发网页会话 | `allow_session` 默认改为 false |
| 只读令牌路径不查租户状态 | 两种 grant 共用租户状态检查 |
| 连接器地址取自环境变量、未校验 | 必须与本页同源；连接器名只接受普通标识符并排除保留名 |
| 续期失败后不再重试 | 失败 5 分钟后重试 |
| 无节流 | 被拒令牌也缓存；按 IP 限流建议在接入层 nginx 配置（`limit_req`） |
| userinfo 允许 http | 只允许 https（本机回环除外） |
| 审计缺来源 IP 与标准登录记录 | 补 `ip_address`，会话另写 `user_login` 审计 |
| 跳转可被反斜杠绕过 | 拒绝含反斜杠的路径 |
| 租户取当前有效 `user_tenant` 而非重新计算 | 保留：`sync_user` 会改租户归属，换票不应有副作用；归属变化由组织同步与下一次密码登录处理 |
| 并发换票可能同时存在两把 | 保留：与 F087 的签发同属既有行为，单个员工的落地页与脚本不会并发换票 |
| 缓存期内被吊销的 SSO 令牌仍可换票 | 保留：窗口不超过 `cache_seconds`（默认 60 秒），换来的凭据短时只读 |
- `test_error_codes.py` 登记 26060 至 26063。

## 10. 中粮环境核实（2026-12-01）

在 105 验证环境（知源 + 网关 + 模拟 IAM）核实到的事实，改变了三处实现：

| 核实项 | 结果 | 影响 |
|---|---|---|
| 统一认证 userinfo 地址 | `…/esc-sso/oauth2.0/profile`（不是 `/userinfo`），认 `Authorization: Bearer`，也认 `?access_token=`；不认 `?accessToken=` | 实现用请求头带 Bearer，与中粮实测一致 |
| 统一认证能否校验令牌签给谁 | 没有内省接口（`/introspect` 为 404），也没有 OIDC discovery，应答里只有员工属性 | 无法核对受众，只能确认令牌有效、属于谁；风险靠短时只读凭据与审计控制（design §7） |
| 知源里中粮员工的 `user.source` | 平台 SSO 同步写的是 `wecom`（`DEFAULT_SSO_SYNC_SOURCE`），网关组织同步也写 `wecom`；105 库里没有 `source='sso'` 的行 | `user_source` 默认值由 `sso` 改为 `wecom`：默认值填错会让所有员工都换不到票 |
| 员工号的值域 | 统一认证 profile 里的账号号（如 `account_no`）与组织同步写入的 `userid` 不是同一个值域，两条同步各写各的 `external_id` | `user_id_field` 支持多个候选字段，按顺序尝试；候选命中的账号没有可用租户归属时继续试下一个，都不中才返回 26062；两个候选各自命中不同的可用账号时也拒绝——那等于在两个人之间做选择 |
