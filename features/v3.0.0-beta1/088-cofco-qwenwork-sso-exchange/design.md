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
    Z->>Z: 按数据库的方式比较员工号<br/>（source 由 user_source 过滤）<br/>不开户、不改部门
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
| `user_id_field` | `sub` | 员工号在应答 JSON 里的点分路径；可写多个候选（逗号分隔），每个候选都要查；整个应答最终只能命中一个账号，命中多个则拒绝（不猜）；每个候选都须是组织同步写入过的 `external_id`；留空在启动时即报错，候选超过 8 个同样在启动时即报错 |
| `user_source` | `wecom` | 匹配 `user.source`；默认值即平台 SSO 同步写入的值（`DEFAULT_SSO_SYNC_SOURCE`），与网关组织同步写入的一致；置空则不按来源过滤（多条命中时拒绝，不猜） |
| `timeout_seconds` | 5 | userinfo 超时 |
| `cache_seconds` | 60 | userinfo 应答缓存，键为令牌 SHA-256 |
| `pat_ttl_hours` | 12 | 只读令牌有效期上限，另受租户设置约束 |
| `allow_session` | false | 是否允许 `grant=session`；默认关，开启网页免登是显式决定 |
| `session_ttl_minutes` | 120 | 网页会话有效期，不超过平台 JWT 有效期 |

员工号按数据库的比较方式比较，而且比较这件事交给数据库做：查询里对每个候选打一个 `CASE WHEN user.external_id = <候选>` 的标记，命中的行按标记归组，于是归组结果就是数据库自己的答案。中粮的知源库是达梦 DM8（MySQL 兼容模式），105 实测它**区分大小写、区分重音、忽略尾随空格**（design §10）；换成 MySQL 的 `utf8mb4_unicode_ci` 又是不区分大小写、忽略重音——各家规则不同，Python 里的哪一套都只是近似；若 Python 另立一套规则，两套规则不一致时，数据库认为相等的两行会被拆成两组，接口就会在两行里挑一行。归组只看 id 本身，不看 `source`——`source` 由 `user_source` 过滤。

## 4. 错误码

| 码 | 含义 | 调用方处置 |
|---|---|---|
| 26060 | 未开启（或不允许会话） | 改走连接器授权 |
| 26061 | 统一认证不认这把令牌 | 提示员工重新登录千问 |
| 26062 | 知源没有对应的有效账号（含账号没有有效租户归属） | 联系管理员，不重试 |
| 26063 | 统一认证不可用、应答不合约定，或应答指向多个账号 | 稍后重试；运维核对 `user_id_field` 与 `user_source`，以及组织同步写了几行 |

26063 有五种原因，拒绝的应答各自写明是哪一种：统一认证不可达、应答不可读、应答里取不到员工号、应答指向多个账号、答应的 HTTP 状态是错误（5xx）。其中「应答指向多个账号」是一类单独的错（`QwenworkSsoAmbiguousAccountError`），不靠消息文本认：改一次文案就会让这类拒绝悄悄不再进审计。

26062 有两种成因，调用方看到的都一样（同一个码、同一条消息），审计里分开记：「知源没有这个人」（`no_account`）与「账号在、但没有有效租户归属」（`no_active_tenant`）——两者的处置位置不同，前者查 `user_source` / `user_id_field`，后者查组织同步的租户绑定。

四个码都走 HTTP 200：换票接口挂在 `/api/v1` 下，平台 v1 的约定是业务码放在响应体的 `status_code` 里（`open_api/api/exception_handlers.py` 只给 `/api/v2` 真实 HTTP 状态）。落地页与套件脚本都读业务码，不受影响；代价是被拒的换票在 HTTP 状态上看不出来，所以另写审计 `open_api.qwenwork.exchange_refused`（业务码、原因、来源 IP，不含员工号与令牌），日志里另记命中的行数与员工号。这个接口的每个应答都带 `Cache-Control: no-store`：应答也是 HTTP 200，中间的一层缓存不该把它留下——包括不是本功能的拒绝（租户停用、只读令牌位关掉）与令牌不合约定这些走平台通用错误处理的路径，它们同样可能带凭据。

