# F002 任务

## 状态

| 项目 | 状态 |
| --- | --- |
| spec.md | 沿用原方案 §1、§8、§10 及 12 月 30 日用户确认的网页回退和宿主续期要求 |
| design.md | 修订 §4–§7，原版网页无新增协议，桌面及手机独立安装和更新 Cookie。新版本按协商结果默认复用 |
| tasks.md | T001–T015 本地验证完成。T016 等待部署、安装包和真机验收 |

## 自检影响

IAM-012 的单点登录范围改变，T001 同步设置、初始化文案、检查及升级说明。无数据库迁移、Worker 改动或模块编码申请。

## 开发模式与任务

Full SDD，后端先写测试。手机和桌面按设计 §6 实现，集成依赖 T005 与 T007。

- [x] **T001** 基础设施。src/backend/bisheng/core/config/settings.py、initdb_config.yaml、selfcheck 更新同端范围，校验 docs/deploy-checklist，更新平台会话历史规格与旧桥文档。
- [x] **T002** 测试。src/backend/test/platform_auth/test_platform_session.py 覆盖同端竞争、父子、签发失败与全部注销。覆盖 AC: AC-01, AC-02, AC-06
- [x] **T003** 依赖 T002。user/domain/{repositories,services}/platform_session.py 给 issue 增加按登录租户和端类型查询旧主会话的锁查询，保留 sessions(user_id)。
- [x] **T004** 测试。test/platform_auth 的 API、Work MCP、消费者和 WS 验证选择器、原生协商、旧票与冲突拒绝。覆盖 AC: AC-03, AC-08, AC-10, AC-11
- [x] **T005** 依赖 T001、T003、T004。user/api/endpoints/platform_auth.py、platform_session.inspect、platform_transport、platform_identity、auth.py 及 utils/http_middleware.py 实现 GET /auth/session 协商、显式签票、WS 租户核验。
- [x] **T006** 测试。src/app-proxy/tests 与后端 app_runtime 验证 HTTP、WS、托管和预览凭据过滤及自有身份。覆盖 AC: AC-09, AC-10, AC-12
- [x] **T007** 依赖 T006。src/app-proxy/app_proxy/{authz,headers,proxy}.py、后端 entry_authz_service 和 docker 下 Compose、Helm Nginx 双向过滤，保护对象转发。
- [x] **T008** 对比 e05ab42214，撤回两套 SPA 和 packages/api-client 的改动，复跑原版登录和请求回归。覆盖 AC: AC-03, AC-08
- [x] **T009** 补充后端测试，验证同一 SID 的 Bearer 模式、Cookie 模式、刷新前后身份和按原版 SDK 退出顺序执行的 CSRF 校验。覆盖 AC: AC-03, AC-04, AC-06
- [x] **T010** 依赖 T009。仅调整 GET /auth/session 的原生 Cookie 响应，指明由宿主续期。控制台和工作台不承担客户端同步职责。
- [x] **T011** 测试。Mobile test 覆盖主动和并发刷新、页面退出、前台恢复、切换与旧桥。覆盖 AC: AC-03, AC-04, AC-05, AC-07, AC-08, AC-09, AC-11
- [x] **T012** 依赖 T011。Mobile lib、android、ios 实现原生写入与回读、主动续期、受控页面隔离和切换清理。
- [x] **T013** 测试。Desktop test/enterprise-* 验证原生调用、凭证预装、定时器、退出、分区与代理隔离。覆盖 AC: AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-11, AC-12
- [x] **T014** 依赖 T013。Desktop packages/dsh-desktop-enterprise 接入服务协商、Work Bearer、主进程刷新、内存分区与本地代理过滤。
- [x] **T015** 本地联调。依赖所有实现任务。运行平台认证、DSH 相关入口、代理、SDK、客户端回归和跨模块验证。
- [ ] **T016** 发布验收。依赖 T015。在实际部署验证三端、跨租户、兼容与回滚。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12

## 实际偏差记录

