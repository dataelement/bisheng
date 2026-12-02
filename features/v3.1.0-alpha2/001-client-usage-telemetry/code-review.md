# Code Review Report

**Feature**：alpha2 F001 客户端使用分析埋点与数据查询。
**日期**：2026-12-02。
**Review scope**：两仓完整特性及本轮复评修复。前次只读复评的NEEDS_FIX（2个P1、1个P2）逐项关闭；本轮由主Agent复核实际文件、配对反例和组合回归，未新增并行审查者或宣称独立二次背书。
**Base branch**：BiSheng feat/3.1.0-alpha2（21c0c9a0843b497e1c3ca74b2f155b220facab4f）；客户端V1.4.0（25173d401471f6e15e5b8cfe3d1d03d913a8ed24）。
**Changed files**：BiSheng 115；客户端14（配套提交0a5d1dd9，含Host准入及关闭旧turn隔离修复）。不含node_modules、临时日志、dist或原工作区未提交内容。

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
5. **测试覆盖**：后端602通过/27跳过/0失败；原隔离/旧看板/登录/平台凭证回归及本轮实际管理路由、模型搜索契约、F114管理路径均通过。最新客户端公开样本交服务端原始DTO验证后等量平移，API/SDK隔离E2E16项通过。客户端全套5260通过/11跳过/1原生时序失败，57项埋点专项通过；未改动原生输入基线与当前串行各2通过；Node24 typecheck、Desktop build/Web pack及分发输入验证通过。41条AC可追溯，39条QA保持待执行。
6. **代码风格**：83个变更Python格式通过，78文件Ruff通过，5旧文件86→84无新增；56个生产文件逐文件arch通过。客户端仍14个企业白名单文件，本轮无公共API/类型变化，无新依赖、SQL表/回填或Gateway统计生产。
7. **文档同步**：D1坑32～34明确世代/owner、实际看板路由、模型.text；97任务/L1与DAG、44条八列QA、coverage/validation同步。41条确认AC未改，保留真实环境和云端不可用边界。

## Findings

### 本轮复评修复并重审关闭

- **P1 / 原看板回归**：sync_mid_user_increment直接返回source_unavailable导致预置总用户数/新增用户数停止增长。已恢复原全局User创建数量，由用户领域明确global_identities归Root，不以当前/最早成员关系猜创建租户。真实SQL分页、禁用身份、日期边界、重复补跑、Root游标和ID保护通过；子租户不读取全局表，已有显式外租户记录不被覆盖。
- **P1 / 登录埋点丢失**：新旧密码登录在免检查bypass中未传tenant，公共logger按新安全规则拒绝。complete_password_login与user_login现均传identity.tenant_id；tenant1/6、ambient7/bypass的4项真实logger写入测试通过，未知来源拒绝规则未放宽。
- **P2 / Desktop凭证误拦截**：route有CREDENTIAL但外围中间件未声明凭证归属，旧Cookie导致401/credential_conflict。现仅登记精确POST路径；实际CustomMiddleware/admission/desktop_principal链路覆盖无Cookie、旧固定Cookie、选中平台Cookie，有效bearer均成功，Cookie-only仍401。

### 早期已关闭事项

同步/异步logger各自客户端初始化、ES SDK ObjectApiResponse.body解包、缺tenant且有效dynamic:false时拒绝危险mapping、极端年份日历溢出均保留专项并在本次组合通过；没有重新引入历史回填或弱化租户过滤。

### MEDIUM

- **环境验收未闭合**：真实ES/Redis/Celery/MySQL/DM8/OpenFGA、完整Headless/浏览器、Windows及真实Electron UI未执行。客户端26e069ab完整回归曾通过；最新迟到修复全套5260通过/11跳过/1原生拖拽时序失败，相关输入与基线一致且串行基线/当前各2通过；历史截图失败记录保留，全分支boundary仍有V1.4.0既有个人脚本删除，且该目标分支无云端checks触发。不能将本地开发与隔离链路标作生产/全门禁验收通过，复验步骤见validation与e2e-checklist。

### LOW

- **既有Ruff诊断**：5个旧文件遗留84项（基线86），包括本轮仅增加两处参数的UserService原有5处中文分号告警；同(code,message)多重集无新增。其余增量与格式/架构门禁通过，未为本次修复重构旧引擎。

## Overall: PASS_WITH_WARNINGS

原三项复评及本轮自动评审的7项High/4项Medium实现问题均由配对回归关闭；另1项Medium能力热刷新要求与既有契约不符，记录为不适用，本地重审无未处理有效实现缺陷。两仓本地验证完成，已推送PR #2853/#212；最终云端与合并状态另在PR核验。真实环境E2E仍为PARTIAL，采集开关默认false，未部署或进行生产数据操作。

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

## 最终本地复核与自动复审边界

客户端High内部续跑归属已修复，16配对用例、完整5253通过、typecheck/build/web pack与8份分发输入逐字节验证通过；后端新增High路由与Medium映射也已修复，组合576通过，最新跨仓E2E16通过。原三项ES High在上一自动复审已确认解决，真实路由线程随3968f01自动标记Resolved；源码/测试/SDD一并复核，无新增已知实现问题。

3968f01的GitHub CI已显示1项成功。Balanced自动复审遇到账户quota不足，已依页面建议请求Lite；不能把额度失败/请求发出标成自动成功，最终状态随PR描述更新。客户端目标V1.4.0无配置CI，完整upstream边界有基线既有失败，均不通过改门禁来规避。未更改付费配置或分支保护。

## Lite补充问题闭合与最终增量复核

后端cursor完整性/403错误类型/全响应指标格预算/混合日空值均通过先红后绿，三个受影响测试文件75通过、整体602通过/27跳过。响应格预算以真实序列化MetricValue计数校验N-1拒绝/N允许，保留全量row_totals与前期/人均合同。客户端闭合旧turn marker，根缓存淘汰后迟到model/tool不串新账号，当前正常retry不受closed marker影响。44 Hook/57专项通过；完整5260通过/11跳过/1原生输入时序失败，未改动输入的基线/当前串行各2通过，完整失败未被隐去。构建/离线包与8份入口/声明均验证。

能力轮询Medium不适用：原f72说明和实现为连接建立协商，30秒读当前账户/既有broker状态；运行变更需现有元数据刷新或重新登录，并非承诺30秒远程热探测。D1同步该边界，未扩业务。

97任务/L1、44条待执行QA、41条未变AC和质量门禁同步。最新修复差异由主Agent本地逐项复核，未声称最后源码被自动批准；所有已收到的有效自动意见均有修复和复测证据。最终合入按PR当前实际CI与冲突状态核验，保留真实环境、客户端0 checks与既有全分支boundary限制。
