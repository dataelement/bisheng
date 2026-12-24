# Release Contract — v3.2.0-beta1

> 本文件是版本级领域归属与全局约束的权威来源。
> **所有 spec.md 在动笔前必须先阅读本文件。**
> 3.2 beta1 的其它需求目前写在飞书「3.2 beta1」PRD 中，进入 SDD 时在此追加。
> 助手 PRD 1–4 为 F004-assistant-runtime-skills（版本目录合并时由原独立编号 F001 顺延，AC 与范围不变）；本地部分 32/34 完成，真实环境验收进行中。

---

## 表 1：领域对象归属

| 领域对象 | Owner Feature | 说明 |
|---------|--------------|------|
| 新手引导状态 | F001-onboarding-selfcheck | 引导是否完成、当前步骤 |
| 自检运行与报告 | F001-onboarding-selfcheck | 运行编号、逐项结果、历史报告 |
| 自检账号 `selfcheck_bot` | F001-onboarding-selfcheck | 创建、启用、停用；用户对象本身仍归用户模块 |
| 检查项清单 | F001-onboarding-selfcheck | 检查项编号与验收用例编号的对应关系 |
| Vibe 可信代码部署与默认环境初始化 | F003-vibe-deployment | 复用既有 app_runtime 环境/交付模型；取消默认 Docker 宿主证明依赖 |
| 工作台知识库检索设置 | F002-unified-kb-search | agent 检索的默认条数、条数上限、rerank 候选池、标签展示上限（系统配置 `knowledges.agent_search`） |
| 审批分支「申请人账号」条件、应用发布免审规则 | F004-approval-pass-by-applicant | 审批引擎与应用发布模块本身仍归 v3.0 F025 / F055 |
| 审批分支「指定应用」条件与多条件组合 | F009-approval-pass-by-app | 扩展 F004 的免审规则 |
| 知识库 rerank 模型槽位 | F002-unified-kb-search | `knowledge_llm.rerank_model_id`；系统模型设置本身仍归 llm 模块 |
| 代码执行器脚本时限 | F005-code-execution-timeout | 既有工具分类配置中的 `max_runtime_s` |
| 工具组与企业技能的使用方式（用户自选 / 默认勾选 / 自动启用） | F006-capability-usage-modes | 取代 3.1 beta2 F005 存在工作台「可用工具」配置里的工具使用方式；授权本身仍归 permission.application |
| 用户个人开关的默认值与「已开启」判定 | F006-capability-usage-modes | 开关存储沿用既有 `user-tool-availability` / `user-skill-availability`；默认值由使用方式决定 |
| `search_tools` 按需加载工具 | F006-capability-usage-modes | 日常模式与深度研究共用；开放 API 不提供 |
| 工作台首页推荐案例（开关与案例列表） | F007-welcome-examples-settings | 工作台日常配置的 `welcomeExamples`；自带案例归 `@bisheng/chat` |
| 助手应用的技能绑定与运行上下文扩展 | F004-assistant-runtime-skills | 扩展既有助手服务；不创建另一套助手管理 |
| 工作流助手节点的技能、原件输入与交付变量扩展 | F004-assistant-runtime-skills | 扩展既有节点配置及执行；其他节点规则仍归原工作流模块 |
| 助手会话/节点文件工作区与交付记录 | F004-assistant-runtime-skills | 负责助手侧分配、归属、文件分类、清理与稳定下载接线；复用已有存储能力 |
| 助手技能绑定、工作区与逻辑文件指针三张新增表 | F004-assistant-runtime-skills | 技能绑定归来源应用租户；工作区/文件归执行会话租户；目标字段见 design §4.4，已声明 ORM，109 已建表并验收 |
| 助手配置模型的候选及历史选择兼容 | F004-assistant-runtime-skills | 收敛助手使用方式；模型注册、在线状态、用户可见范围仍归现有模型模块 |
| 助手自动优化模型的配置兼容入口 | F004-assistant-runtime-skills | 保留 assistant_llm.auto_llm 原存储，仅移动界面；退休旧列表 slot 的兼容处理见 design 决策 2 |
| 技能实体、技能包和个人技能所有权 | 现有 Linsight 技能模块（本项只引用） | 本项保存/校验技能引用，不承担技能创建、更新和删除 |
| 会话访问权限、模型可见范围、知识权限 | 各现有业务 Owner / permission.application | 本项经公开应用协议调用，不改统一权限底座 |
| DSH 个人积分账本索引与恢复 | F008-dsh-quota-recovery | [技术设计](008-dsh-quota-recovery/design.md)，沿用现有身份、可见性和权限。 |

