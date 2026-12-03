# Spec Discovery：客户端主动提交正文与明细查询

- 日期：2026-12-03。
- 状态：Discovery 已由用户本轮明确开发指令确认；[spec S1](./spec.md) 为待确认草案。尚未进入设计、任务拆解或实现。
- 需求唯一基线：[requirements.md](./requirements.md)，包含截图业务要求和本轮确认原文。
- 流程：Full SDD。本轮扩展跨仓采集契约并新增正文读取能力，不能采用无契约变化的 hotfix 流程。
- 约束：[alpha2 版本契约](../release-contract.md)、[SDD Guide](../../../docs/SDD-Guide.md)、[constitution](../../../docs/constitution.md)。

## 1. 两仓独立基线

| 仓库 | 最新远端基线（2026-12-03 fetch） | 独立工作分支 |
| --- | --- | --- |
| dataelement/bisheng | feat/3.1.0-alpha2 / fa69d0ab1997eaaeb59414e9e828a3cb4097ffda | codex/alpha2-client-submission-details |
| dataelement/bisheng-desktop（本地项目名 bisheng-work） | V1.4.0 / 80f46957fd338b3cd8cc1e446b0f13586719038d | codex/v140-client-submission-details |

两仓均已创建隔离 worktree，未切换或清理原工作区。正式规格维护在本目录，客户端企业文档只登记配套范围和规格位置，不复制一套 AC。

## 2. 已核实的现状

以下描述来自表中提交的代码，不代表新增能力已完成：

1. 客户端 `packages/dsh-desktop-enterprise/usage-harness.js` 的 `agent/inbox/inserted` 监听器在接受新用户输入后产生 `dsh_user_submission`；提交身份优先取 `message.source.rpcId`，否则取 `message.id`，并记录 `accepted_at_ms`、`agent_session_id` 及可解析的 `root_session_id`。当前没有复制正文和附件存在信息。
2. 客户端 `usage-telemetry.js` 和 BiSheng `common/schemas/telemetry/client_usage.py` 都严格限制字段；直接向旧契约加入正文会被拒绝，设计必须明确能力发现及新旧组合行为。
3. BiSheng `dsh/api/endpoints/usage_telemetry.py` 通过认证 principal 注入身份；`ClientUsageEventData.storage_id()` 按租户、用户、事件类型和逻辑提交身份生成稳定存储 ID。正文不能成为新的计数身份。
4. `telemetry/domain/services/client_usage_sync.py::sync_client_activity` 沿用 T+1，将接受时间写成 `event_time_ms`，提交写成 `record_kind=submission`；组织信息口径为 `captured_at_ingest`。当前中间表未含正文或附件标记。
5. `dsh/api/endpoints/usage_analytics.py::usage_read_scope` 已验证自然人主体、完整数据范围和管理读取资格，查询服务从可信租户生成 scope。新增明细不能仅凭请求参数、游标或提交 ID 选择租户。
6. `common/telemetry/tenant_scope.py` 的旧数据兼容规则：租户 1 可匹配显式 1 和缺失/null tenant，其他租户只匹配显式租户；该规则必须用于新明细入口及分页续读。
7. 当前 `/dsh/usage-analytics/query` 是分组指标查询。内部 ES `search_after` 是中间表生产扫描，尚无符合本轮需求的提交明细续读接口。
8. 模型审计按调用记录、正文受 CONTENT 模式约束；客户端 `openai.js` 的来源注解只有消息索引及 kind/form，没有提交到具体输入消息的关联。本轮直接与提交身份采集，不依赖该链路。
9. 客户端原有依赖安装与当前 V1.4.0 锁文件同源；已核查其公开 Session prompt 接口支持 text/image/file，文件收据由公开附件流程解析成消息内容。具体取值与公开 API 兼容性在 design 阶段给出源码与契约测试证据，不预先声称新采集已验证。

## 3. 已确认的范围变化

用户明确授权正文与原提交身份一起采集，因此本 F002 为 F001 `AC-41` 的**限定后续扩展**：只放开主动提交的原文和附件存在信息。F001 已确认规格不追溯改写；执行跨度、采集检查点仍仅含元数据，附件字节、工具参数、凭证仍不采集。

T+1、租户缺失默认 1、无全量回填、无 Gateway 中间表、无强一致投影及无持久化采集队列继续沿用。部门历史、自动任务分类、内容主题分析与界面均不扩展。

## 4. 下一阶段边界

- 本轮编写并按项目 `sdd-review spec` 清单检查 S1，等待用户确认该具体规格；Discovery 不重复请求确认。
- 确认 S1 后进入 design，明确两仓传输契约、正文/附件提取、数据大小边界、原始及 T+1 字段、读取权限、分页和日期重读协议。
- design 经评审及用户确认后，再生成八列 QA 参考用例、tasks，推进实现、任务审查、E2E 与合入前审查。
- 当前没有创建 design/tasks/test-cases，未修改业务代码、安装依赖、运行功能测试、推送分支或部署。