审计只记「关于账号的决定」：知源没有这个账号（26062）与应答指向多个账号（26063 的一种）写审计；统一认证不可用、应答不可读、取不到员工号（26063 的其余三种）与令牌不被认（26061）不写审计——服务不可用时每个调用方都会写一行，表里全是重复，运维看不出新东西（design §9 第四轮）。审计行带机器可读的原因码 `reason_code`（`no_account` / `no_active_tenant` / `ambiguous_account`）与业务码 `code`；三种原因各由错误的类型认出来，不认消息文本。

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
| 两条同步各写一行时，一名员工在库里是两行 | 换票按「应答只能命中一个账号」处理，命中两行即 26063；部署须保证一名员工一行（design §10） |
| 被拒的换票在 HTTP 状态上看不出来（平台 v1 约定回 200） | 拒绝另写审计 `open_api.qwenwork.exchange_refused`（业务码、原因、来源 IP），日志另记命中的行数与员工号；接入层若要按状态告警，得先按业务码解析 |
| 员工号按数据库的方式比较（中粮 DM8：区分大小写与重音、忽略尾随空格） | 比较交给数据库做：候选逐个在 `external_id` 列上打标记，命中的行按标记归组，数据库认为相等的两行不会被拆开；组内多于一行即拒绝。Python 不再另立一套比较规则 |
| 拒绝的审计行在运维审计页看不见（v2 动作默认不出现在列表里） | 两个动作已进白名单 `_UI_VISIBLE_V2_ACTIONS`，并加了模块筛选「开放平台」与三语文案；否则被拒的换票在页面上根本查不到 |
| 统一认证不可用时每次换票都写一行审计 | 只写「关于账号的决定」（26062、指向多个账号）；服务不可用不写审计，留在日志里 |
| 拒绝的审计行写在根租户，只有全局超管看得到 | 拒绝常常没有租户可写（这个人可能根本不在库里），猜一个租户会把记录给错的人看；代价是租户管理员看得到本租户员工的成功换票、看不到被拒的换票，拒绝由全局超管查（design §9 第五轮） |
| 审计行的模块筛选用 `LIKE 'open_api.%'`，`_` 是通配符 | 前缀里的 `_` 已转义（`LIKE ... ESCAPE '\'`），不会命中别的命名空间的动作 |
| 生产库（达梦 DM8）的比较语义在 CI 里跑不全——测试库是 SQLite，大小写敏感与 DM8 一致，但不忽略尾随空格 | 用例不替数据库定规则，只断言「以库里的答案为准」；另加一条用例钉住查询形状（每个候选一个 `CASE WHEN` 标记、比较留在列上）；DM8 上的比较语义与查询已在 105 只读实测（design §10） |
| DM8 区分大小写：统一认证给的员工号与组织同步写入的大小写不一致时，一个账号也匹配不上 | 员工看到 26062；收窄 `user_id_field` 时按库里实际写入的值逐字核对大小写（design §10） |
| 审计里的来源 IP 直接取 `X-Forwarded-For` | 该 IP 只作排查线索，不作控制手段；换票本身不依赖 IP |

## 8. 测试

- 后端 `test/open_api/test_qwenwork_exchange.py`：47 例，覆盖 AC-01 至 AC-09（userinfo 用 `httpx.MockTransport` 模拟）。用例挂在平台自己的异常处理器上，钉住的是部署真实会答的契约：HTTP 200 + 业务码。员工号比较的用例不问「大小写算不算相等」，而是从库里问出这次比较命中几行，再断言换票的结果与之一致——比较归数据库说了算；另有一条用例直接钉住查询的形状（每个候选一个标记、比较留在列上），防止以后把比较挪回 Python。
- 后端 `test/audit/test_audit_log_v2.py`：另加 2 例，钉住两个换票动作在运维审计页可见、模块筛选能按 `open_api.` 前缀过滤。
- platform `src/test/logActions.test.ts`：5 例，钉住动作列表、模块筛选与 i18n 键名。
- client `pages/QwenworkSso/qwenworkSignIn.test.ts`：13 例，覆盖 AC-10。
- 两个后端测试文件要分开跑：`test/open_api/test_qwenwork_exchange.py` 与 `test/audit/test_audit_log_v2.py` 放在同一个 pytest session 里，6 个审计用例会因共享库被前面的用例改过而失败（既有现象，`b509d5b757` 上同样复现，与本功能无关）。单跑各自全过；发布流程里分文件执行。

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

