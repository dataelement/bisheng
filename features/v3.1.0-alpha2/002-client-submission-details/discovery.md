# Spec Discovery：客户端主动提交正文与明细查询

- 日期：2026-12-03。
- 状态：Discovery、S1 已确认；随后按用户“事件还没发版，不考虑兼容”修订为 [spec S2](./spec.md)；D1 已获用户“确认”，两仓已实现，开发验证与限制见 [validation.md](./validation.md)。
- 需求唯一基线：[requirements.md](./requirements.md)，包含截图业务要求和本轮确认原文。
- 流程：Full SDD。本轮扩展跨仓采集契约并新增正文读取能力，不能采用无契约变化的 hotfix 流程。
- 约束：[alpha2 版本契约](../release-contract.md)、[SDD Guide](../../../docs/SDD-Guide.md)、[constitution](../../../docs/constitution.md)。

## 1. 两仓独立基线

| 仓库 | 需求核查时远端基线（2026-12-03 fetch） | 独立工作分支 |
| --- | --- | --- |
| dataelement/bisheng | feat/3.1.0-alpha2 / fa69d0ab1997eaaeb59414e9e828a3cb4097ffda | codex/alpha2-client-submission-details |
| dataelement/bisheng-desktop（本地项目名 bisheng-work） | V1.4.0 / 80f46957fd338b3cd8cc1e446b0f13586719038d | codex/v140-client-submission-details |

两仓均已创建隔离 worktree，未切换或清理原工作区。正式规格维护在本目录，客户端企业文档只登记配套范围和规格位置，不复制一套 AC。

S1 文档已快进推送目标分支：BiSheng `017c8976c053a2cad10c6a6709fccae1f932a0e3`、客户端 `e2141da3245032affd99897edd75e05932d98fdd`。本轮 D1 及代码在包含这两个最新基线的原独立分支推进。

## 2. 已核实的现状

以下描述来自表中提交的代码，不代表新增能力已完成：

1. 客户端 `packages/dsh-desktop-enterprise/usage-harness.js` 的 `agent/inbox/inserted` 监听器在接受新用户输入后产生 `dsh_user_submission`；提交身份优先取 `message.source.rpcId`，否则取 `message.id`，并记录 `accepted_at_ms`、`agent_session_id` 及可解析的 `root_session_id`。当前没有复制正文和附件存在信息。
2. 客户端 `usage-telemetry.js` 和 BiSheng `common/schemas/telemetry/client_usage.py` 都严格限制字段，需要同时新增正文和附件标记。事件尚未发布，按用户最新指令直接更新契约，不做正文能力发现及新旧组合兼容。
3. BiSheng `dsh/api/endpoints/usage_telemetry.py` 通过认证 principal 注入身份；`ClientUsageEventData.storage_id()` 按租户、用户、事件类型和逻辑提交身份生成稳定存储 ID。正文不能成为新的计数身份。
4. `telemetry/domain/services/client_usage_sync.py::sync_client_activity` 沿用 T+1，将接受时间写成 `event_time_ms`，提交写成 `record_kind=submission`；组织信息口径为 `captured_at_ingest`。当前中间表未含正文或附件标记。
5. `dsh/api/endpoints/usage_analytics.py::usage_read_scope` 已验证自然人主体、完整数据范围和管理读取资格，查询服务从可信租户生成 scope。新增明细不能仅凭请求参数、游标或提交 ID 选择租户。
6. `common/telemetry/tenant_scope.py` 的旧数据兼容规则：租户 1 可匹配显式 1 和缺失/null tenant，其他租户只匹配显式租户；该规则必须用于新明细入口及分页续读。
7. 当前 `/dsh/usage-analytics/query` 是分组指标查询。内部 ES `search_after` 是中间表生产扫描，尚无符合本轮需求的提交明细续读接口。
8. 本轮链路限定为提交事件直接采集正文和附件标记，原始埋点、现有 T+1 活动明细表和提交明细接口；不涉及审计。
9. 客户端原有依赖安装与当前 V1.4.0 锁文件同源；已核查其公开 Session prompt 接口支持 text/image/file，文件收据由公开附件流程解析成消息内容。具体取值与公开 API 兼容性在 design 阶段给出源码与契约测试证据，不预先声称新采集已验证。

## 3. 已确认的范围变化

用户明确授权正文与原提交身份一起采集，因此本 F002 为 F001 `AC-41` 的**限定后续扩展**：只放开主动提交的原文和附件存在信息。F001 已确认规格不追溯改写；执行跨度、采集检查点仍仅含元数据，附件字节、工具参数、凭证仍不采集。

T+1、租户缺失默认 1、无全量回填、无 Gateway 中间表、无强一致投影及无持久化采集队列继续沿用。部门历史、自动任务分类、内容主题分析与界面均不扩展。

## 4. 已确认的推进与交付边界

- S1 已经用户确认，S2 已记录用户对未发布事件兼容要求的直接修正，不重复请求确认该范围修正。
- D1 已评审并经用户确认；已生成八列 QA 参考及 tasks，并实现原事件两个字段、数据边界、原始及 T+1 扩展、读取权限、稳定分页和日期重读。
- 逐任务复核、自动测试和 E2E 覆盖分别记录在 task-reviews、validation 及 e2e-report；QA 用例保持待执行，不将隔离依赖的测试当作生产验收。
- 本轮仅在两仓独立分支开发和本地提交；S1 文档此前已推送，两仓本轮代码未自动合入、推送或部署，没有历史回填。
