# F004 Gateway 商业看板模块设计

## 1. 范围与依据

依据 [spec](spec.md) 与用户已确认的迁移方案实施；约束引用 [constitution](../../../docs/constitution.md)。页面、编辑器、查询 API、租户及 F048 权限仍由 BiSheng 承载；将独立 telemetry 七类统计任务迁入 Java Gateway。新模块默认关闭，存量升级不自动切换部署。

## 2. 边界

Gateway `dashboard` 包拥有统计、任务状态、看板授权验证及状态发布。BiSheng `commercial_license` 域拥有授权状态读取与可用性判断；`telemetry_search` 仍执行所有原资源权限。没有新增源库表、数据库方言或前端实现；不替代租户及资源授权。

## 3. 方案对比与决策

| 决策 | 选择及原因 | 何时重新考虑 |
| --- | --- | --- |
| 运行时 | Java 同 JVM，取消新部署独立 Python/Celery 服务 | 重统计使独立资源隔离成为必要时 |
| License | 复用现有 RSA 外层 + 绑定外层的 RS256 dashboard_entitlement；顶层仅控制原 Gateway | 增加新的产品模块或发行公钥轮换时 |
| 历史看板 | 显式外部只读解密 Secret，保留 Trial/Pro 语义；可重发统一授权 | 结束历史格式支持时；不把历史私钥打入镜像 |
| 源库访问 | 独立 Hikari 池；JDBC 元数据发现实际表名并引用，原 ANSI SQL | 新 DB 驱动存在不兼容行为时 |
| 任务协调 | Redis 可续租所有权与持久检查点；失败不推进游标 | 任务需要比 Redis 持久化更强的审计保证时 |
| 商业入口 | 配套后端强制检查已验签状态；未开启强制模式保留存量契约 | 统一迁移所有存量部署后 |
| 心跳 | Unix 秒判断新鲜度，SQL 时间只用于展示 | 增加跨集群独立授权状态服务时 |

## 4. 实现快照

### 4.1 数据流

license.txt → LicenseLoader → DashboardLicenseState 独立验签 → 后台状态发布 → 原 license_info.dashboard 行 → BiSheng 商业入口检查 → 原 F048 → 原查询 API → 原 ES 统计索引。

Redis 任务租约 → 从 last_date + 1 或显式 start-date 读取周期 → ES scroll/composite 或独立源库 JDBC 流读取 → 原字段/ID 转换 → 有界 bulk → 持有者校验 → 更新最后完成日期。失败保留原游标。补跑不推进正常游标。

### 4.2 字段及 API 契约

- `license_info.extra`: runtime=gateway、enforced=true、source、version、license_id、published_at（Unix 秒）、expires_at（Unix 秒；仅历史 Pro 可空）。checked_at 使用 UTC+08 展示。心跳超过五分钟或超前超过一分钟拒绝。
- 新签名 Trial/Pro 在到期日 UTC+08 00:00 排他失效；历史 Trial 在到期日次日失效，历史 Pro 保持永久。签名损坏不能降级为历史授权。
- `GET /api/license/status` 保留旧响应封装与字段，新增 modules。原模块刻意关闭时不显示误导过期 Banner。
- `GET /api/dashboard-jobs`、`POST /api/dashboard-jobs/backfill`: 独立 X-Dashboard-Admin-Token；空配置拒绝。补跑 end 排他且不超过今天；403 未授权、400 非法参数、409 本实例忙、202 接收。
- 索引 mapping、输出字段、文档 ID、分钟展开及 UTC+08 日界与原 Python 契约相同；index-prefix 允许影子对账。

### 4.3 模块职责与隔离

DashboardProperties 默认关闭，开启时验证参数。DashboardSource 私有池不注册为 Spring 主 DataSource，MySQL/DM 使用各自 JDBC 驱动。DashboardEsClient 设置请求超时、20 MiB 响应上限及分页，bulk 部分失败视为周期失败。DashboardRunner 单工作线程，独立发布线程避免长回填阻断授权心跳；Redis 不可用时停止执行。DashboardJobStore 校验 owner，旧实例不能提交进度。

仅看板模式关闭原商业控制器、LDAP 初始化、组织监听、敏感词及限流任务；基础 HTTP/WS 代理继续工作。原模块到期也不使看板授权失效。

## 5. 已知坑

| 坑 | 不知道会怎样 | 处理位置 |
| --- | --- | --- |
| Gateway HTTP JSON 全局将 null 转空字符串 | 改变旧统计字段语义 | DashboardJson 独立 mapper |
| epoch_millis Double 会输出科学计数法 | ES date mapping 拒绝原本有效日期 | BigDecimal 解析及普通十进制序列化 |
| 多种独立授权及历史 RSA 格式 | 错把根 Pro 当看板永久、损坏扩展降级 | DashboardLicenseState，外部 Secret |
| 仅停止 Beat 仍有 worker 在途及旧状态发布 | 新旧实例重复写正式索引或覆盖授权 | 接管文档要求停调度、worker、发布并排空 |
| 影子任务也发布 license_info | 对账影响生产授权状态 | shadow 配置 publish-license-status=false |
| 两容器可能使用不同时区 | 心跳被误判为过期或未来 | published_at Unix 秒判断，UTC 运行测试 |
| 原看板启动租户测试已有基线失败 | 误归因本次迁移或顺手改无关代码 | 验证记录保留同基线失败证据 |

## 6. 对外依赖与部署

Outgoing：源业务 MySQL/DM、ES、Redis；不新增第三方 SDK 或二进制依赖。Incoming：BiSheng 后端通过现有 Repository 读取授权状态；部署脚本必须提供包含本次检查的 backend-image，并设置 BISHENG_DASHBOARD_LICENSE_ENFORCED=true。旧后端不执行此检查，不能混用。

发布顺序：构建配套后端与 Gateway 镜像 → 影子索引对账且关闭状态发布 → 停旧 Beat/worker 及授权发布并排空 → 配置明确接管日期 → 新 Gateway + 后端启用强制检查。正式索引只保留一套调度写入者。回滚先停新任务并排空，再恢复旧服务及旧后端配置。Redis 须持久化，副本共享 namespace、配置及授权。

## 7. 验证状态

见 [e2e-checklist](e2e-checklist.md) 与 [code-review](code-review.md)。本地真实 MySQL/Redis/ES、打包进程 HTTP/WS 及后端授权回归已执行；DM8 Linux 实机、完整已登录 UI 及客户存量接管尚待发行环境验收，不等同于完成部署。

## 修订历史

- 2026-11-30：按用户已确认方案完成 F004；同步外部历史 Secret、独立发布线程、普通十进制日期、心跳 epoch 与配套后端强制授权契约。