第二轮 codex（2026-12-01，同一分支 `afe155d938` 之后）指出的问题：

| 发现 | 处置 |
|---|---|
| 无有效租户归属的行被跳过后由下一个候选顶上，令牌会签给另一个人（严重） | 改为 fail-closed：先把各候选命中的账号计数，只有恰好一个时才检查它的租户归属；命中两个及以上一律 26063 |
| 两个候选各指向一个人时返回 26062，员工看到的是「没有账号」，运维无从判断（严重） | 歧义改用 26063（503），与「知源不认识这个人」区分开；日志写明是应答指向多个账号 |
| 两条同步各写一行时所有员工都换不到票，且错误信息误导（中） | 记录「应答指向多个账号」的日志；把「一名员工一行」写成部署前提（design §10） |
| 文档与代码不一致：仍写「按顺序尝试」「调用方挑一个」（中） | spec AC-03、design §3 与 §4、配置字段说明同步改成现在的口径 |
| `ruff` 导入顺序报错 I001，闸门过不去（中） | 修正导入顺序 |
| 缓存满时整份清空（低） | 改为先进先出淘汰一半，不再一次清空 |
| 配置字段写错时，每次换票都打一次统一认证（中） | 「200 但取不出 id」的应答也缓存，不再反复打统一认证 |
| 空 `user_id_field` 要到运行期才暴露（低） | 启动时校验并报错 |
| 候选逐个查库，一次换票多查几次（低） | 合并成一条 `IN` 查询 |
| 审计里的来源 IP 直接采信 `X-Forwarded-For`（低） | 不改公共工具函数（影响面大）；该 IP 只作排查线索，见 design §7 |
- 未做：统一认证不可达时不做负缓存，超时上限 5 秒；接入层按 IP 限流（`limit_req`）作为兜底，见 design §7。

第三轮 codex（2026-12-01，同一分支 `db5d52f91e` 之后）指出的问题：

| 发现 | 处置 |
|---|---|
| 候选集按推荐值配会让每次换票都被拒（上线阻断，严重） | 部署前提写进 design §10，附上线前的核对 SQL；推荐配置收窄到一个 id 值域 |
| 换票接口挂在 `/api/v1` 下，被拒也回 HTTP 200，监控看不到失败（严重） | 文档改成「业务码 + HTTP 200（平台 v1 约定）」；被拒另写审计 `open_api.qwenwork.exchange_refused`，日志记命中的行数与员工号；后端用例改挂平台自己的异常处理器，钉住真实契约 |
| 归组键用员工号原文，与数据库的比较方式不一致（严重） | 入库行与候选值都按数据库的方式归组（不区分大小写、忽略尾随空格）；补大小写与空白的用例 |
| 歧义拒绝没有写明是哪一种原因（中） | 每种拒绝原因各带一句说明（统一认证不可达／应答不可读／取不到员工号／指向多个账号），原因进日志与审计，不带员工号 |
| 「知源不认识这个人」记在 INFO，看不见（中） | 改为 WARNING，并写明命中的候选员工号与配置的 `user_source` |
| 缓存满时整份清空（低） | 改为先进先出淘汰一半，不再一次清空 |
| 一个员工在多个租户有效时，租户是任选的（低） | 不成立：`uk_user_active(user_id, is_active)` 保证一个员工同时只在一个租户有效，租户不是选择；补用例钉住这个约束 |
| 候选字段没有上限（低） | 启动时校验，候选超过 8 个即报错 |
- 未做：接入层按 IP 限流（`limit_req`）作为兜底，见 design §7；统一认证不可达时不做负缓存，超时上限 5 秒。

第四轮 codex（2026-12-01，同一分支 `b509d5b757` 之后）指出的问题：