## 表 2：跨 Feature 不变量（INV-N）

| ID | 不变量描述 | 涉及领域对象 | 来源 spec |
|----|-----------|------------|---------|
| INV-1 | 自检只能创建、修改、删除名称以 `selfcheck_` 开头的数据和自检账号自己的数据，不修改任何全局配置和真实用户的数据 | 自检运行 | F001 |
| INV-ASST-01 | 助手应用和助手节点统一底座后仍保留原提示词优先级、知识权限、记忆、节点业务能力及对外事件兼容 | 助手/节点/知识/记忆 | PRD 1 |
| INV-ASST-02 | 技能仅显式配置后挂载，不继承工作台默认/自动启用；启动时按真实引用校验存在和启用状态；调用者无需技能可见权限 | 技能引用/运行身份 | PRD 2 |
| INV-ASST-03 | 工作区按会话和助手应用/节点隔离，多轮及跨服务可恢复；输入原件与技能文件不能成为交付文件 | 工作区/交付记录 | PRD 2、4 |
| INV-ASST-04 | 正式交付下载要求登录及会话读取授权；调试只限发起人；稳定入口不依赖已存短期签名 URL | 会话/调试/交付下载 | PRD 2.4、2.5 |
| INV-ASST-05 | 配置候选服从搭建者用户可选模型范围；存量选择和运行者无可见权限不导致错误换模；引用仍受合法租户边界约束 | 模型选择/运行身份 | PRD 3 |
| INV-ASST-06 | 助手 OpenAI 兼容接口保持文字输出；工作流 API 在既有 files 字段交付；评测和全部助手开放 API 使用一次性工作区，助手 WebSocket 开放接口逐轮分配并清理，保留文字历史但不跨轮保留文件；平台/公开应用对话不属于该一次性场景 | API/评测/工作区 | PRD 2、4 |
| INV-ASST-07 | 超长知识检索的完整转存和预览分页同步覆盖日常/深度研究；不借此改变两者其他能力或交付策略 | 检索/上下文预算 | PRD 1.3 |
| INV-CAP-01 | 用户端输入框、`search_tools`、桌面端「工作」模式只使用用户「已开启」的工具与技能（有使用权限，且自动启用或个人开关为开）；开放 API 按调用方使用权限，不看个人开关、不补入自动启用项 | 工具/技能/个人开关 | F006 |

## 表 3：Feature 依赖图

| Feature | 依赖（必须先完成） | 说明 |
|---------|-----------------|------|
| F001-onboarding-selfcheck | 无 | — |
| F002-unified-kb-search | 无（依赖 3.1 的 F004、F028，已发布） | — |
| F003-vibe-deployment | 既有 F054/F086/F009 | 可信开发者与审批边界沿用确认方案，默认不管理宿主防火墙 |
| F004-approval-pass-by-applicant | 既有 F025/F055 | 修订 v3.0 INV-34：应用发布可配置免审，但必须指定申请人账号或身份；错误码沿用审批段 181（新增 18121） |
| F009-approval-pass-by-app | F004-approval-pass-by-applicant、既有 F025/F055 | 再次修订 v3.0 INV-34：免审分支可以只指定应用；错误码沿用 181（新增 18122） |
| F005-code-execution-timeout | 既有沙箱 F068/F086 | 后端和 Runner 一起交付退出确认协议 |
| F006-capability-usage-modes | 既有 3.1 beta2 F005、capability-center、tools-skills-authorization | 修订 F005 工具与技能使用方式的存储位置和技能使用方式；保持 INV-ASST-02（助手技能不继承默认/自动启用） |
| F004-assistant-runtime-skills | 既有助手/工作流执行和发布适配 | 保留调用身份、事件与输出变量 |
| F004-assistant-runtime-skills | Linsight agent_factory、WorkspaceBackend、context_budget、技能存储 | 复用底座能力，助手能力边界另行设计 |
| F004-assistant-runtime-skills | 工作台 direct_attachments、模型候选及配置 | 统一附件处理/模型来源，不复制独立清单 |
| F004-assistant-runtime-skills | chat_session / permission.application / MinIO | 会话鉴权、分布式文件持久化及清理 |
| F008-dsh-quota-recovery | DSH 用量投影、Redis ≥7、既有个人额度规则 | 发布前完成 SQL 字段迁移与离线索引回填校验。 |

