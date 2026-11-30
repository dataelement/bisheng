# F004 Gateway 商业看板模块迁移

需求依据：2026-11-30 用户确认“将商业版看板统计功能迁入 Gateway，模块分别授权，仍使用一个 license”，并明确要求实施。此前方案评估与仅看板授权讨论构成本次已确认的范围；不重复请求相同确认。

- 将独立 telemetry 的七类统计任务迁入 Java Gateway，保留 BiSheng 页面、查询 API、租户隔离与 F048 权限。
- 一个历史 Gateway RSA 外层 license：顶层控制原 Gateway 能力，dashboard_entitlement 独立控制看板；只买看板不附送 SSO 等能力。
- 接受当前统一 license 与历史看板 license，保持原 Gateway license 语义；存量原部署不自动开启新模块。
- 保持 ES 索引 mapping、输出字段、文档 ID、时区与统计语义；可用影子索引进行对账。
- 多实例只由持租约实例执行同一任务；失败不推进游标，支持补跑与回滚。
- 商业看板停止授权时不能继续查询旧统计结果；开源看板及其原权限检查继续保留。

验收：AC-01 七任务 Python/Java 对账；AC-02 三种购买组合；AC-03 坏签名拒绝；AC-04 文件与旧格式；AC-05 任务恢复与租约丢失；AC-06 商业 API 授权；AC-07 OSS 保留；AC-08 MySQL/DM 兼容及资源隔离；AC-09 单镜像部署与切换说明。