| 发现 | 处置 |
|---|---|
| 归组键用 Python 的一套比较规则（`lower` + 去尾随空格），与列的实际 collation 不一定一致（严重） | 比较交给数据库：候选逐个在 `external_id` 列上用 `CASE WHEN` 打标记，命中的行按标记归组；删掉 Python 的比较规则；用例改成「以库里的答案为准」，不再在用例里替数据库定规则 |
| 拒绝审计行在运维审计页看不见（v2 动作默认不在白名单里），页面上查不到（严重） | 两个动作进白名单 `_UI_VISIBLE_V2_ACTIONS`；platform 前端补动作列表、模块筛选「开放平台」与三语文案；后端与前端各有用例钉住 |
| 文档与代码不一致：仍写「精确匹配」（中） | design §1/§3、spec AC-03、专家侧附录C 3-38 统一改成「按数据库的方式比较」 |
| 服务不可用时每次换票都写一行审计，审计表被填满（中） | 只写「关于账号的决定」（26062、指向多个账号），服务不可用不写审计；审计行加机器可读的原因码 `reason_code` |
| 被拒的应答丢了 `Cache-Control: no-store`（低） | 拒绝的应答由平台自己的异常处理器生成，端点再补上这个头；用例钉住 |
| 成功路径的审计没有异常保护，审计写不进去会让已经签发的凭据报错（低） | `_audit` 加 try/except，只记日志；用例钉住「审计写不进去，换票照样成功」 |
| 上线前的核对 SQL 没有确认 `external_id` 列的比较方式（低） | design §10 补一条 `SHOW FULL COLUMNS FROM user LIKE 'external_id'`（同时确认库是 MySQL），并写明比较方式变了要重新核对候选值 |
- 未做：来源 IP 直接取 `X-Forwarded-For`，可被伪造（低）——只作排查线索，见 design §7；接入层按 IP 限流（`limit_req`）作为兜底；统一认证不可达时不做负缓存，超时上限 5 秒。

第五轮 codex（2026-12-01，复核第四轮的修复，同一分支 `aacddb3ad6` 之后）指出的问题：

| 发现 | 处置 |
|---|---|
| 拒绝的审计写在根租户，只有全局超管看得到；租户管理员看得到本租户的成功换票却看不到被拒的换票（中） | 不猜租户：拒绝常常没有租户可写，写错租户等于把记录给错的人看。写进代码注释与 design §7，明写「拒绝由全局超管查」 |
| `no_account` 把「库里没这个人」与「账号没有有效租户归属」混成一个原因码，而两者的处置位置不同（中） | 加第三个原因码 `no_active_tenant`；调用方看到的码与消息不变（仍是 26062 与同一条消息），审计里分开记 |
| 「应答指向多个账号」靠比对消息文本识别，改一次文案就会静默丢审计（中） | 改为按类型识别：新增 `QwenworkSsoAmbiguousAccountError`（继承 26063），审计原因由错误类型决定 |
| 不是本功能的拒绝（租户停用等）走平台通用错误处理，没有 `no-store`（低） | 端点一并接住业务错误，按平台自己的错误体作答并补上这个头；用例钉住 |
| 生产语义（MySQL `utf8mb4_unicode_ci`）在 CI 里跑不到，测试库是 SQLite、大小写敏感（低） | 用例钉住查询形状（每个候选一个 `CASE WHEN` 标记、比较留在列上、查询里没有第二套规则）；design §10 加一条上线前在 MySQL 上手工跑的核对 |
| 审计写失败只记异常类名，不记异常内容（低） | 不记内容：数据库异常的文本里可能带员工号。维持只记异常类名 |
| 模块筛选用 `LIKE 'open_api.%'`，`_` 是通配符（低） | 前缀里的 `_` 转义后再匹配 |
| 两个后端测试文件不能放在同一个 pytest session（低，既有问题） | 记录在 design §8：分文件执行；`b509d5b757` 上同样复现，不是本功能引入 |
- 未做：来源 IP 直接取 `X-Forwarded-For`（低）；接入层按 IP 限流（低）；统一认证不可达时不做负缓存（低）。

### 第六轮：G8 工作流复核（codereview，2026-12-01）

