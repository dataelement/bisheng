# 三端独立登录与端内凭证复用设计

## 1. 目标与非目标

网页 A、手机 B、桌面 C 分别登录，各端只持有本端会话。新宿主用同一 Access 同时服务原生请求和受控页面。保留浏览器会话、存量桥、登录授权和原有权限模型，排除跨端共享凭证和批量数据迁移。

## 2. 约束与宪法检查

交付基线为后端与两套 SPA e05ab42214、桌面 v1.8.0 2cd42368、手机 main 641ad477。只有 HTTPS、可信静态构建、可验证来源与隔离能力和服务端按端启用均满足时才直用。各签发节点必须先统一登录策略。

[项目宪法](../../../docs/constitution.md) C1–C8 适用。沿用 Service → Repository、双库关系字段与行锁，无持久层变更。以已验证登录租户为准，现有 PermissionService 与业务动作继续鉴权。复用现有错误、凭证存储和服务端共享状态。前端各用自己的 API 层，桥和日志只接收必要的非秘密元数据。

## 3. 决策

| 选择 | 依据和备选 | 重新考虑条件 |
| --- | --- | --- |
| 同一用户、登录租户和客户端类型互斥 | 旧 sessions(user_id) 也供全部注销使用。修改其含义会让全端退出漏撤。新增专用锁查询并区分子会话。 | 客户要求按设备或全账号限制时另定策略 |
| 原生持有刷新权 | 旧子会话退出只撤子登录，复用原生 Cookie 则会注销本端。已验证原生 Access 可调用 Work MCP，网页没有原生 Refresh，独立续期会被拒绝。 | 若内嵌页需要独立撤销，重新评估子会话 |
| 显式协商与空仓探测 | 旧 DSH 也可能带 SID，网页发布可落后于 API。按版本或令牌外观推测会误送凭证。 | 完成存量清点并停止旧版支持后再评估退场 |

## 4. 数据流与职责

1. 密码、SSO、桌面授权继续汇入 PlatformSessionService.issue。关闭多点时，用户行锁后查询相同 user_id、tenant_id、client_id 下 ACTIVE 且无 parent_session_id 的行，含 PENDING_WEB_BIND，按 SID 顺序加锁。撤销与新增主登录、首代 Refresh 同事务。事务失败回滚，提交后交付失败不恢复旧登录。刷新、消费与恢复不参与替换。
2. 原生登录或恢复后校验部署、账号、租户、客户端类型和 SID。业务用 Bearer。浏览器使用原有 cookie 模式及 CSRF，旧子页面仍为 host。新版由宿主向受控容器顺序写 host-only 的 platform_access_<sid>（HttpOnly）与 platform_session_hint。两者 Path=/、Secure、SameSite=Lax，期限不超过 Access。回读比对实际值。Refresh 永不进入页面。
3. 原生安全存储的同一登录同一代只轮换一次。丢包按既有宽限期处理，过期响应不能再轮换。不通用重放写请求、已发工具或流。按仓排队写与清，登录序号隔离迟到结果，切号先封闭视图。明确撤销清本端，短暂失败暂停恢复。关窗不注销，页面退出由宿主确认并定向注销。
4. 共享 SDK 管握手与身份请求，控制台 Zustand、工作台 Recoil 各管业务状态。Electron 主进程与 Flutter 分别管自己的窗口、凭据与刷新。正式与预览托管内容、外链不得继承受信仓，无法隔离时交独立浏览器。app-proxy 校验入口，双向过滤平台凭证，保留业务身份。对象转发清除平台凭据。

## 5. 易错点

- 旧手机子登录的 client_id 也是 bisheng-web，issue 须跳过，checked 继续核验父登录。全端注销仍用原查询。
- Cookie 不按端口隔离。宿主限制导航、子资源、弹窗与重定向，禁止给未知版本和非受信页面试写。刷新恢复同一 SID 与到期时间可对应不同 Access，宿主须逐字节核对。
- 平台 WS 在依赖执行前就要选对登录租户。http_middleware 与 auth 复用平台校验，保持匿名、开放接口、设备专用协议独立。

## 6. 对外契约与依赖

### 6.1 服务端协商

