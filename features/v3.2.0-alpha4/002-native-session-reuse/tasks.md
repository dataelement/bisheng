# F002 任务

## 状态

| 项目 | 状态 |
| --- | --- |
| spec.md | 需求已评审，沿用 12 月 29 日用户确认的原方案 §1、§8、§10 |
| design.md | 设计已评审，沿用同次确认的 §2–9，限定指定的三个基线 |
| tasks.md | T001–T015 本地验证完成。T016 等待部署、安装包和真机验收 |

## 自检影响

IAM-012 的单点登录范围改变，T001 同步设置、初始化文案、检查及升级说明。无数据库迁移、Worker 改动或模块编码申请。

## 开发模式与任务

Full SDD，后端先写测试。网页、手机、桌面按设计 §6 并行开发，集成依赖 T005 与 T007。

- [x] **T001** 基础设施。src/backend/bisheng/core/config/settings.py、initdb_config.yaml、selfcheck 更新同端范围，校验 docs/deploy-checklist，新增默认空的启用列表，更新平台会话历史规格与旧桥文档。
- [x] **T002** 测试。src/backend/test/platform_auth/test_platform_session.py 覆盖同端竞争、父子、签发失败与全部注销。覆盖 AC: AC-01, AC-02, AC-06
- [x] **T003** 依赖 T002。user/domain/{repositories,services}/platform_session.py 给 issue 增加按登录租户和端类型查询旧主会话的锁查询，保留 sessions(user_id)。
- [x] **T004** 测试。test/platform_auth 的 API、Work MCP、消费者和 WS 验证选择器、原生协商、旧票与冲突拒绝。覆盖 AC: AC-03, AC-08, AC-10, AC-11
- [x] **T005** 依赖 T001、T003、T004。user/api/endpoints/platform_auth.py、platform_session.inspect、platform_transport、platform_identity、auth.py 及 utils/http_middleware.py 实现 GET /auth/session 协商、显式签票、WS 租户核验。
- [x] **T006** 测试。src/app-proxy/tests 与后端 app_runtime 验证 HTTP、WS、托管和预览凭据过滤及自有身份。覆盖 AC: AC-09, AC-10, AC-12
- [x] **T007** 依赖 T006。src/app-proxy/app_proxy/{authz,headers,proxy}.py、后端 entry_authz_service 和 docker 下 Compose、Helm Nginx 双向过滤，保护对象转发。
- [x] **T008** 测试。src/frontend/packages/api-client 及两套 SPA 的登录、请求和流恢复测试。覆盖 AC: AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-11
- [x] **T009** 依赖 T008。packages/api-client 统一各模式与握手，src/frontend/platform 通过控制台请求层和用户上下文接入。
- [x] **T010** 依赖 T008。src/frontend/client 请求、用户及流式入口接入同一握手，保留旧宿主与普通浏览器。
- [x] **T011** 测试。Mobile test 下覆盖恢复、登录代次、握手与旧桥。覆盖 AC: AC-03, AC-04, AC-05, AC-07, AC-08, AC-09, AC-11
- [x] **T012** 依赖 T011。Mobile lib、android、ios 实现原生写入与回读、宿主续期、受控页面隔离和切换清理。
- [x] **T013** 测试。Desktop test/enterprise-* 下验证原生调用、分区与代理隔离。覆盖 AC: AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-11, AC-12
- [x] **T014** 依赖 T013。Desktop packages/dsh-desktop-enterprise 下接入服务协商、Work Bearer、预加载握手、独立分区与本地代理过滤。
- [x] **T015** 本地联调。依赖所有实现任务。运行平台认证、DSH 相关入口、代理、SDK、客户端回归和跨模块验证。
- [ ] **T016** 发布验收。依赖 T015。在实际部署验证三端、跨租户、兼容与回滚。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12

## 实际偏差记录