复核对象是第五轮的修复（提交 `f5b567ee8f`）。工作流把改动连同平台既有的异常处理、路由挂载、错误码登记表一起看，最后由外部专家模型再验一遍（`gemini-2.5-flash`；`gemini-2.5-pro` 当日免费额度已用尽，`gemini-3-pro-preview` 已被 Google 下线）。结论：没有新缺陷——没有 Critical、High、Medium，只留下四条 Low，全部接受不改。

| 发现 | 处置 |
|---|---|
| 「200 但取不出 id」的应答没缓存，每次换票都打一次统一认证（中，第二轮） | 已修，现状正确：`verify_sso_token` 在判空前先 `_remember`，空候选也进缓存，命中缓存直接抛 26063，不再打统一认证。外部专家复核确认，不改 |
| `TokenPurpose` 是裸字符串，`PURPOSE_AUDIT_PREFIXES[purpose]` 传未知用途会 KeyError（低） | 不改：用途只由模块常量传入（端点只传 `TOKEN_PURPOSE_MCP`），外部不可达；类型已由 `Literal` 约束。改成 Enum 要动依赖 PR #2842 的同一文件，收益不抵噪声 |
| 管理员级吊销时审计 metadata 的 purpose 为 null（低） | 不改：purpose 为 null 本身就是「吊销全部用途」这个事实 |
| `AiAccessPane` 两段状态文案重复（低） | 不改：纯前端整洁问题，文件属依赖 PR #2842，不在本功能范围 |
| 配置热更新后缓存不失效（低） | 维持已接受的处置：窗口有界（默认 60 秒），`clear_identity_cache()` 供配置变更后调用 |

复核所依据的实测：后端换票用例 47 passed，审计可见性用例通过（含本次新增的 2 例），错误码登记表 2 passed；`test/open_api` 全量的 11 个失败项与改动前基线逐项一致（环境依赖，非本功能引入）。

更正（2026-12-01）：第四、五轮处置里按 MySQL `utf8mb4_unicode_ci` 写的比较口径与 `SHOW FULL COLUMNS` 核对作废——中粮的知源库是达梦 DM8，区分大小写与重音、忽略尾随空格，核对 SQL 与 105 的只读实测见 §10。代码不受影响：比较一直交给数据库做。

## 10. 中粮环境核实（2026-12-01）

在 105 验证环境（知源 + 网关 + 模拟 IAM）核实到的事实，改变了三处实现：

| 核实项 | 结果 | 影响 |
|---|---|---|
| 统一认证 userinfo 地址 | `…/esc-sso/oauth2.0/profile`（不是 `/userinfo`），认 `Authorization: Bearer`，也认 `?access_token=`；不认 `?accessToken=` | 实现用请求头带 Bearer，与中粮实测一致 |
| 统一认证能否校验令牌签给谁 | 没有内省接口（`/introspect` 为 404），也没有 OIDC discovery，应答里只有员工属性 | 无法核对受众，只能确认令牌有效、属于谁；风险靠短时只读凭据与审计控制（design §7） |
| 知源里中粮员工的 `user.source` | 平台 SSO 同步写的是 `wecom`（`DEFAULT_SSO_SYNC_SOURCE`），网关组织同步也写 `wecom`；105 库里没有 `source='sso'` 的行 | `user_source` 默认值由 `sso` 改为 `wecom`：默认值填错会让所有员工都换不到票 |
| 知源库的类型与比较方式 | 达梦 DM8（MySQL 兼容模式 `COMPATIBLE_MODE=4`），中粮生产同为 DM8；`external_id` 为 `VARCHAR(255)`。105 只读实测：**区分大小写**（`SF_GET_CASE_SENSITIVE_FLAG()=1`，员工号改成全大写或大小写互换后命中 0 行）、**区分重音**、**忽略尾随空格**（员工号末尾加空格仍命中原行） | 比较交给数据库的做法不变；文档里原先按 MySQL `utf8mb4_unicode_ci` 写的口径作废。大小写不一致时换票得到 26062，不会出现「大小写不同的两行被当成同一人」 |
| 员工号的值域 | 统一认证 profile 里的账号号（如 `account_no`）与组织同步写入的 `userid` 不是同一个值域，两条同步各写各的 `external_id` | `user_id_field` 支持多个候选字段，每个候选都查；整个应答只能命中一个账号，命中两个即 26063（部署要决定用哪个员工号），而不是在两个人之间做选择 |