- T003 将签发拒绝与刷新重放区分处理，防止签发事务失败时提前提交旧会话撤销。T005 查询只组装元数据，不再临时签发随后丢弃的 Access。取消手动启用列表，保留受信 HTTPS 上的显式能力探测和已绑定主会话校验。
- T007 增加独立预览 WS 路由和旧 DSH Redis 授权复核。内部入口仅传递校验回调，不改变代理 RPC。
- T008–T014 根据 12 月 30 日用户指示调整。b6b730136d 精确撤回 4458633f14 的 31 个网页文件，保留 alpha4 原版。手机 e1498a0 和桌面 7088300f 取消新增页面握手和版本标记，客户端自行管理刷新。
- T015 原始 e05ab42214 对照复现旧测试使用失效的配置、旧签发方式或已变更的授权预期。按实际签发代际分别构造测试数据，保留旧客户端验收，未改动 OAuth 授权规则。

## 本地验证记录 · 2026-12-29 至 12-30

| 对象 | 已验证范围 | 结果和限制 |
| --- | --- | --- |
| 后端 | 平台会话、两种旧桥、旧手机入口的开启与关闭、DSH 业务、OAuth、MCP、WS、托管入口、SQL 方言和本地 HTTP 联调，含隔离 Redis 7.2 | 524 通过。缺少 dmSQLAlchemy，DM8 编译检查 3 项跳过。未执行全量后端套件 |
| MySQL 8（29 日） | 使用真实会话表和 REPEATABLE READ，关闭多点，模拟同一用户同一租户每端并发登录 6 次 | 18 次签发后每端 1 个有效主会话，共撤销 15 个。20 个并发刷新只轮换 1 次。签发异常回滚和全部注销通过 |
| app-proxy（29 日） | HTTP、WS、正式与预览代理、跨请求隔离 | 测试套件 298 通过 |
| 原版网页 | 共享 SDK 133、控制台 78、工作台 162 | 373 通过。与 e05ab42214 的 src/frontend 整棵目录对比无差异 |
| 桌面 | 7088300f 的 17 组 Vitest 441 项通过。049f6dda 补充默认复用和旧服务兼容测试，复跑 5 组及类型检查 | 复跑 280 项通过，与上轮有重叠。全仓边界检查相对上游 V0.14.1 仍报告原有 284 处差异，未新增越界文件 |
| 手机（本次协商调整未改客户端） | 28 组 Flutter 测试、Dart 静态分析、Swift 语法解析 | 337 项通过。使用 Dart 3.13 和临时 Flutter 3.47 测试工具合并运行。未编译原生安装包，未在真机验证 |
| 跨模块（移除配置前） | Electron 隐藏窗口 + NativeWorkspace + 原版 BrowserAuthSession 与 Axios + 本机 HTTPS FastAPI 和 SQLite，使用临时页面与测试账号 | 两个已打开的窗口同步收到主动更新，首屏 Cookie 安装与 HttpOnly 通过。另测 6 个并发 401 只触发 1 次原生刷新，无换票、无业务重放，输入保留。原版网页退出后 Bearer 失效并清理分区。未运行完整桌面安装包 |
| 工程检查 | 变更文件 Ruff、arch-guard、差异空白检查、部署清单校验 | 通过，清单 246 项。清单校验不代表实际环境的全部项目通过 |

### 已知限制

- 手机端通过系统 WebView 存储检测页面退出，本地状态有轮询延迟。Android 可比对 Cookie 内容，仍需真机确认属性及平台行为。
- 桌面端跟踪 HTTP 401，不解析 HTTP 200 响应体内的业务错误。已发出且失败的操作不自动重放。带反代前缀的桌面内嵌工作台保留兼容路径。

### 发布与回退检查

1. 所有签发节点统一升级后再接入登录流量。若关闭多点登录，同一用户、同一登录租户、同一端类型内替换主会话。旧客户端按原协议继续使用票据。
2. 按[部署说明](../../../docs/AUTH_WEB_SESSION_MIGRATION.md)验证工作台路由、代理、安装包和专用 HTTPS 来源的静态资源、CSP、子资源、跨端口及重定向隔离。新客户端通过协商自动复用，无需修改配置或网页发版。
3. 按[验收用例 T01–T12](test-cases.md)补齐 DM8、商业网关和 SSO、Android/iOS、Electron、已发布客户端组合。实测普通账号与非默认租户的跨端独立登录、同端替换、退出、切换以及撤销。核对新版受控页打开和续期均无网页换票，未知来源拿不到凭证。
4. 实测升级时新端直用、旧端换票并存。清理并重建受控视图，验证回退至受支持的旧安装包后恢复原协议。确认不会因鉴权异常自动降级，不恢复旧节点的跨端互踢行为。真实部署验收结果单独填入用例表。
