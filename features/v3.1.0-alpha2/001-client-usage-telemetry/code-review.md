# Code Review Report

**Feature**：alpha2 F001 客户端使用分析埋点与数据查询。
**日期**：2026-12-02。
**Review scope**：双仓本地实现及SDD文档；结合公共/HTTP Root审查、三条Owner任务回执、对Root及T+1的独立只读审查与最终分层回归。
**Base branch**：BiSheng feat/3.1.0-alpha2（21c0c9a0843b497e1c3ca74b2f155b220facab4f）；客户端V1.4.0（25173d401471f6e15e5b8cfe3d1d03d913a8ed24）。
**Changed files**：BiSheng 98；客户端14（配套提交f72e1686e2324cfad39e9d9e97580152443707e4）。不含node_modules、临时日志、dist或原工作区未提交内容。

## Summary

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 1 | 0 | PASS_WITH_WARNINGS |
| Code Style | 0 | 0 | 1 | PASS_WITH_WARNINGS |
| Docs Sync (design.md) | 0 | 0 | 0 | PASS |

## 七维复核依据

1. **边界条件**：严格v1元数据与bounded JSON；UTF8/重复键/非法身份/数量、ID和安全时间限制；闭合区间与gap分开，根缺失两种时长共用确认集合。Token缓存未知独立，不截负数掩盖矛盾；计算预算在IO前或有界扫描时拒绝，全范围计算后稳定分页，空页/空分母/null有专项测试。
2. **权限与认证**：CREDENTIAL采集仅可信Desktop principal注入tenant/user；固定管理查询沿用认证+超管/租管，F066窄scope先于管理员快捷路径拒绝；旧board visible与数据集资格保留。所有查询、公式子分支、静态adapter及枚举内部scope强制AND，无法被可编辑filter覆盖。missing/null只归1，0非missing，历史不经active成员白名单；独立拒绝测试使用普通/窄scope角色。
3. **并发安全**：新raw create规范ID、409去重；普通T+1稳定doc_key、同日完整重算、bulk成功后清过时ID，失败可补跑；明确不提供并发重算/跨表原子快照。缓存按tenant/user，调度前捕获tenant；同步与异步client独立初始化。worker可信header与payload一致、逐tenant scope恢复。内置dataset unique竞态由owning repository rollback/read winner。客户端队列/operation/账号世代隔离，不把旧turn或迟到resolve结果归新账号。
4. **信息泄漏**：只发版本、ID、状态、时间；不发正文/附件内容/工具参数/凭证，日志仅原因和计数。三类DTO拒绝额外身份；错误响应使用项目代码不输出SQL/堆栈；源tenant来自事实/可信principal，不查用户历史映射。共享Host foreign/未知活动fail closed，不用Host凭证代发其统计。
5. **测试覆盖**：后端280通过/27跳过；客户端专项33通过，最终全量5236通过/11跳过/1原生截图失败。新增API隔离E2E在真实DTO/logger/ES SDK/SQL导出/reducer上闭环，包含10个artifact模式case。真实auth/目录/Redis/ES服务/Celery/MySQL/DM8及真机验收未冒称通过，见下述MEDIUM及e2e-checklist。41条AC有专项/链路或环境手动清单追溯，QA32条执行状态仍待执行。
6. **代码风格**：51个生产Python文件逐个arch-guard通过；72个变更Python格式全通过；68个文件ruff全通过，4旧文件基线诊断81→79无新增。客户端14文件均属企业增量白名单、JS+.d.ts同步，无Host/public插件/patches改动。无新依赖/SQL表或迁移，common反向用户domain读取已移出；各源导出通过owning application/repository。
7. **文档同步**：D1当前快照覆盖实际事件/三表字段、scope、两API、错误码、settings、任务入口及module职责；记录subagent委派user形状、单Host账户边界、挂载物理tenant、SDK.body、双client初始化、dynamic:false安全预检、旧end秒转换、已有安装dataset初始化等反直觉事实。原spec 41条AC正文未改；Discovery/release/研究稿入口状态同步，任务文件覆盖全部增量，修订历史已更新。

## Findings

### 已修复并重审关闭

- **HIGH / 并发与采集**：共享mapping-ready使先异步后同步（或反序）写入拿到None客户端，普通埋点丢失。已在两路先初始化各自client，再返回mapping-ready；双顺序测试通过，独立重审确认。
- **HIGH / 实际客户端契约**：ES SDK ObjectApiResponse并非Mapping，原dict替身掩盖mapping预检失败。logger/raw/base改为先解包body，实际SDK transport的全链测试通过。
- **HIGH / 租户隔离**：缺tenant且有效dynamic:false时直接补mapping，不能证明旧_source显式值已被索引。三条路径均在PUT前拒绝危险schema；内对象显式dynamic:true可覆盖根，已有可索引字段继续允许。14项独立复验通过；无回填或源文档改写。

- **MEDIUM / 日历边界**：合法ISO形状的极端年份可在UTC/Shanghai转换、完整日分桶或前期计算时OverflowError。DTO在任何查询IO前验证完整所需日历范围；6个反例先红后绿，16项输入/HTTP专项通过，最终组合280通过。

### MEDIUM

- **环境验收未闭合**：客户端完整回归唯一失败是未改动原生截图路径UnknownVizError，已在npm ci后独立复现，但未在干净基线运行全套；全分支boundary另有V1.4.0既有个人脚本删除。真实中间件、DM8、完整Headless/浏览器、Windows及真实Electron UI未执行。本地源码可交接测试，不能据此标生产/全门禁验收通过；详细命令、证据和清单见validation/e2e-checklist。

### LOW

- **既有Ruff诊断**：4个旧文件遗留79项（基线81），无新增诊断多重集；按已修改文件执行格式，未为本特性重构整套旧组件引擎。新代码、其余变更文件及架构门禁通过。

## Overall: PASS_WITH_WARNINGS

无未修复高风险或中风险实现缺陷；本次范围为本地开发交付。真实环境E2E状态PARTIAL，仍按清单测试后才能作发布验收。采集开关默认false；旧全局User增量缺可靠source tenant时明确跳过/诊断、已有ES保留，该限制已在design/validation披露。未推送、创建PR、合入、部署或生产回填。
