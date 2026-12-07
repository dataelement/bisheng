# Design D1 评审依据与覆盖记录

- 日期：2026-12-01。
- 对象：[design.md D1](./design.md)，对应用户已确认的 [spec S1](./spec.md)，41 条 AC。
- 方法：执行项目 [sdd-review design skill](../../../.claude/skills/sdd-review/SKILL.md) 的 [24 项清单](../../../.claude/skills/sdd-review/references/design-checklist.md)，并检查 [constitution C1–C8](../../../docs/constitution.md)、[版本契约](../release-contract.md) 与 [design 模板](../../_templates/design.md)。本次是清单自审，不冒称独立多 agent 评审。
- 严格结论文件：[design-review.md](./design-review.md) = `LGTM`。
- 阶段：Discovery/spec 已获用户确认；**D1 待用户设计确认**，无 QA 用例、tasks 或业务实现。LGTM 只说明文档清单通过，不代表功能测试、生产性能、DM8、真机或部署验收通过。

## 1. 证据范围

### 1.1 仓库基线与当前源代码

BiSheng 基线 `21c0c9a0843b497e1c3ca74b2f155b220facab4f`，客户端基线 `25173d401471f6e15e5b8cfe3d1d03d913a8ed24`。核查了：

| 现状结论 | 直接来源 |
| --- | --- |
| raw 字段加 event_name 前缀、timestamp 秒、UserContext 当前无tenant | `common/schemas/telemetry/base_telemetry_schema.py` |
| 普通异步/线程统计、user单键缓存、common直接依赖user repo、mapping只创建不更新 | `common/services/telemetry/telemetry_service.py` |
| middle common mapping覆盖子类、raw误用business ES、四个开源任务、显式start被最新timestamp覆盖 | `telemetry/domain/mid_table/base.py`、`worker/telemetry/mid_table.py` |
| 现有实际token/cache/null、登录session与业务根不同、旧汇总隐藏unknown | `dsh/domain/models/model_call.py`、`dsh/domain/repositories/admin_queries.py` |
| 无 mandatory tenant scope、普通公式并非区间引擎、枚举active user白名单 | `telemetry_search/domain/services/{component,search_engine_service,dashboard}.py` |
| SQL strict scope与后台清理继承bypass、管理资格/目录应用边界、DshRoute错误格式 | `core/context/tenant.py`、`common/dependencies/user_deps.py`、`department/application/directory.py`、`dsh/{admin_runtime,api/responses}.py` |
| 企业白名单、公开hooks选择、JS加载、能力协商/epoch/broker及原Desktop token | 客户端 `AGENTS.md`、`packages/AGENTS.md`、`docs/patch-plugin-contract.md`；企业 `index.js/contract.js/desktop/{credential-broker,enterprise-service}.ts` |
| 17020～17025目前无占用、真实三语言路径、arch-guard是逐文件参数脚本 | `common/errcode/*.py`、`src/frontend/packages/locales/src/api_errors/`、`scripts/arch-guard.sh` |

表内 backend 路径相对 `src/backend/bisheng/`，客户端路径相对其仓库根。源代码核查用于确认设计能落到现有边界，不等于已经运行这些链路。

### 1.2 锁定 Harness 的公开契约

从 npm 下载锁定包时使用 `--ignore-scripts`，对 tgz SHA-512、npm metadata integrity 与客户端 `package-lock.json` 逐一比对一致；仅安全解包读取类型/源码，没有执行第三方包。共12包，版本与完整hash见 [证据JSON](./evidence/design-harness-lock-verification.json)。

| 包 | 已核查的公开接缝 / 限制 |
| --- | --- |
| dsh-session、dsh-agent | Session header origin/parent、fresh seq/inherited count、agent/inbox/inserted、agent/pre-step abort signal；running只有idle/running，不等于有效时间 |
| dsh-api-session-controller | prompt新输入=user，空内容=retry，rpcId/requestId接受去重、复制输入不能成为新请求 |
| dsh-agent-loop | turn/step/assistant/tool事件、执行结束/失败finally边界 |
| dsh-user-approval、dsh-user-questions | 透明waterfall `(request,next)`，agent/callId/signal关联与finally等待结束 |
| dsh-llm-retry | retry计划事件先于delay，retry-started在delay后，可按retryId关联 |
| dsh-tool-subagent | 异步激活/parent delivery；不能只按父Agent running统计子执行 |
| dsh-session-query | `observeSession(...,{projectionMode:'none'})` 提供header、lease需dispose；不需要attach或读取完整events用于采集 |
| dsh-session-telemetry、dsh-session-stats | 现有运行统计是参考，不能直接提供本期的人等候扣除与业务主对话双层union |
| @deepseek-ai/cordis 4.1.0 | `ctx.on(...,{prepend:true})` 和lifecycle清理；不能依赖未核查的priority选项 |

