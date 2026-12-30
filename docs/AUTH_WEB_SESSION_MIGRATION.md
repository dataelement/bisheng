# Desktop / Work 网页会话统一到 auth

对应问题 #2854。平台认证（签名、会话状态、身份/租户、父引用及活动续期）统一由用户域 auth 管理；Desktop、Web、Token Exchange 和 MCP 消费相同的认证接缝。工具/知识等资源的业务权限继续由现有 PermissionService 与资源服务校验，auth 不新增业务权限旁路。

## 3.2.0-alpha4 升级与回退

关闭多点登录后，同一账号在同一登录租户下，网页、手机、桌面各保留一个主会话。独立网页登录跳过旧网页子会话。全部退出仍覆盖所有平台会话。先统一升级所有签发节点，再放开登录流量，避免旧节点撤销其他端。

原有 alpha4 控制台、工作台和共享 SDK 无需升级。先部署反向代理和新客户端。仅在受信 HTTPS 独立部署验证原版工作台路由、存储、导航、子资源以及托管应用隔离后，在后端配置文件的 `platform_auth.native_cookie_client_ids` 列表按需加入 `bisheng-mobile`、`bisheng-desktop`，统一重启服务。默认为空。新宿主用无 Cookie 的 Bearer 请求 `GET /api/v1/auth/session`，带 `X-Bisheng-Native-Cookie: 1`，核对返回的 `native_cookie_v1=true`、`client_id`、账号、租户及会话。

[直接复用路径](../features/v3.2.0-alpha4/002-native-session-reuse/design.md)中，客户端在加载工作台前写入本端 Access 的 HttpOnly Cookie 和 hint，负责到期前刷新、前台恢复和已打开页面同步。原版网页无需握手。Bearer 查询返回 `refresh_mode=native`，同一登录通过 Cookie 查询返回 `refresh_mode=host`，SID 不变，无需网页票据。普通浏览器保持 `cookie` 模式。原版网页按站点根目录请求认证接口，无法保证根路径时沿用兼容协议。鉴权异常不能触发降级。

回退时移除对应端，重启服务并重建受控视图。排空旧写入并清掉本端认证项后，才允许按协商结果恢复原桥接。不得用旧版全端互踢逻辑接管签发。

## 兼容协议 · 已采用平台网页票据的客户端

1. 宿主用有效平台 Bearer 调用 `POST /api/v1/auth/web-session`，响应 `data` 包含一次性 `ticket`、`consume_url`、60 秒票据期限以及子会话 `session_id`。原生父会话必须属于 bisheng-desktop 或 bisheng-mobile。
2. 宿主只请求同源 `/api/v1/auth/web-session/consume?ticket=...`，使用 manual redirect。服务端原子消费票据，设置 `platform_access_<session_id>` HttpOnly Cookie 和非秘密的 `platform_session_hint=<session_id>`，303 返回 `/workspace`。票据不作为 Cookie 或 Access Token 使用，不发送至第三方，不跟随任意重定向。
3. WebView 安装这一组 Cookie 后加载工作台；宿主 MCP/知识请求携带相同 Cookie 组合。也可直接使用有效平台 Bearer 调用业务服务，其校验仍经过 auth。不要混用不同身份的 Bearer/Cookie。
4. 每个 MCP tools/call 在业务工具执行前经统一 auth Activity 检查父子会话和续期，之后再执行工具权限校验。父会话撤销后子会话不可继续调用。账号/企业切换与取消时丢弃旧异步返回及旧 Cookie，不将票据、Token 交给模型或 renderer。

## 兼容与废弃

| 旧入口 | 状态 | 替代 |
| --- | --- | --- |
| POST /api/v1/dsh/web-session | deprecated；兼容旧 DSH 和有效平台 Desktop 凭据，保留既有响应结构 | POST /api/v1/auth/web-session + GET consume |
| POST /api/v1/dsh/token（及 /api 兼容别名） | deprecated；旧票据交接暂保留，新平台刷新应迁移 | POST /api/v1/auth/refresh |
| POST /api/v1/dsh/logout（及 /api 兼容别名） | deprecated；保留旧凭据注销 | POST /api/v1/auth/logout |
| POST /api/v1/user/login | deprecated；保留旧登录适配 | POST /api/v1/auth/login |
| POST /api/v1/user/logout | deprecated；保留旧注销适配 | POST /api/v1/auth/logout |

上述废弃接口通过 OpenAPI `deprecated=true` 标识；DSH 兼容接口额外返回 RFC 9745 `Deprecation` 日期响应头（2026-12-02 07:00 UTC）。没有声明删除日期。Desktop 浏览器授权/PKCE/identity_ticket 发起与回调仍是现有有效协议，本次不将它误标为已有完整替代。业务 MCP 路由保持原路径，它是工具业务入口，不承载新的凭据签发。

兼容期内，旧客户端可继续以旧 DSH 或有效平台 Desktop Token 创建短期网页 Cookie，已签发 Cookie 也继续验证；若关联平台 Token，验证和活动复核复用统一 auth，不再拿平台会话 ID 查旧 DSH 表。保留 c8fff9a 的设备续期、撤销及准入层回归覆盖，以及独立的 presence 路径修复。新客户端直接使用新协议，不在失败时回退旧接口。

## 交付边界

可以先发布兼容服务端，再分批升级 bisheng-work 企业插件；旧客户端继续使用原桥接，具备复用条件的客户端直接使用本端 Access。只修改服务端不会让已安装 Desktop 自动切换请求协议。未安装、未部署的源码变更不能作为 issue 的真实环境验收；最终应观察真实 MCP 搜索结果及来源链接，并复核注销、撤销、票据重放和身份不匹配拒绝。