原生用无 Cookie 的 HTTP 客户端向 HTTPS 部署发送 `GET /api/v1/auth/session`，携带当前 Bearer 与 `X-Bisheng-Native-Cookie: 1`。服务端基于已验证的已绑定原生主会话和启用列表，附加 `data.native_cookie_v1=true` 与 `client_id`。手机核对 `bisheng-mobile`，桌面核对 `bisheng-desktop`。同时核对 `session_id`、`user.id`、`tenant.id` 及 `refresh_mode=native`。查询沿用原令牌及签发时的有效期，不额外签名。已知旧凭据、明确不支持或合法响应无该能力时保留旧路径。认证、网络或身份错误不触发回退。

### 6.2 受控文档握手

主文档入口使用非秘密的查询参数 `bsNativeCookie=1`。每个页面先等待，禁止在身份未确认前发业务请求。标记和构建标识仅用于选择流程，宿主还需核实 HTTPS 部署、受控路径、主框架和本次加载代次。

| 方向 | 消息与约束 |
| --- | --- |
| 页面 → 桌面 | `window.BishengNativeAuth.postMessage(JSON.stringify(msg))`。预加载脚本提供只读 `workspacePath`，网页核对主文档路径后为路由、请求、SSE 和 WS 保留反代前缀。 |
| 页面 → 手机 | 无桌面通道时，SDK 最多暂存 8 条消息。宿主核对当前 URL 后主动读取主框架 `window.__bsTakeNativeAuth()`，一次返回一条 JSON 字符串或空串。手机沿用只接受根 origin 的地址规则。 |
| 宿主 → 页面 | 触发 `bisheng:native-auth` CustomEvent，detail 为消息对象。宿主分配单调递增的正整数 seq。迟到事件无效。 |

1. 页面发送 `ready`，附带 `v=1` 与 `build=3.2.0-alpha4-native-v1`。宿主核实后才安装并回读 Cookie，发送 `sessionUpdated(seq)`。
2. 页面仅请求会话元数据，回传 `identityReady(seq)`。附加 `session_id`、`user_id`、`tenant_id` 三个字符串及 `refresh_mode=native`。宿主核对后发送 `sessionAccepted(seq)`，再开放业务。SDK 30 秒未完成则终止当前页面握手。
3. 页面可发送 `refreshRequired(seq)` 或 `logoutRequired(seq)`。轮换后重走步骤 2，取消退出时用原序号确认。宿主发送 `sessionInvalidated(seq)` 终止视图。任何消息均不携带凭证。

手机使用系统 WebView 存储，限已核实同域脚本、子资源、CSP 和端口隔离的专用部署，外链与协议页交系统浏览器。桌面受控页使用内存分区，托管与预览窗口使用无桥独立分区，按限定入口附加本端 Cookie。独立 Web 插件保留旧隔离代理，无短票时拒绝注入原生凭据。托管代理 HTTP 和 WS 均过滤认证项，预览按会话路由和复核。旧 DSH 登录必须验证 Redis 绑定与原授权，平台会话在线检查保持原权威来源。

### 6.3 兼容契约

原响应结构对旧请求不变。POST /auth/web-session 需显式 Bearer，消费保留 60 秒单次票、同源及 303。POST /dsh/web-session 保留 Redis 绑定、原错误信封与默认 300 秒上限。保留桌面 PKCE、旧 DSH 身份分派和已有 mobile_cutover_ready 策略。平台业务凭证冲突拒绝，专用接口保留原端限制。

依赖 MySQL/DM8 的用户行锁、Redis 旧桥、Electron session.cookies、Android CookieManager、WKHTTPCookieStore 及反向代理保留请求头。错误路由、共享非受信仓或旧签发节点都可破坏隔离。旧版不支持安全写入时沿用兼容协议。

## 7. 测试、交付和观察

在 src/backend 运行 uv run pytest test/platform_auth test/dsh。隔离库测事务、入口与拒绝路径，模拟宿主测 SDK，实际 HTTPS 部署以非默认租户普通账号打开 /workspace、手机、桌面，验证 T01–T12。双库并发、Redis、商业网关、SSO、真机需部署验证。只记模式、计数与脱敏原因。新路径换票数及登录跨端撤销数均应为零，同代并发只轮换一次。

上线先统一签发节点，部署代理和网页，再滚动升级原生端。platform_auth.native_cookie_client_ids 默认空，按端加入。回退先撤开关，在恢复或重建时停止旧请求、排空并清仓，再走兼容模式，最后回退网页。保留同端策略，不将签发流量送回旧节点。

## 8. 后续与修订

未清点发货版本前保留两个旧接口及存储。2026-12-29 初版，按已确认的三端登录改造方案 §2–9 整理，补足消息字段。