原飞书正文未重新取得（登录限制）；本设计按已确认spec与留存Demo矩阵评审，不宣称已覆盖飞书后续修改。

## 2. 24 项清单

| # | 检查对象 | 结论及依据 |
| --- | --- | --- |
| 1 | 目标1～3句 | PASS；§1两句定义四指标、T+1与租户兼容 |
| 2 | 非目标 | PASS；§1、§8列出人数/复核/自动分类/历史系统/全量回填/强一致机制排除 |
| 3 | 功能特有约束 | PASS；§2说明保证、版本、单位、历史规模与预算 |
| 4 | 全局约束仅引用 + Constitution门禁 | PASS；§2引用C1–C8，应用落点见本记录§3，未发现新增方案违反条款 |
| 5 | 关键决策 | PASS；§3六项，覆盖数据保证、tenant、采集、计算、组织、客户端边界 |
| 6 | 备选/选定/原因 | PASS；六项均有被否备选和选择原因，未把被用户否决机制重新引入 |
| 7 | 重评触发条件 | PASS；每项均注明需求变更/上游变化/实测预算等条件 |
| 8 | 原因有证据 | PASS；引用用户已确认取舍、真实worker/logger/查询路径、锁定公开API及生产规模 |
| 9 | 主数据流 | PASS；§4.1现状表与§4.2图清楚区分raw/mid/SQL、两个ES连接 |
| 10 | 字段/JSON契约 | PASS；§4.4 raw示例/三事件/采集DTO、§4.5三表、§4.8请求响应/预算/NULL |
| 11 | 模块职责双边界 | PASS；§4.9逐个Owner写明做什么、不做什么 |
| 12 | 与spec/实际阶段一致 | PASS；S1是纯What，未包含旧清单假设的spec技术章节；D1明确当前源代码与拟实施，不把目标行为标已实现 |
| 13 | 反直觉事实 | PASS；§5共16项，含login session、fork parent、running、秒字段与cache包含关系 |
| 14 | 每项坑有后果 | PASS；§5“会怎样”列逐项说明漏计/错并/泄露/伪零风险 |
| 15 | 每项坑有落点 | PASS；§5具体文件/函数/normalizer对应§4.9职责 |
| 16 | Outgoing完整 | PASS；§6.1有HTTP、Python seam、ES/DTO、兼容协议与错误码 |
| 17 | Incoming完整及风险 | PASS；§6.2有锁定源格式、认证、组织、SQL/ES/Redis/Celery及外部旧写端；本期无新增系统二进制 |
| 18 | 依赖风险 | PASS；每项都写变化后的影响及应对；外部旧writer保留tenant是部署前置条件，不能由raw字段变更推断完成 |
| 19 | 整体测试策略 | PASS；§7.1区分纯计算、领域、真实任务集成、客户端行为、E2E；未冒充已执行 |
| 20 | 可操作验证路径 | PASS；§7.2含现有两仓命令、拟实现后Celery任务调用、HTTP路径/JSON/角色及临时Profile；修正无参arch-guard空跑问题 |
| 21 | 已知短板及理由 | PASS；§8明确普通丢失、历史支持、组织口径、复杂指标静态适配、暂态差异和预算 |
| 22 | 修订历史 | PASS；D1有日期、初版内容与spec确认触发背景 |
| 23 | 与spec无冲突 | PASS；41条AC追溯见本记录§4；未新增自动分类/持久保证/人数卡片 |
| 24 | tasks实际偏差回写 | N/A；按设计确认前阶段尚无tasks或实现偏差，不能虚构任务状态。后续实现必须更新D1 |

## 3. Constitution Check

| 条款 | 本特性的明确处理 | 结果 |
| --- | --- | --- |
| C1 | 端点→服务→repo；新跨域调用经application DTO；common用户repo旧越层在受影响范围收回，由组合根注入；服务不直接ORM | PASS（设计） |
| C2 | 不增SQL schema；用量导出用SQLAlchemy/既有双DB字段，不用JSON/MySQL专属函数；DM8真实回归列为待验收 | PASS（设计），非DM8运行验证 |
| C3 | 新写tenant可信捕获、cache复合键、源tenant传递；后台逐tenant上下文+strict；ES统一强制谓词与历史default1，禁止当前用户映射回填 | PASS（设计） |
| C4 | 保留board可见/数据集菜单资格；新增使用分析沿用超管/租管，F066先拒绝窄数据scope；不直连OpenFGA、不新部门授权 | PASS（设计） |
| C5 | 复用170模块，17020～25在基线查重并登记预留，计划同步HttpStatus/ClientCode和三语言；无新模块抢号 | PASS（设计） |
| C6 | 仅metadata，凭证留在既有broker/受控传输，日志不含body/内容/工具参数/密钥 | PASS（设计） |
| C7 | 本期不新建前端页面/store请求；企业插件HTTP集中既有传输，dataset配置不混用两个SPA | PASS（设计） |
| C8 | 统计ES/既有SQL/普通任务摘要Redis；客户端队列仅进程内，无backend共享本地文件或磁盘统计账本 | PASS（设计） |