**部署前提**：一名员工在知源里只能有一行带该员工号的账号。两条同步若各写一行（登录同步按账号号、组织同步按 `userid`），换票会以「应答指向多个账号」被拒（26063）。中粮侧要么让两条同步写同一个员工号，要么只保留其中一条，要么把 `user_id_field` 收窄到只对应其中一条同步。地址对照表里的候选集 `accout_no,account_no,userid,sub` 是待收窄的，实测定下来后应收窄成一项。

**上线前先核对库里有没有两行**（SQL 在中粮环境的 DM8 上执行；`user` 是知源账号表，`source` 写的是同步来源，`user_name` 是员工名。`user` 与 `delete` 在达梦里是保留字，必须加双引号。四条都已在 105 上执行过）：

```sql
-- 1. 同一个员工在同一个来源下有多行：两条同步各写了一个员工号
SELECT user_name, COUNT(*) AS cnt
FROM "user"
WHERE "delete" = 0 AND source = 'wecom'
GROUP BY user_name
HAVING COUNT(*) > 1;

-- 2. 同一个员工号出现在多行（跨来源）：user_source 置空时一次应答会命中多行
SELECT external_id, COUNT(*) AS cnt
FROM "user"
WHERE "delete" = 0 AND external_id IS NOT NULL AND external_id <> ''
GROUP BY external_id
HAVING COUNT(*) > 1;

-- 3. 库的比较方式：是否区分大小写、是否忽略尾随空格
SELECT SF_GET_CASE_SENSITIVE_FLAG() AS case_sensitive,
       CASE WHEN 'abc' = 'ABC' THEN 1 ELSE 0 END AS ignores_case,
       CASE WHEN 'abc' = 'abc ' THEN 1 ELSE 0 END AS ignores_trailing_blank
FROM DUAL;

-- 4. 只差大小写的员工号（区分大小写的库里它们是不同的员工号）
SELECT COUNT(*) AS cnt FROM (
  SELECT LOWER(external_id) AS k
  FROM "user"
  WHERE "delete" = 0 AND external_id IS NOT NULL
  GROUP BY LOWER(external_id)
  HAVING COUNT(*) > 1
) t;
```

第 1 条有结果，说明两条同步各写了一行：候选字段不能同时覆盖两个值域——收窄 `user_id_field` 到其中一个（组织同步写的那个，见下），或者让两条同步写同一个员工号。第 2 条有结果，说明同一个员工号被写了多行：`user_source` 要么填对来源，要么保持置空并接受「命中多行即拒绝」。核对完把 `user_id_field` 收窄成一项再开闸。

第 3 条在 105 上的结果是 `1, 0, 1`：区分大小写、忽略尾随空格，换票的比较就是这个口径。所以收窄候选时，要拿统一认证 profile 里的值与库里 `external_id` 的实际写法**逐字**对照，大小写不一致就一个账号也匹配不上（26062）。第 4 条有结果，说明库里有只差大小写的员工号，它们会被当成两个不同的人，要先查清来历。

原先计划的「写两行大小写变体再换票，应被拒（26063）」只在不区分大小写的库上成立，DM8 上不做。105 已用只读查询验证了 DM8 上的结论：库里一个员工号的全大写和大小写互换变体，按换票同样的 `CASE WHEN` 查询都命中 0 行，原值和「原值加尾随空格」各命中 1 行；带两个候选的换票查询（`match_0`、`match_1` 标记）与审计页模块筛选的 `LIKE … ESCAPE '\'` 在 DM8 上也都执行正确（2026-12-01）。

同一来源下同一个员工号不会重复：库里有唯一约束 `uk_user_source_external_id(source, external_id)`。

命中哪一行还决定令牌落在哪个租户：登录同步为新员工预建的那条行，有效租户归属是根租户（`login_sync_service.py` 预建根租户绑定）；组织同步写的那条行，挂的是员工真实租户。换票取的是匹配行的有效租户归属，与密码登录同一套逻辑，所以候选要指向组织同步写的那个员工号。
