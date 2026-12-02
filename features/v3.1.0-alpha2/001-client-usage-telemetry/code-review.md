# Code Review Report

**Feature**：alpha2 F001 客户端使用分析埋点与数据查询。
**日期**：2026-12-02。
**Review scope**：两仓完整特性及本轮复评修复。前次只读复评的NEEDS_FIX（2个P1、1个P2）逐项关闭；本轮由主Agent复核实际文件、配对反例和组合回归，未新增并行审查者或宣称独立二次背书。
**Base branch**：BiSheng feat/3.1.0-alpha2（21c0c9a0843b497e1c3ca74b2f155b220facab4f）；客户端V1.4.0（25173d401471f6e15e5b8cfe3d1d03d913a8ed24）。
**Changed files**：BiSheng 114；客户端14（配套提交f72e1686e2324cfad39e9d9e97580152443707e4，本轮未修改）。不含node_modules、临时日志、dist或原工作区未提交内容。

## Summary

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 1 | 0 | PASS_WITH_WARNINGS |
| Code Style | 0 | 0 | 1 | PASS |
| Docs Sync (design.md) | 0 | 0 | 0 | PASS |

## 七维复核依据

1. **边界条件**：严格v1元数据与有界JSON；时间与日历预算在查询IO前验证；根缺失时两种时长共用确认集合，Token未知独立表达。本轮旧用户源按ID有界分页，不漏同秒记录，保留禁用用户原计数口径，end半开；显式日期优先、日常游标只读Root/缺tenant历史并重读最后一秒。
2. **权限与认证**：所有读入口、公式分支、虚拟指标及枚举强制内部scope AND；历史missing/null仅归1，显式0/6优先，不依赖当前成员名单。登录bypass下由可信identity显式传tenant；公共logger仍拒绝无归属的新事件。新采集入口同时具备CREDENTIAL声明和外围精确POST路径登记，有效Desktop bearer不被浏览器Cookie抢先校验，Cookie-only仍拒绝；无邻接路径例外。
3. **并发安全**：raw规范ID create去重；新三表普通T+1同日重算，允许中间态。旧全局User创建统计明确由owning应用归Root，普通bulk沿用稳定ID；已有显式外租户/0同ID保持原样，Root用稳定备用ID，备用ID外租户占用则拒绝。mget已见但search未刷新时失败待重试，避免将自己的未刷新记录复制两份。无用户归属投影、CAS、跨表强一致或全量回填；未宣称能抵御未遵守契约的外部并发改写。
4. **信息泄漏**：采集仅ID/状态/时间/版本；不发送正文、附件、工具参数或凭证。用户全局源仅三列，SQL不读UserTenant；Root统计范围不是这些用户本人的租户声明。目标ID冲突检查只读取存在性和查询归属，不读外租户个人字段。所有客户端/业务事实继续使用可信principal或源tenant，未知不能随意归1。
5. **测试覆盖**：本轮后端528通过/27跳过；包括原telemetry/query/模型调用回归、platform_auth全目录、实际新旧登录logger及外围中间件认证链路。旧用户任务/ID边界专项12通过；全局源使用真实SQLite且无UserTenant表。API隔离E2E artifact模式16项在组合中通过。客户端源码未变，沿用先前专项33通过、全套5236通过/11跳过/1原生截图失败的历史证据。本轮未重跑客户端全套。41条AC均有追溯；QA36条保持待执行，真实环境限制见MEDIUM。
6. **代码风格**：82个相对基线变更Python文件格式通过；77个文件Ruff全通过，5个旧文件基线86→84无新增诊断；56个生产Python逐文件arch-guard通过。本轮6个生产Python与4个测试文件均属复评问题范围。客户端14文件仍在企业白名单，JS/.d.ts同步；无新依赖、SQL表/迁移或Gateway统计生产。
7. **文档同步**：D1决策7/数据流/模块职责/对外契约和已知坑同步全局身份统计Root范围、登录bypass、外围认证和ID刷新边界；T060～T067补齐任务、依赖、配对测试及L1记录，77节点DAG无环，增量文件均有归属。41条AC正文未改，QA严格八列36条；release、coverage、manual checklist与validation同步，保留真实环境未执行状态。

## Findings

### 本轮复评修复并重审关闭