- T003 将签发拒绝与刷新重放区分处理，防止签发事务失败时提前提交旧会话撤销。T005 查询只组装元数据，不再临时签发随后丢弃的 Access。
- T007 增加独立预览 WS 路由和旧 DSH Redis 授权复核。内部入口仅传递校验回调，不改变代理 RPC。
- T008–T014 桥字段、工作台子路径、移动端主框架取消息及隔离条件见 design §6。网页提交 4458633f14，手机 8d520d5，桌面 9209598f，均为本地提交。
- T015 原始 e05ab42214 对照复现旧测试使用失效的配置、旧签发方式或已变更的授权预期。按实际签发代际分别构造测试数据，保留旧客户端验收，未改动 OAuth 授权规则。

## 本地验证记录 · 2026-12-29

| 对象 | 已验证范围 | 结果和限制 |
| --- | --- | --- |
| 后端 | 平台会话、两种旧桥、旧手机入口的开启与关闭、DSH 业务、OAuth、MCP、WS、托管入口、SQL 方言和本地 HTTP 联调，含隔离 Redis 7.2 | 521 通过。缺少 dmSQLAlchemy，DM8 编译检查 3 项跳过。未执行全量后端套件 |
| MySQL 8 | 使用真实会话表和 REPEATABLE READ，关闭多点，模拟同一用户同一租户每端并发登录 6 次 | 18 次签发后每端 1 个有效主会话，共撤销 15 个。20 个并发刷新只轮换 1 次。签发异常回滚和全部注销通过 |
| app-proxy | HTTP、WS、正式与预览代理、跨请求隔离 | 测试套件 298 通过 |
| 网页 | 共享 SDK 142、控制台 80、工作台 175 | 397 通过，三包类型检查和 lint 通过。控制台有 1 条已有禁用注释警告。Node 25 的测试进程禁用了内置 Web Storage 并绕开可选 canvas 加载 |
| 桌面 | 17 组 Vitest 436 项和另 1 项，含聊天、预加载、Work 与代理。类型检查通过 | 437 项通过。全仓边界检查相对上游 V0.14.1 仍报告原有 284 处差异，本次无新增越界文件 |
| 手机 | Flutter 测试、Dart 静态分析和格式、Swift 语法解析 | 327 项通过。使用临时 Flutter 3.47.0 测试运行时，CI 指定 3.47.7。未编译原生安装包 |
| 跨模块 | 浏览器 SDK + Electron 宿主代码 + 本机 TCP FastAPI + SQLite，模拟 Electron Cookie 和窗口 API | 验证握手、身份确认、原生与页面 Access 一致、20 个并发请求只刷新一次、关闭清理。没有运行真实 Electron 窗口 |
| 工程检查 | 变更文件 Ruff、arch-guard、差异空白检查、部署清单校验 | 通过，清单 246 项。清单校验不代表实际环境的全部项目通过 |

### 发布与回退检查

1. 所有签发节点统一升级后再接入登录流量。若关闭多点登录，同一用户、同一登录租户、同一端类型内替换主会话。这个规则独立于内嵌 Cookie 开关。
2. [部署说明](../../../docs/AUTH_WEB_SESSION_MIGRATION.md)中的 `platform_auth.native_cookie_client_ids` 默认为空。先验证两个 SPA、代理、安装包和专用 HTTPS 来源的静态资源、CSP、子资源、跨端口和重定向隔离，再逐端加入 `bisheng-mobile`、`bisheng-desktop`。保留受支持版本的旧桥与原有下线策略。
3. 按[验收用例 T01–T12](test-cases.md)补齐 DM8、商业网关和 SSO、Android/iOS、Electron、已发布客户端组合。实测普通账号与非默认租户的跨端独立登录、同端替换、退出、切换以及撤销。核对新版受控页打开和续期均无网页换票，未知来源拿不到凭证。
4. 实测关掉单端能力、重启服务、清理并重建受控视图后恢复原协议。确认不会因鉴权异常自动降级，不恢复旧节点的跨端互踢行为。真实部署验收结果单独填入用例表。