## 已分配模块编码（MMMEE）

| 模块编码 (MMM) | 模块 | Owner Feature |
|----------------|------|---------------|
| 282 | 新手引导与系统自检（`common/errcode/selfcheck.py`，28201–28205） | F001-onboarding-selfcheck |
| 104（既有模块扩展） | 助手运行/技能/附件（10426–10430） | F004-assistant-runtime-skills |

---

## 变更历史

| 日期 | 变更内容 | 影响范围 |
|------|---------|---------|
| 2026-12-09 | 新建；登记 F001 | F001 |
| 2026-12-09 | F001 分配错误码模块 282 | F001 |
| 2026-12-10 | 登记 F002；001 已合入发版线，本行起直接在发版线版本上追加 | F002 |
| 2026-12-11 | 登记 F003 Vibe 部署简化；历史宿主隔离承诺按新规格调整，保留业务与数据保护 | F003 / F054 / F086 / F009 |
| 2026-12-12 | 登记 F004；修订 v3.0 INV-34（应用发布免审须带账号或身份条件），18119 改义、新增 18121 | F004 / F025 / F055 |
| 2026-12-10 | 基于 beta1 8d91a3d309 建立 F004 需求发现契约草案 | 只登记 PRD 1–4；待确认，不代表实现完成 |
| 2026-12-11 | 用户确认需求发现范围及建议口径，建立正式规格待确认稿 | 不更改范围；未开始设计和实现 |
| 2026-12-11 | 按用户要求修复规格复评问题，明确助手 WebSocket 开放 API 逐轮一次性工作区及存量模型候选例外 | F004 AC-41、AC-42、AC-46、AC-51；评审通过后进入技术设计 |
| 2026-12-11 | 技术设计登记三表、引用/工作区归属和拟用错误码 | 技术方案待设计确认，未实施 |
| 2026-12-11 | 记录技术设计确认及本轮复评待修订状态 | 执行器回传/发布、技能路径/同名发现、文字工具协议存在设计缺口；本轮不更改业务不变量 |
| 2026-12-11 | 用户授权修复三项设计问题，D2 复评 LGTM，生成 QA 和任务并复评通过 | 技术方案补齐统一回传、包路径/同名兼容和协议选择，补清公开上下文/租户清理接线；不改变七条业务不变量，尚未实施 |
| 2026-12-11 | 本地实现与 D3 同步完成；32 项本地部分完成，真实基线/验收保留待办 | 七条不变量和已确认 AC 不变；未提交、未推送、未部署，证据见 F004 validation |
| 2026-12-15 | 合并助手 PRD 1–4 实现与最新 beta1；保留审批、脚本时限及技能权限修复，完整 Feature slug 区分并行分配的 F004 | 助手 / 审批 / F005；验收限制见助手 validation/progress-20261215.md |
| 2026-12-17 | 登记 F006 工具与技能使用方式与按需加载（规格待确认） | F006 / 3.1 F005 / capability-center |
| 2026-12-18 | 登记 F007 工作台首页推荐案例可配置（问题修复，非产品需求：原案例文案写死且固定展示） | F007 / 工作台日常配置 |
| 2026-12-18 | 登记 F008 DSH 额度并发热修与按用户恢复 | F008 / DSH 积分与用量投影 |
| 2026-12-18 | 登记 F009；再次修订 v3.0 INV-34（可只按应用免审），分支支持多条件，新增 18122 | F009 / F004 / F025 / F055 |

F004 实现与验证：[技术设计](004-assistant-runtime-skills/design.md)、[任务](004-assistant-runtime-skills/tasks.md)。真实验收在用户指定 109 独立部署进行，其它 Feature 数据和自检保护边界不变。