- **P1 / 原看板回归**：sync_mid_user_increment直接返回source_unavailable导致预置总用户数/新增用户数停止增长。已恢复原全局User创建数量，由用户领域明确global_identities归Root，不以当前/最早成员关系猜创建租户。真实SQL分页、禁用身份、日期边界、重复补跑、Root游标和ID保护通过；子租户不读取全局表，已有显式外租户记录不被覆盖。
- **P1 / 登录埋点丢失**：新旧密码登录在免检查bypass中未传tenant，公共logger按新安全规则拒绝。complete_password_login与user_login现均传identity.tenant_id；tenant1/6、ambient7/bypass的4项真实logger写入测试通过，未知来源拒绝规则未放宽。
- **P2 / Desktop凭证误拦截**：route有CREDENTIAL但外围中间件未声明凭证归属，旧Cookie导致401/credential_conflict。现仅登记精确POST路径；实际CustomMiddleware/admission/desktop_principal链路覆盖无Cookie、旧固定Cookie、选中平台Cookie，有效bearer均成功，Cookie-only仍401。

### 早期已关闭事项

同步/异步logger各自客户端初始化、ES SDK ObjectApiResponse.body解包、缺tenant且有效dynamic:false时拒绝危险mapping、极端年份日历溢出均保留专项并在本次组合通过；没有重新引入历史回填或弱化租户过滤。

### MEDIUM

- **环境验收未闭合**：真实ES/Redis/Celery/MySQL/DM8/OpenFGA、完整Headless/浏览器、Windows及真实Electron UI未执行。客户端前次全套唯一失败为未改动原生截图路径UnknownVizError，npm ci后已独立复现，但未在干净基线执行完整套件；全分支boundary另有V1.4.0既有个人脚本删除。不能将本地开发与隔离链路标作生产/全门禁验收通过，复验步骤见validation与e2e-checklist。

### LOW

- **既有Ruff诊断**：5个旧文件遗留84项（基线86），包括本轮仅增加两处参数的UserService原有5处中文分号告警；同(code,message)多重集无新增。其余增量与格式/架构门禁通过，未为本次修复重构旧引擎。

## Overall: PASS_WITH_WARNINGS

三项复评实现问题已关闭；无未修复高/中风险实现缺陷。本地开发验证完成，真实环境E2E仍为PARTIAL；采集开关默认false。客户端本轮无修改。未推送、创建PR、合入、部署或进行生产数据操作。

## PR流水线跟踪（2026-12-02）

57f06c8的Frontend Quality在locale产物检查失败。已补官方生成的六份API错误文案产物，新增键仅17020～17025；本地同脚本红→绿、i18n无新漂移、源内容一致及生成输出字节一致及diff检查通过。该轮无后端业务代码变更；原租户/历史/旧看板复评结论继续适用。远端CI和Copilot评审正在后续核验，本报告不将本地通过替代PR最新head的最终合入门禁。

## Copilot三项High修复与本地重审

- raw源、目标分区、管理查询三个入口均在每页消费hits或判空前拒绝timed_out/failed shards；不把不完整200当成功0。分区扫描失败无bulk；raw失败不进行过时ID清理并记录failed；query返回既有依赖不可用503。
- 24项分页矩阵与6项真实SDK/HTTP用例完成红→绿；旧日ID保留，错误摘要可诊断，恢复后普通按日补跑正常。未引入投影、回滚或强一致性；流式前面已写批次按普通T+1保留。
- 本地重审三项已关闭，整体528通过/27跳过；82 Python格式、56生产文件arch、Ruff无新增。77任务/36条待执行QA与D1坑31、数据流错误契约同步，spec41条不变。
- 原三项租户/登录/Cookie修复未变；普通/虚拟/公式/枚举及旧看板回归继续通过。客户端本轮625项核心/专项通过，原生截图基线与PR各1项通过；未重跑客户端全套，也未将其0远端checks算作通过。
- 当前结论为本地PASS_WITH_WARNINGS；最终合入仍以新head远端CI与自动重审核验为准，不能使用38da8a7的CI结果代替下一提交。

## 自动复审新增项：看板管理前缀与模型搜索

High实际路由前缀已修正为/api/v1/telemetry/dashboard；两实际HTTP入口×超管选1/6/普通用户自身6，scope、旧租户1谓词、管理头与上下文恢复全部通过。Medium模型ID/名称缺.text按共享analyzer补齐，保留keyword聚合和现有枚举逻辑。8项反例完成红→绿，受影响文件17项通过，组合含F114管理中间件共576通过/27跳过。没有扩大采集接口的管理范围或取消旧数据兼容。最终云端复审仍待最新修复head核验。