普通任务日期结果摘要只用于截止信息/空日区别：不记录逐业务事件checkpoint，不控制业务写入、不发布版本、不绑定查询快照、不提供一致性保证。这是AC-01/AC-38的数据说明，不能扩成用户已否决的投影进度或恢复协议。

## 4. spec 追溯

| AC | D1落点 |
| --- | --- |
| AC-01、AC-02、AC-03 | §4.4普通队列与失败；§4.5日期重算、独立任务及同步摘要；§4.8freshness |
| AC-04 | §4.3双运行；§4.4功能协商/capture；§4.8未升级/未支持不可用 |
| AC-05、AC-06、AC-07、AC-08 | §4.4可信写与mapping；§4.7只读默认1、显式优先/0不默认、scope不由body接受 |
| AC-09、AC-10、AC-11 | §4.7旧组件/公式/虚拟/枚举统一scope、取消active成员白名单、沿用资格与F066 |
| AC-12、AC-13、AC-14 | §4.5用量完整导出；§4.6实际计量、失败取消与未知；§4.8可用性 |
| AC-15、AC-16、AC-17 | §4.6 I/R/W/O及独立未知/矛盾，不重复缓存写 |
| AC-18、AC-19 | §4.6模型历史ID；§4.8 Token-only模型过滤/拒绝无定义拆分 |
| AC-20、AC-21、AC-22、AC-23 | §4.3公开接受；§4.4提交ID/原始create去重与fresh input；§4.6distinct只数submission |
| AC-24、AC-25 | §4.6同成员根内/跨根二层union，缺根两指标用相同已确认覆盖集合 |
| AC-26、AC-27、AC-28 | §4.3交互/abort/退避/午夜；§4.5overlap/gap扫描；§4.6lane扣除/交集/缺边界 |
| AC-29 | §2/§4.5毫秒字段与统计日；§4.8半开范围/时间归属 |
| AC-30、AC-31、AC-32 | §3决策5；§4.5组织标签；§4.8 DIRECT/SUBTREE、历史/零行、当前全员同一分母 |
| AC-33、AC-34、AC-35 | §4.8全局排序再分页、相对热力/重叠标记、全范围合计/peak与共同口径 |
| AC-36、AC-37、AC-38 | §4.8前期等长、0与NULL、独立请求、严格组合/预算错误 |
| AC-39、AC-40、AC-41 | §1/§4.4/§4.5/§4.6/§4.8：旧调用次数不变、内置T+1不改结算、仅元数据 |

## 5. 自审修正与实际检查

自审中修正了：

1. 未解析根时不能只把片段计入相对小计而排除绝对小计，否则可能出现相对值更大；两项均用相同已确认集合并说明缺失。
2. gap跨日也需按受影响时间相交说明质量；不能仅查询观察日，或将未知范围变成有效时长。
3. 所有注册可读索引需确认tenant字段可索引，不仅给新索引加mapping；冲突应拒绝，避免exists误判旧数据。
4. 实际locale目录是 `src/frontend/packages/locales/`；arch-guard需要文件参数，不能无参空跑；验收命令按真实入口修正。
5. 约34,800成员的零格不能先稠密展开再分页；保留全量排序/峰值语义，用有事实格归约与分页补零控制成本。

本阶段已做的检查：

- 12个锁定包tgz的SHA-512、lock integrity/version匹配；仅源代码检查，没有运行Host或应用。
- 文档数学示例复算：主子重叠600/600、同成员双根1200/600、两成员7200/7200、等待扣除与并行工具、跨日300/300，缓存400/600/200总计1200；500组随机集合验证relative≤absolute和时间切分守恒。此为独立数学核对，**不是业务实现单测**。
- 本次修改文档的相对链接/JSON代码块/八节结构/41条AC追溯/编码一致性与git差异检查（记录随本提交落盘）。

没有执行功能pytest、客户端构建、真实ES/DM8、E2E、真机、压测或生产变更；它们均在设计确认后的任务/验收阶段。
