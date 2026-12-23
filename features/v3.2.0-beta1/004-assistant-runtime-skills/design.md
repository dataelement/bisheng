# Design: 助手运行统一、技能交付、模型选择与文件上传

> 2026-12-14 用户最新确认：仅原生工具调用；既有 Calc 与问答效果优化暂缓；本轮免 DM8 实测但遵循双库规范；主 API/工作流 Worker 连接沙箱后继续功能 E2E。该口径覆盖下文历史文字协议及本轮质量/DM8 门槛。
**关联**：[spec.md](./spec.md) · [release-contract.md](../release-contract.md) · [discovery.md](./discovery.md) · [test-cases.md](./test-cases.md) · [tasks.md](./tasks.md)  
**版本**：v3.2.0-beta1 / F004-assistant-runtime-skills  
**最后更新**：2026-12-15

**状态**：D2 已确认，D3 已同步实现；2026-12-15 用户授权合并到最新 beta1。109 已验收后端 `fa005c3322`、前端 `3b02efc1c4`，证据与剩余页面场景见 [当前进度](./validation/progress-20261215.md)。本次合并另行接入目标分支的工具参数校验与 F005 脚本时限；这部分执行本地定向回归，尚未重新部署 109。T003 质量比较按用户指令暂缓，T034 剩余协作配置/完整画布页面矩阵保留待办，DM8 本轮免实测，不宣称全部 E2E 完成。

**证据基线**：开发基线 `8d91a3d309097531d9d1c77ee085dd541ef5b74a`，已集成目标 `41f352c098`，本次以 `3586288408dd4e132fc2cf80ec83f916448c3879` 为合并基线；推送状态以本次 Git 交付记录为准。§4.1 描述升级前行为，其余章节描述当前实现；实际镜像/组件结果另行记录。独立 Python 3.11 环境按 uv.lock 验证 deepagents 0.7.39、langchain 1.5.0、langchain-core 1.8.1；主工作区旧 0.6.12 环境不作本特性证据。

## 1. 目标与非目标

复用深度研究的图执行、文件、技能、压缩和工具结果预算能力，统一助手应用与工作流助手节点的运行，同时保持它们原有的调用身份、知识权限、记忆和输出协议。建立可跨节点恢复、可鉴权下载、可清理的助手文件工作区。

非目标沿用 spec：不实现 PRD 5–7，不重做技能管理，不保留交付文件历史版本，不切换助手到任务模式计费；日常/深度研究仅同步超长知识检索处理，不改变其其他能力与产物策略。

## 2. 关键约束

全局约束引用 [constitution C1–C8](../../../docs/constitution.md)，编码及验证命令引用 [后端规则](../../../src/backend/AGENTS.md)、[前端公共规则](../../../src/frontend/AGENTS.md)、[Platform 规则](../../../src/frontend/platform/AGENTS.md)、[Client 规则](../../../src/frontend/client/AGENTS.md)，不另写一份全局规范。

本特性额外约束：

- 助手的模型可由搭建者选择、由不可见该模型的应用使用者运行；不能调用会重新按使用者候选过滤模型的日常/深度研究业务入口。
- 助手只有已配置业务工具、技能、文件工具及适用的记忆工具；不能因框架默认值增加提问、子代理、规划或导出工具，也不能附加日常/研究角色提示词。
- 正式会话和调试跨轮共用工作区；评测和全部助手开放 API 逐次独立，WebSocket 开放 API 逐轮分配。通信协议是 WebSocket 不足以决定工作区类型。
- 同名覆盖意味着历史卡片指向当前内容。日常模式现有的回答文件快照复制策略不适用于本助手特性。
- 下载入口长期有效不等于公开对象地址长期有效。授权和文件指针每次请求重新检查；被删除会话立即失去文件访问权，物理清理由可重试任务完成。
- 新建工作区只登记元数据；未写文件不创建占位对象。工作区文件不走租户配额扣减，上传仍执行单文件大小限制。
- 测试和发布环境使用本分支锁文件。需要真实模型、执行器、MinIO、多节点及 MySQL/DM8 的验证不可用时，明确记录未验证，不以本机静态检查代替。

## 3. 方案对比与选定

### 决策 1：共享内核组件，显式组装助手图

- **备选**：A. 直接调用现有 `create_linsight_agent(profile="direct")`；B. 在同一 Linsight 图工厂增加面向助手的组装函数，使用同一 DeepAgentState 和中间件；C. 保留两套旧助手执行器。
- **选定**：B。在 `linsight/domain/services/agent_factory.py` 提供 `create_assistant_agent`，接收业务侧已验证的模型、工具、backend、提示词和上下文预算；用 `langchain.agents.create_agent` 显式组装深度研究所用的中间件与 `DeepAgentState`，由相同的 LangGraph 图执行工具循环。该函数不处理助手业务鉴权、不创建 Linsight 任务记录。
- **原因**：现有工厂 `_resolve_model` 会检查使用者候选、使用 Linsight 温度和应用类型；direct 仍挂载提问、子代理和导出工具。deepagents 0.7.39 高层 `create_deep_agent` 即使传空子代理列表，也可能依据 provider profile 自动创建默认子代理。直接调用底层同一图组装入口可保留文件/压缩能力并避免更改进程级 provider profile，影响并发的日常/研究运行。C 无法实现统一压缩与文件语义。
- **何时重新考虑**：上游高层工厂提供隔离到单次组装的完整能力配置，且能在真实图测试中同时证明工具集合、系统提示词和计费不变时，才将薄组装函数合并；不为复用函数名称引入全局 profile 切换或第二套业务执行器。

助手图从外到内依次保留：`BishengSummarizationMiddleware` → 现有模型容错/工具循环限制 → `_workspace_file_tools` → 二进制读取保护 → 工具结果预算 → 显式技能说明/适用记忆注入 → 非法工具调用修复。直接实例化已有压缩中间件，不依赖 `_summarization` 在 provider 未识别时返回空列表的分支。框架内置文件工具只开放现有六项 `ls/read_file/write_file/edit_file/glob/grep`；不增加默认 `execute/delete`。最终绑定工具集合必须在测试中断言，不能只在提示词里禁止。

系统提示词直接以搭建者原文开始；其后追加实际绑定的工具、技能路径、文件使用说明及已有适用的记忆内容。保留引用处理，禁止调用 `_build_direct_system_prompt`、`_build_linsight_system_prompt`、`with_base_prompt` 和 `_with_custom_system_prompt` 的角色包装。原提示词对开场白、引导问题、自动优化的处理仍由各自入口负责。

### 决策 2：模型候选与运行准入分开，自动优化配置只移动入口

- **备选**：A. 全部运行按工作台候选重新选择；B. 编辑时验证新增选择，运行时验证存量合法引用，独立构造模型。
- **选定**：B。新增/改选复用 `dsh/domain/services/model_catalog.py:visible_workbench_models` 及显示名称投影，在应用/工作流目标租户下计算搭建者候选。创建默认值取同一返回序列首项。运行继续经过助手/工作流既有资源引用准入，按原 model ID、温度、应用类型、责任人构造 `LLMService.get_bisheng_llm(..., admin_selected=True, streaming=True)`，不再依赖助手模型列表；开放接口是否聚合非流式响应仍由原入口决定。
- **原因**：`models` 配置项承载显示名称等元信息，并非完整候选白名单；只读取其数组会遗漏可用模型。现有 Linsight `_resolve_model` 又会按使用者过滤，不符合 AC-53。候选为空只影响新建/改选，不能影响其他搭建者已选的合法在线模型。
- **何时重新考虑**：统一模型模块提供同时区分配置者与运行者的已验证应用模型端口时，助手改为调用该端口；不改变当前可见性例外和租户边界。

「助手画像自动优化模型」页面组件移动到 WorkbenchModel 的其他模型区，底层继续使用 `assistant_llm.auto_llm` 和已有按 slot 读写的模型默认配置服务，不搬迁数据、不设新 YAML 开关。原 `assistant_llm.llm_list` 保留为兼容数据，不再作为候选、运行参数或真实使用关系的来源；模型删除/引用检查同步使用有效 slot。`default_reference_extractor.py` 对该 key 只保留 `auto_llm.model_id`；针对旧投影提供默认只读、按明确 tenant_id 执行的 `refresh_assistant_model_references.py`，由 resource_reference Owner 的 `source_sync.refresh_root` 端口承接，不直接改其表或在 Alembic 中回填，不把陈旧列表当作助手运行依赖。重建保持原配置值及其他四类模型默认源不变，升级验收需覆盖不手工重存配置就能运行旧助手、使用自动优化和删除旧列表中已无真实用途的模型。保存自动优化配置通过原配置事务维护真实引用，不用空值覆盖未修改项。

2026-12-14 按用户明确修订：助手与日常模式、深度研究统一使用原生工具调用，不再支持文字 Action/Observation 协议。`create_assistant_agent` 直接接收原 `BishengLLM` 并交给同一图的原生 `bind_tools`，删除 `assistant_model_protocol.py`，不再按 SDK 的 `tool_calling` 声明选择第二条协议，也不解析普通答案中的 Action JSON。已保存的 ReAct/function call 配置仅作历史配置保留，不影响统一运行路径。

工具调用及结果保持原生 AIMessage/ToolMessage 配对，仍经过原模型计费、遥测和共享压缩/工具修复中间件。供应商拒绝原生工具请求时沿用共享错误处理，不切换文字协议或静默更换模型。不支持原生工具的模型不再由本功能补充文字工具执行能力。测试覆盖声明 True/False/缺失时均传原生工具、原生工具真实执行与历史配对、Action 文本不执行、拒绝请求不进入文字回退，以及存量执行模式字段不改变记忆行为。

2026-12-15 集成目标分支的 `507f8c6998` 时，将旧 `ToolNode.awrap_tool_call` 的参数处理迁到 Linsight 的 `AssistantToolCallMiddleware`，只挂载在助手图。公开 schema 可无歧义解包多余的 `arguments`，业务同名字段和开放 schema 保留；连续无效参数停止，工具执行错误继续传播。`create_agent` 默认参数错误会回显入参，因此在可信状态注入之前校验公开 Pydantic schema，不校验或接受客户端提供的注入字段。日常/研究中间件不因此改变。

### 决策 3：技能按真实 ID 和原所有者绑定，每轮读取当前包

- **备选**：A. 按技能名称保存并调用现有候选批量挂载；B. 保存明确 ID/所有者引用，仅装载所配置技能。
- **选定**：B。助手应用使用绑定表；节点保存等价的结构化绑定到现有节点配置，并在同一绑定表以 `workflow:<workflow_id>` 名空间登记服务端验证过的归属。配置摘要不能代替该记录；运行须核对 ID/kind/owner。删除节点选择只清当前配置，旧版本使用的已验证绑定保留；跨租户复制必须重新验证。首次选择时后端校验技能候选并生成名称/归属快照；运行时以 ID、应用租户及原个人所有者查询当前 enabled/content_hash，不检查使用者的个人可见性。
- **原因**：现有 `materialize_session_skills(user_id=...)` 会复制全部候选并可按名称让个人技能覆盖租户技能；其快照还可能阻止复制更新后的包。这些行为与「仅配置技能」「协作者保留他人个人技能」「下轮立即使用新内容」冲突。
- **何时重新考虑**：技能模块提供按已验证绑定精确装载的应用端口后，把装载实现收回技能 Owner；绑定 ID、原所有者及失效文案不变。

提供 `linsight/application/assistant_skills.py` 端口，提供「配置候选」「验证新增绑定」「按绑定解析运行快照」「按快照精确装载」；实现内部使用其 Repository 和 SkillStore，不在助手 Service 写技能 ORM。运行前完整验证集合，再装载，任一失效即终止；包读取/校验失败与技能删除区分，不静默丢弃失败项。

包的稳定身份路径改为 `skills/by-id/<skill_id>/<name>/`，保留原包字节、frontmatter 名称和 content_hash，不做脚本/正文字符串替换。使用薄 `AssistantSkillsMiddleware`，直接接收技能 Owner 已验证的绑定快照，按 skill_id 输出独立目录项（名称、归属、ID、完整 SKILL.md 路径），复用现有说明格式而**不调用 SDK 按 name 去重的技能发现流程**。同名个人/租户技能均保留；未知或未配置 ID 不进入目录，也不因 frontmatter 的 allowed-tools 自动扩大最终工具集合。

为兼容原包里的 `/skills/<name>/references/...` 和 `skills/<name>/scripts/...`，增加只读虚拟别名：本轮配置中名称唯一时，`skills/<name>/` 指向对应 ID 包；模型文件工具和执行器复制入区使用同一别名表。若名称重复，文件工具对无 ID 的歧义路径返回包含已配置 ID/完整路径的工具错误，模型可按完整 by-id 路径读取，不按加载顺序任选一个包。SDK 的目录名称校验不作为重命名原包的理由。

代码执行器在**助手专用工具实例**上增加可选 `skill_id` 参数（不是全局修改工具 schema）：唯一名称可省略；执行同名分支时必须指定已配置且本轮验证通过的 ID，否则返回可修正的工具结果并不执行代码。每次代码调用构造独立只读技能视图，把选中分支映射回包原有 `skills/<name>/`；其他名称唯一的包正常可见，其他有歧义的分支不暴露到该执行视图。不同分支分别调用，不能靠共享的“最后读取技能”状态决定别名。复制/挂载、回传前的路径检查及 finally 撤销均按本次调用快照执行，既不创建宿主绝对路径别名，也不改变其他并发运行。这样原包内部固定路径可直接执行，且不会把一个 ID 静默替换为另一个同名包。

只读限制覆盖 by-id 路径、虚拟别名及执行器视图；每轮替换本轮技能视图，不沿用历史包。运行日志记录 skill_id、原所有者、content_hash、实际目录与本次执行选择，前端仅展示获准的名称/状态，不泄露他人技能包内容或密钥。否决仅给目录加后缀以及批量改写包内容：前者破坏现有固定路径且不能修复 SDK 去重，后者会改变用户脚本语义及内容校验；技能 Owner 将来提供 ID 感知的标准运行视图时再收回这层适配。

### 决策 4：工作区有持久归属，写入按运行隔离后发布

- **备选**：A. 直接复用进程本机目录或可变 MinIO 前缀；B. 每轮复制整个工作区快照；C. 已提交文件指针加本轮私有写入层。
- **选定**：C。工作区元数据/文件指针保存在 SQL，字节保存在 MinIO。本轮读「已提交视图 + 自己的写入」，写入 `assistant-workspace/<tenant>/<workspace_id>/runs/<run_id>/...`；结束时以运行租约版本在一个事务中发布当前文件指针。`AssistantWorkspaceBackend` 复用 WorkspaceBackend 的文本/二进制/路径行为，覆盖对象读取、列举和写入寻址，避免全量复制。
- **原因**：可变对象路径只有 SQL 锁不足以阻止已超时进程迟到写入；写后再检查锁也无法还原已覆盖内容。私有对象使旧运行最多留下不可达垃圾，无法覆盖当前指针或复活已关闭工作区。全量快照对不设容量上限的工作区引入每轮无条件复制。
- **何时重新考虑**：底层工作区提供带条件发布的版本化对象视图，或测得每轮 SQL 清单读取成为瓶颈时，在相同归属/发布接口下优化；不改成机器本地真相。

### 决策 5：沿用消息文件结构，文件身份独立于消息和对象版本

- **备选**：A. 将对象临时签名 URL 存进消息；B. 每条回答复制独立文件；C. 消息保存稳定 file_id 与鉴权入口，文件指针按逻辑位置更新。
- **选定**：C。逻辑文件身份为 `(workspace_id, batch_key, normalized_path)`；覆盖同一位置更新当前 object_key/content_hash，file_id 不变。旧消息卡片下载当前内容，预览缓存随 content_hash 失效。不同批次的同名文件因 batch_key 不同而不覆盖；同一批次跨轮继续使用相同逻辑位置。
- **原因**：A 无法满足历史链接有效期；B 是日常模式已有 `copy_answer_files` 的快照语义，与本规格同名覆盖不同。批次身份需同时体现在清单、输入视图和输出变量中，不能仅按文件名归属。
- **何时重新考虑**：用户明确要求历史文件版本后另行修改 spec；不能只在存储层悄悄保留版本并改变卡片含义。

### 决策 6：保留入口适配器，业务编排集中在助手运行服务

- **备选**：A. 将所有入口切到日常模式 Redis 事件协议；B. 共同调用助手运行服务，保留旧回调和传输适配。
- **选定**：B。AssistantAgent 保留为既有调用者的兼容门面；应用、节点、评测、OpenAI 和 WebSocket 入口共同调用 AssistantRuntimeService。异步入口使用同一 `execute(...)`，同步工作流在 worker 线程入口使用受控同步桥接调用同一异步实现，不在已运行的 API event loop 上执行 `asyncio.run`。
- **原因**：更换事件协议会影响旧前端、节点批量/输出变量、停止、记忆信号和已有开放集成。已有 `common/chat/client.py` 携带多种入口的对话处理，不能仅看 chat_id 是否为空推断调试或一次性模式。
- **何时重新考虑**：所有消费者另行确认统一事件迁移后再移除适配；此次不做跨应用事件重构。

共同服务接收经入口验证的 source_channel、会话主体和目标，不让客户端选择运行模式、tenant_id 或权限身份。`common/chat` 只调用注入的执行端口及返回 DTO；新增业务行为置于助手模块，不往 common/core 增加 domain/API 反向导入。现有记忆 `begin_turn/finish_turn/end_turn`、引用收集和 tool-call/result 成对持久化保留，节点的记忆语义不扩展为助手个人记忆。

## 4. 系统现状与目标流程（接手必读）

### 4.1 已核实的基线

| 现有入口/模块 | 当前行为 | 本次修改位置 |
| --- | --- | --- |
| `api/services/assistant_agent.py:init_llm/init_agent/run/astream` | 依赖助手模型列表，按 ReAct/function call 组装，处理记忆与引用 | 保留门面、记忆/引用契约，运行交给共同服务 |
| `workflow/nodes/agent/agent.py:AgentNode._init_agent/_run/_run_once` | 独立构造 Agent，组合业务工具、SQL、知识及临时检索，按输出键执行批量 | 复用原节点输入解析/变量/回调；执行交给共同服务 |
| `assistant/domain/services/published_assistant_service.py:complete` | 组装文字 history，调用 AssistantAgent | 接入图片、一次性上下文与 finally 清理 |
| `open_endpoints/api/endpoints/assistant.py:chat` | v2 WebSocket 验证凭据/SessionSubject，可沿用 chat_id | 逐消息明确 `assistant_openapi_ws`，不按连接持久化文件 |
| `common/chat/client.py:init_gpts_agent` | 有 chat_id 按正式助手处理，无 chat_id 多用于调试 | 模式由受信入口传入；调试窗口用独立 context_id，API WS 逐轮隔离 |
| `linsight/domain/services/agent_factory.py` | 深度研究与 direct 的组装、压缩/预算/文件工具 | 增加薄助手组装，其他 profile 行为不变 |
| `workstation/domain/services/direct_attachments.py` | 原件/解析双轨、图片能力、内联 4000/15000、异步解析 | 复用 Intake/Source，注入助手归属、文件预算及错误收集 |
| `linsight/domain/services/workspace_backend.py` | 可传 workspace_prefix，MinIO 真相、本地缓存，技能路径只读 | 助手后端扩展逻辑视图；不把 cache 当产物目录真相 |
| `chat_session/api/endpoints/workflow_files.py` | 工作流解析图片经稳定地址鉴权后重签 | 参考其入口模式；新增助手文件授权，不假设现有接口已经支持产物 |
| `ModelPage/manage/SystemModelConfig.tsx`、`BuildPage/assistant/editAssistant/ModelSelect.tsx` | 仍有 AssisModel 页签和 assistant 候选 | 隐藏旧页签、移入自动优化设置、切换同一候选投影 |

### 4.2 单轮主线

```mermaid
flowchart LR
    A[已验证的应用/节点/评测/API入口] --> B[助手运行服务]
    B --> C[验证模型与全部技能引用]
    C --> D[工作区租约与本轮文件视图]
    D --> E[原件入区和工具组装]
    E --> F[共享内核组件构造助手图]
    F --> G[旧协议事件适配与记忆/引用持久化]
    G --> H[发布文件指针和本轮交付结果]
    H --> I{场景}
    I --> J[正式/调试: 保留工作区]
    I --> K[评测/助手开放API: 关闭并清理]
```

1. 入口先执行既有应用使用/编辑权限、会话主体及运行身份验证。服务通过 AssistantExecutionAdmission 或 workflow 既有 source runtime 获取合法模型/知识引用，读取当前配置。
2. 验证新增模型选择与运行模型分开；运行按原应用的合法引用和执行租户的有效共享边界解析所选 ID，不采用执行者的候选列表兜底，也不切换整个运行到应用创建者租户。技能全集验证完成后才允许调用模型。
3. WorkspaceService 解析服务端场景及归属，取得唯一工作区和当前运行租约。创建本轮私有对象前缀、文件指针视图及基线指纹。
4. 原件与解析视图进入相同工作区；知识工具仍按 knowledge_auth 选择搭建者/运行者的既有知识身份。业务工具复用 ToolExecutor；配置技能时补齐一个代码执行器并绑定同一 backend。
5. 原历史先按现有轮数/token 和 tool-call/result 成对规则裁剪，再交图内压缩。单轮图内不使用持久 checkpointer 重放整份已传历史；会话历史继续由原消息存储维护，长工具结果在工作区保留指针。
6. 事件适配保留 token、thinking、工具开始/结果、引用、记忆、结束/错误；最终产物只从真实文件视图判定。发布后才发可下载卡片并持久化文件引用。
7. 无论成功、失败或取消，执行器本地运行注册及缓存均在 finally 释放。一次性场景还关闭逻辑工作区；删除/失去租约时禁止发布，遗留对象交清理任务回收。

### 4.3 场景、身份和清理矩阵

| source_channel（服务端赋值） | 工作区作用域 | 跨轮文件 | 卡片/下载 | 结束与回收 |
| --- | --- | --- | --- | --- |
| `assistant_chat` / `assistant_public_chat` | 会话 + 助手应用 | 保留；跨服务节点恢复 | 按 spec 登录及会话读取权；公开入口不获得匿名文件下载 | 删除会话关闭；每轮仅清理缓存 |
| `workflow_chat` / `workflow_openapi` | 会话 + 工作流 + 助手节点 | 保留；节点间隔离 | `output_user` 控制卡片，变量/API 文件输出仍返回 | 删除会话关闭；无会话时先沿用现有会话创建流程取得归属 |
| `assistant_debug` / `workflow_debug` | 每窗口 context_id + 助手/节点 | 同窗口保留 | 仅发起者；工作流节点仍彼此隔离 | 关闭/刷新先撤销访问，定时回收异常退出 |
| `assistant_evaluation` | 每个评测用例/调用 run_id | 不保留 | 不展示卡片 | 每次结束/失败/取消清理 |
| `assistant_openai` | 每个 HTTP 请求 run_id | 不保留 | 只输出文字，无卡片/文件回传 | 请求完成/失败/取消/断连清理 |
| `assistant_openapi_ws` | 每轮输入 run_id | 不保留，即使 chat_id 相同 | 保留旧文字/工具事件协议，不新增交付卡片 | 每轮终止清理；重连新建，不恢复文件 |

WebSocket 开放 API 保留的历史中，旧工具读写结果只作文字事实，不恢复旧路径映射；组装本轮输入时注明旧一次性文件已回收，不能把旧路径视为仍可读取。平台 v1、公开应用 v3 与凭据 v2 由路由组合点赋值，禁止用 URL 字符串猜测、请求 body 的 mode 或兼容 user_id 决定归属。

运行上下文明确区分以下事实，不能压成单个「应用租户」：

| 事实 | 来源 | 使用范围 |
| --- | --- | --- |
| `execution_tenant_id` 与 SessionSubject | 现有路由/凭据/公开入口执行准入 | 会话、工作区、附件及文件指针的 tenant_id；原计费身份不变 |
| `source_tenant_id`、应用/工作流及版本 | 已验证业务资源目标 | 读取应用配置及绑定；共享 Root 应用不把子租户会话归到 Root |
| `skill_owner_tenant_id`、个人 owner | 已验证应用绑定及技能当前记录 | 仅通过技能 Owner 端口读取包；不把原件或产物写进技能来源租户 |
| 模型 owner/provider 与计费责任人 | 现有模型共享准入及调用身份 | 构造模型与记录用量；不使用 compatibility_user_id 推导文件所有权 |

跨租户的配置/技能读取只由 owning adapter 对已验证目标进入对应读取范围，退出后恢复执行租户上下文；不得在整个运行外包一层 bypass 或切到 Root。下载始终按会话数据所在的执行租户和真实主体验证。

调试窗口每 30 秒心跳，租约 120 秒；健康依赖下清理任务每 60 秒扫描，异常退出后最迟约 180 秒关闭旧上下文并开始回收。运行续租不能延长已失联窗口的浏览器租约。未发送第一条消息的上传上下文 30 分钟无活动关闭。一次性运行的执行租约 90 秒、每 30 秒续租；进程崩溃后最迟约 150 秒进入回收。正常 finally 直接回收，不等待扫描。依赖失败保留 SQL 清理记录重试，不靠丢掉元数据掩盖物理文件残留。

### 4.4 持久化与并发

在 `assistant/domain/models/runtime.py` 声明三张表，Repository 统一在调用者事务内读写。现有 assistant 表不新增列，无业务数据搬迁；整表创建走项目现有 model discovery/create_all 约定，不在 Alembic revision 做数据回填。所有表注册租户过滤，批量写/删除显式使用严格租户条件。

| 表 | 关键字段和约束 | 用途 |
| --- | --- | --- |
| `assistant_skill_binding` | id、tenant_id、assistant_id、skill_id、kind、owner_user_id、selected_by、name_snapshot；唯一 `(tenant_id, assistant_id, skill_id)` | 删除技能后仍能给出正确归属/名称文案；无需保存旧技能包版本 |
| `assistant_workspace` | id、tenant_id、scope_key、mode、state、owner_type/owner_id、chat_id、node_id、subject_type/id、external_subject_key、debug_owner_id、active_run_id、lease_epoch、lease_until、last_seen_at、closed_at、cleanup_pending、cleanup_error、last_cleanup_at；scope_key 唯一 | 归属、窗口/运行租约、关闭栅栏与可恢复清理 |
| `assistant_workspace_file` | id、tenant_id、workspace_id、batch_key、path_key、relative_path、role、filename、object_key、content_hash、size、state、last_run_id、warning；唯一 `(tenant_id, workspace_id, path_key)` | 逻辑文件当前指针、原件及解析视图、产物归属；path_key 为 batch_key+标准化路径的哈希，避免 DM8 长路径索引 |

`role` 为 `input/parsed/skill/tool_result/history/output/temp`。SQL JSON 信息使用 JsonType、长文本使用 LargeText；复合索引只使用有界 ID/哈希列，时间比较使用统一 UTC。scope_key 包含真实会话主体及目标，不能只使用 `compatibility_user_id`；个人/服务账号/公开主体保持 SessionSubject 的已有区别。

同一工作区同一时间只允许一个写运行。Repository 用行锁/带 epoch 条件的更新取得和续租，不依赖 MySQL 专用锁或 Redis 锁作为最终发布依据；冲突返回明确繁忙错误。批量在一个节点工作区租约内按现有顺序执行，每个输出键对应独立 batch_key，并在该批次完成后发布其文件集。结束事务验证 workspace 未关闭、会话未删除、run_id/epoch 仍匹配，再批量更新文件指针。发布必须与会话软删除/关闭工作区采用相同父记录锁顺序，避免删除与发布交错。

每次上传先落本轮私有对象，再写文件指针；不能先在消息里声称文件已就绪。SQL 发布失败的对象无授权入口，交 GC 回收。旧指针被覆盖后，对象等待相关读取与运行租约退出再回收；不承诺历史版本。工作区关闭先阻断读取/发布，再取消执行、停止解析及复制回调，最后清对象；晚到结果只能进入不可达的旧 run 前缀，清理任务保留关闭墓碑直到生产者终止并复扫为空。

已落地的私有对象键包含 `runs/<run_id>/<content_hash>/<relative_path>`：同一运行也不覆盖已存在内容，避免迟到回调修改已发布指针指向的字节。Repository 获取父会话锁后才获取工作区锁，并在锁定读取时刷新 ORM 状态，不能用同一 Session 内较早缓存的 open 状态发布。`closed_at`、`cleanup_error` 为墓碑与清理错误持久化字段；当前本地 SQLite 事务/角色测试通过，MySQL/DM8 并发及跨节点证据仍待环境。

### 4.5 输入、技能与执行器

配置写入：助手更新请求新增可选 `skill_ids`，省略保留、空列表清空；响应返回服务端生成的绑定摘要。新增 ID 验证当前编辑者候选，未变引用允许保留他人的个人技能。工作流节点等价使用 `skill_bindings` 与上游 `input_files` 引用；客户端不可指定个人 owner 或伪造技能类型。发布/复制路径必须通过同一验证，跨租户复制不能原样复制未授权个人技能。

首次上传允许会话尚未创建：先由有权使用/调试应用的入口登记临时 context，上传回执绑定该 context 与真实主体，首次消息创建 chat_id 后在同一归属事务关联。未绑定附件不允许凭对象路径被另一会话捡走。公开入口提供 `POST /api/v3/assistant/{assistant_id}/contexts`，在既有 public_execution 准入下签发短期上传回执，并以服务器随机访客 nonce 的 HttpOnly/SameSite cookie 区分浏览器上下文；Cookie Path 为同源根路径，覆盖直接 API 及 Client 的 /workspace 代理入口，保留按请求 scheme 设置 Secure 的策略。回执绑定 nonce 摘要、context、应用、执行租户和有效期，上传时请求头回执与 cookie 必须匹配。现有 public_v3 SessionSubject 是应用级兼容主体，不能单靠 operator_user_id 区分两个访客；其原对话/计费身份不变，nonce 摘要只进入文件上下文 external_subject_key。回执不授予下载权、不写进 URL/日志，也不把公开入口配置的 operator 视为文件所有者。

AttachmentService 复用 `AttachmentIntake`、`WorkspaceAttachmentSource` 和解析状态机制，强制本次 4000/15000 内联上限，原件保持完整。`uploads/<file_id>/` 保存原件和解析视图，避免同名碰撞。图片按统一模型 vision 声明决定原图或解析文字；声明缺失按不支持图片处理，不因旧模型不在候选中而静默换模。OpenAI content 数组保留 text 与 image_url 的顺序，URL/base64 均先过大小/类型及已有下载策略，不向远端转发平台凭据。

解析失败收集为每文件警告，不阻断其他附件；原件入区失败与文字解析失败区分，不能标为已入区。后台解析/复制在提交指针前检查 context 及运行版本，窗口关闭后不能重新激活。图结束前等待本轮必要的入区任务或记录失败，再释放一次性工作区。

配置技能后使用现有 ToolExecutor 装配平台执行器并去重，由 `assistant/domain/services/executor_bridge.py` 将当前 backend、run_id/epoch、batch_key 和按次技能视图绑定到助手专用工具实例。执行器读取已提交视图加本轮写入，复制上轮 output/uploads/tool_result 及只读技能到本次本地/沙箱视图，不能把模型只读到的文件误当作本地已存在。输入和技能均只读；其本地修改不更新原件指针，只接收另存输出。执行失败成为工具结果；没有执行器时在回复/日志追加 spec 的明确警告，不伪造生成结果。

Office 的部署兼容由沙箱镜像处理：专用 `soffice` 启动器把 IPC 指向当前私有 TMPDIR，Compose/Helm 会话卷使用短挂载点 `/s`，避免共享临时目录写权限及 Unix socket 路径限制；原技能包字节不改。7d14bb79e3 的两分支参数测试与部署安全检查 16 项通过，现场 profile 初始化恢复；Excel 后续 Calc 崩溃在原镜像原启动器对照中也出现，仍记为未通过，不以改写公式/包内容替代验收。

**执行器统一 I/O 端口（DR-01）**：在独立包 `bisheng_langchain/gpts/tools/code_interpreter/workspace_io.py` 定义仅依赖标准类型的可选 `ExecutorWorkspaceIO` 协议，由助手 bridge 注入实现；该包不导入 `bisheng.*`。`prepare(call_id)` 返回已经消歧的读取清单/本地视图；`stage_file(relative_path, content, call_id)` 返回工作区相对路径和指纹，**不返回下载 URL**；`release(call_id)` 在 finally 释放本地/沙箱视图。skill_id 的权限验证和别名选择留在助手 bridge，不下沉到通用执行器。

stage_file 与六项模型文件工具、原件入区共用 `AssistantWorkspaceBackend` 的私有写入层和运行写集合，校验规范路径、只读 role、batch_key 及关闭/租约令牌；按私有 run 前缀先写字节再登记运行记录，SQL 当前文件指针只由 `WorkspaceService.publish` 的原事务发布。线程回调使用线程安全运行记录，不跨线程共享 SQL Session；写入/回传失败作为工具失败返回，不能采用旧 best-effort 镜像后继续声称成功。迟到回传即使已产生字节，也只能留下无访问入口的旧 run 垃圾。未发布的工具 file_list 仅包含本次相对路径，不得包含 MinIO 签名链接、对象密钥或公开地址。

| 执行器 | 注入端口后的目标改动 | 不注入端口的调用者 |
| --- | --- | --- |
| Local / BaseExecutor | 在 `run_with_dir` 的根文件自动搬移之前按实际路径计算变更并交端口；`_publish_generated_files` 优先使用端口，跳过 `upload_minio`、旧 `sync_to_workspace` 和独立发布 | 沿用原搬移/发布/镜像语义 |
| ContainerExecutor | `_copy_out` 收回变更后，`_publish_generated_files` 先判断端口并复用同一回传，不因 workspace_prefix 已设置而走直写 MinIO 分支 | 沿用现有容器运行及工作区发布，不更改时长设置 |
| E2bCodeExecutor | `_copy_out` 仅通过端口暂存变更；跳过旧 `workspace_backend.write` 和 `_publish_product`，无论 collect_deliverables 为何都不额外上传 | 沿用原 E2B backend/交付路径 |

只有助手运行注入该端口，禁止通过全局替换改变日常/深度研究的交付策略。执行器成功后，同轮 ls/read_file 可读取暂存产物；最终只有 ArtifactService 在发布成功后生成稳定 file_id/鉴权 URL、卡片和节点变量。必须用三类执行器的契约测试断言旧上传/签名函数调用次数为零，并覆盖部分回传失败、取消、发布前关闭和下一轮跨节点读取。

助手与节点保留既有受限检索工具及原 knowledge_auth 身份，覆盖文档库、QA、知识空间及节点临时检索；不以工作台用户自选知识范围替换应用配置。知识适配器标记 `metadata.knowledge_result=true`，结果使用逐行 JSON 数组，与日常/研究共用 `ToolResultBudgetMiddleware` 的分块预览、完整保存及分页路径，未知模型窗口同样识别该标记。保留现有召回 top-k/鉴权/引用，只移除返回前字数截断；不改变其他调用者默认值。引用注册在转存前完成。SQL 查询工具和节点临时文件输入继续沿用原节点工具构造，不改为无限制通用知识检索。

### 4.6 交付、下载与清理

ArtifactService 从权威文件清单及本轮写集合比较内容指纹，执行 `output` 本轮新增/修改优先、否则其他位置本轮新增的规则；按 role 排除原件、技能、临时/系统文件和未改旧文件。不扫描用户回复生成文件列表，也不只扫描本机缓存。复用现有 `select_deliverables` 的选择思想及 `deliverable_format_error` 的格式检查，**不调用**会过滤格式错误文件的 `get_final_result_file`。错误格式保留文件并附 warning。

助手 backend 不启用日常模式在 `on_output_file` 中立即发送文件卡片的路径；本轮 private 写入尚未发布时只记运行记录，文件发布成功后才由终止输出适配器发卡片。旧卡片显示/预览前可通过同一授权的文件元数据接口读取当前 content_hash 和 warning，避免覆盖后继续使用旧预览或旧格式警告。

节点每个输出键获得独立的 `<key>_deliverables` 文本，每行 `文件名 下载地址`，空为 `""`。在文件指针成功发布后，运行服务只对本轮选中的工作流交付对象复用 MinIO `get_share_link(clear_host=False, expire_days=7)`，用配置的分享地址和协议生成签名直链。直链限对应对象，在签名有效且对象存在时可直接下载。附加文件数组用于卡片和开放事件，仍返回带鉴权的地址，原文本变量原样保留。非批量默认输出键 `output`。同批次跨轮覆盖逻辑文件，其他批次独立。

工作流 v2 事件投影必须将助手完成事件的 `ChatResponse.files` 保留到 `WorkflowOutputSchema.files`，不能只保留文本中的交付链接；无文件的普通文字事件保留原来的 null 字段。2026-12-14 E2E 复现并补齐该消费端遗漏，见 [修复评审及回归](./validation/openapi-file-projection-review.md)。

浏览器下载/预览由新助手文件端点先验证登录，再加载 file→workspace→会话/调试上下文。正式会话调用现有会话读取授权的登录路径，不能使用匿名 share-token 快捷放行；调试仅 exact debugger 匹配。会话/上下文已关闭时先拒绝，不因审计角色允许读取已删除消息而暴露已清理文件。成功后流式代理对象内容，不向用户暴露可在删除后继续使用的存储签名 URL；支持现有预览所需 Range，按当前 content_hash 设置缓存标识，敏感响应使用 private/no-store，文件格式警告不等于允许直接执行 HTML。

工作流开放接口通过其既有凭据和 SessionSubject 校验会话主体后读取文件，不将服务账号降级为 compatibility_user_id 的个人文件访问。开放事件中的文件地址指向带既有开放鉴权的下载入口，不嵌入 API key。工作流变量直链适用 AC-36，独立于平台下载入口。助手开放 API 无交付文件下载入口。

会话删除、调试关闭和一次性结束都调用 WorkspaceService.close；ChatSessionService 及公开/开放会话删除的拥有者流程通过应用端口接入，不把服务导入新增到 common/core。清理记录与关闭状态持久化；Celery 每分钟调度，经助手 application 的受限系统维护只读端口只枚举有工作区/清理待办的租户 ID（包含停用租户遗留），按租户派发 headers.tenant_id 子任务。复用 worker/tenant_context.py 恢复/重置 ContextVar，入口另校验 header 与 payload 一致，缺失或不一致拒绝；所有业务写删仍用该租户严格条件，不把系统枚举范围传给普通 API。失败保留重试对象列表与错误日志，断点重试不得移除仍被其他活动工作区引用的输入对象。暂存未发送文件及生成的预览副本同样归清理清单管理。

### 4.7 模块及职责

| 模块/文件（相对 src/backend/bisheng，除特别注明） | 做什么 | 不做什么 |
| --- | --- | --- |
| `assistant/domain/services/runtime_service.py`（新增） | 共同运行编排、模型/技能/工作区准入、每轮 finally | 不写 ORM，不定义另一事件协议 |
| `linsight/domain/services/assistant_tool_calls.py`（从旧 API Service 迁入） | 助手图原生工具参数解包、公开字段验证与连续无效调用熔断 | 不解析文字 Action、不回显参数值，不替代可信状态注入 |
| `linsight/domain/services/agent_factory.py:create_assistant_agent` | 直接使用已准入 BishengLLM 的原生工具调用；与日常/研究共享图保护 | 不解析文字 Action，不更换模型或恢复旧执行引擎 |
| `linsight/domain/services/agent_factory.py`（扩展） | 共享内核的助手图组装 | 不查询助手/工作流业务对象，不采用任务计费身份 |
| `assistant/domain/services/skill_binding_service.py`（新增）+ Linsight application 端口 | 绑定及精确技能快照/挂载 | 不新增技能 CRUD，不按使用者自动挂载候选 |
| `linsight/domain/services/assistant_skills.py`（新增） | 按 ID 的薄技能目录中间件及只读别名快照 | 不调用 SDK 按名称去重，不改写原包 |
| `assistant/domain/services/executor_bridge.py`（新增） | 助手专用执行工具、skill_id 校验、按次视图、私有写入端口实现 | 不在独立 langchain 包导入业务模型，不返回签名地址 |
| `src/backend/bisheng_langchain/gpts/tools/code_interpreter/{workspace_io,base_executor,local_executor,container_executor,e2b_executor}.py` | 可选通用 I/O 端口及三类回传接线 | 未注入端口不改既有调用者的产物策略 |
| `assistant/domain/services/workspace_service.py`、`workspace_backend.py`、`artifact_service.py`、`attachment_service.py`（新增） | 生命周期/租约、私有文件视图、当前指针与交付、附件解析 | 不存全局本机状态，不在 Service 写 SQL |
| `assistant/domain/repositories/runtime_repository.py`、`domain/models/runtime.py`（新增） | 三表读写与数据库约束 | 不执行资源权限判断，不跨租户扫写 |
| `assistant/api/runtime.py`、`assistant/application/runtime.py`（新增） | 认证入口、应用端口及 DTO | 不跨 import 其他 API 模块 |
| `api/services/assistant_agent.py`、`assistant_memory.py`、`published_assistant_service.py` | 兼容门面、记忆生命周期、OpenAI 图片输入/输出适配 | 不保留旧执行器分支或改变已有记忆可用身份 |
| `workflow/nodes/agent/agent.py`、`workflow/callback/event.py` | 原节点业务适配、输出变量、逐批文件、回调 files | 不重写工作流引擎或其他节点 |
| `chat_session/application/chat/{client,manager,clients/base,clients/workflow_client}.py` 及路由组合点 | 原聊天适配器归会话应用层；注入受信 source_channel、文件和执行端口 | common/chat 仅留中性 types/utils；不信任请求 mode |
| `llm/domain/services/default_reference_extractor.py` 与配置 Owner | 自动优化原值/引用兼容、退休旧列表 slot | 不迁移模型实体或丢失共享/继承边界 |
| `worker/assistant/workspace_cleanup.py`（新增） | 定时回收、重试和指标 | 不绕过租户过滤清理业务数据 |
| Platform 助手 Setting/TestChat、ModelSelect、SystemModelConfig/WorkbenchModel、FlowNode 参数组件 | 技能选择、上游文件、模型候选与历史值、调试上下文、附件/文件卡片 | 不将 HTTP 放入 store，不复制 Client 页面 |
| Client `pages/appChat` 输入/提交/消息历史及 `api` | 上传、告警、卡片、预览/下载 | 不新增 Recoil 状态；使用现有输入组件和预览器 |

Platform 的助手和节点复用一个业务选择组件 `AssistantSkillSelect`（位于 `components/bs-comp/formFields`），用 `@bisheng/ui` 的搜索多选能力；候选以 react-query 获取，保留的他人个人技能只作为当前已选摘要显示且可移除，不混成可新增候选。模型选择同理区分「保留的合法当前值」和「可改选候选」，不能给合法但不可见的旧模型标成已下线或保存时自动清空。新文案按三语与共享 api_errors 来源维护；交互沿用 [组件库文档入口](../../../src/frontend/packages/ui/docs/index.md)，不新增视觉体系。

助手节点的「上游原件」复用大模型视觉的 `SelectVar` 级联多选交互，以 `findInputFile="path"` 仅列出输入节点的 `dialog_file_paths` 与表单 `type=file` 字段配置的 `file_path` 变量。关闭文件上传的对话输入不提供候选；全选同样只包含这些地址。限制仅作用于该字段的新增候选，已有选择保留供用户查看和移除；视觉字段和普通变量字段沿用原规则。

### 2026-12-16 已确认缺陷的实现约定

- 模型业务选择器复用共享 Cascader，提供商 ID 分组、模型 ID 为叶子；接口增加可选提供商 ID，不改变候选来源。不可改选的合法当前模型归入“应用已配置”，保持原值。
- 选择技能只列授权候选；不在候选中的保留绑定在独立 Tag 区展示并允许移除。技能 Owner 批量返回绑定的真实启用状态；预检复用已有节点/字段错误事件，支持模型与技能，并显示技能名称。Parameter 更新技能后触发节点刷新，与已有模型字段一致。
- 工作流预检请求增加可选 `version_id`，和实际预览签发的快照一起参与校验和摘要；Owner 校验该版本属于当前工作流且未删除。仅已保存版本的同一槽位、同一知识引用，在助手权限开关关闭时可按创建者当前授权保留；新绑定仍校验编辑者。模型复用 `require_new_visible_models`，技能复用服务端绑定台账，预检不写绑定记录。权限服务异常继续失败，不转成“已删除”或授权成功。
- 两端文件元信息和内容均经自身业务 request 模块；内容按 blob 读取并经过既有二进制错误解析，再交给原预览器。共享 useAttachmentObjectUrls 管理请求去重、版本切换、取消和 URL 回收；图片等待授权 URL，受控媒体走文件预览入口，旧非工作区附件保留原路径。临时元信息读取失败保留卡片以便点击重试；点击再次鉴权，不能用缓存绕过当前拒绝。
- 平台助手与知识库继续复用 `preview/DocumentPreview` 和 `@bisheng/file-viewers`。统一的 `checkSassUrl` 仅改写以 HTTP(S) 开头的对象地址，保留 `blob:`、`data:` 和相对地址；文本/Word/图片适配层不再重复做地址替换。回归测试必须渲染真实文本预览组件，不能只断言 Blob 地址或替换预览组件。
- 助手编排、工作流调试/运行日志和正式对话的工作区文件预览使用知识空间同款全屏 Modal 与共享文件工具栏；原知识空间 TopBar 迁入 `@bisheng/file-viewers/toolbar`，保留知识空间原入口。助手只接入纯文件预览，不加载知识空间文件页的 AI 对话面板。Client 取消 compactMode，下载显式回调助手文件服务重新鉴权。平台 PDF 缩放同步更新页面宽度、虚拟高度及横向可滚动范围，放大时限制光栅分辨率以避免画布内存随缩放平方增长。
- 知识结果原文继续逐项 JSON 转存。工具结果文件的超长行在读取视图中按固定 128 字符分段，虚拟行编号不随模型预算变化；返回 `next_offset` 以实际已返回片段推进。页面大小受结果预算约束，计入框架行前缀并预留头部空间。首屏预览遇到虚拟行视图时从 offset=0 续读，不把原条目编号当成虚拟行编号。磁盘/对象原件、引用 ID、普通短行偏移保持不变。
- 不采用依据候选缺项删除绑定、关闭真实权限检查或单纯扩大 read_file 截断阈值的方案；这些会分别破坏协作授权或再次遗漏长条目。未来如框架提供字符游标，可替换虚拟读取视图，但仍需保留全文可达与精确续读断言。

## 5. 已知坑与处理边界

2026-12-16 助手兜底错误 `10499` 保留原业务码，通过既有 FailureContextAdapter 生成最多 500 字的异常类型/根因摘要及 reference_id。原异常仍保留供日志定位，该兜底错误的默认序列化只返回脱敏摘要，不返回原 URL、主机、绝对路径、凭据或堆栈。共享 referenceErrorMessage 只在详情及编号都有效时选择三语 `10499_detail`，同时覆盖正式助手及编排调试；旧后端缺少新字段时回退原 `10499` 文案。既有模型/权限/配额等业务错误不改为兜底错误，也不改变输入锁定及重试规则。

2026-12-16 截图问题修复：告警及技能加载事件同时支持同步/异步回调；节点日志解析容忍未完成事件，日志失败不能阻止业务输出变量写入。SQL 工具用 run_id 集合抑制内部流，在所有 SQL 调用结束后恢复搭建者原输出开关。历史消息数量限制保持原界面语义，但丢弃截断后不完整的工具调用组；助手历史 token 预算不计当前问题，整体上下文仍由共享底座控制。重连按稳定 `(create_time, id)` 游标读取到足够完整问答轮次，不再用固定条数代替轮次。自动优化重试清空本轮开场白及依赖结果。

告警不再写入系统提示词或拼接业务答案。助手最终回复/历史行的既有 `extra` 增加可选 `answer_format: "text"` 与 `runtime_warnings`；节点输出事件携带 `runtime_warnings`，开放工作流转换到既有 `output_schema.extra`。共享会话组件在回复处独立展示提示，复制和模型上下文只使用原答案。`answer_format` 区分新回复的原始 JSON 文本与历史 JSON 信封，避免前端把业务 JSON 重排为键值文本。缺执行器提示仍同时显示在回复处及工具日志，不新增运行权限或改写输出变量。

OpenAI 兼容助手接口在存在警告时通过响应外层（流式为最终 stop chunk）的可选 `runtime_warnings` 返回提示；`message.content` / `delta.content` 保持业务文本，原有流式结束标志不变。无警告时不增加该字段。

运行时将空模型和可识别的历史符号名称按未显式选模处理，使用助手所属租户已通过模型准入的「日常模式默认模型」。模型调用、图片能力判断和工具初始化使用解析后的同一个模型 ID。原助手配置与引用记录无需回填。显式模型 ID 无效时继续报告原模型错误。只有管理员明确要把某些旧助手固定到历史默认模型时，才使用 `model-reference-upgrade.md` 的定点恢复模式。

| 已核实事实 | 不知道会怎样 | 处理位置 |
| --- | --- | --- |
| `_resolve_model` 会按运行者候选过滤且构造 Linsight LLM | 模型不可见使用者运行失败、温度和账本身份改变 | 决策 1–2；助手运行服务传入已准入 BishengLLM |
| 0.7.39 高层工厂可能自动生成默认子代理；本地主环境仍是 0.6.12 | 传空列表仍出现 task，或拿旧版本行为当验收 | 显式助手组装；真实锁版本图测试断言最终工具和系统提示词 |
| `materialize_session_skills(user_id=...)` 会装载候选且同名覆盖 | 挂入未配置技能，协作者个人技能顶替原引用 | 精确 ID application 端口及带 ID 的挂载目录 |
| SDK SkillsMiddleware 仍按 frontmatter name 去重，内置技能脚本使用固定 skills/<name> 路径 | 仅改目录会同时丢失同名目录项并使脚本报不存在 | 决策 3 的 AssistantSkillsMiddleware、只读别名和按次 skill_id 视图 |
| WorkspaceBackend 原件是二进制；代码执行器依赖本地文件复制 | 文档变乱码或跨轮脚本报文件不存在 | AttachmentIntake、二进制 guards、执行器复制入/回收同一视图 |
| Local/Container 的镜像直接写存储，Local/E2B 另有独立交付上传路径 | 脚本产物漏出 SQL 清单，签名 URL 绕过会话关闭 | §4.5 的可选 ExecutorWorkspaceIO 优先分支；三类调用均断言旧上传不发生 |
| 模型不支持原生工具或仅返回文字 Action | 工具没有执行；不能将普通文字当可信命令 | 按用户修订仅支持原生工具；保留共享错误处理，文字不执行、不切协议 |
| `get_final_result_file` 会过滤格式错误文件 | 真实文件消失，与 AC-38 冲突 | ArtifactService 只复用选择/格式诊断，不复用过滤发布 |
| 日常 `copy_answer_files` 为每个回答留快照 | 旧卡片下载旧内容，违反本次覆盖语义 | 助手 file_id 持续指向当前对象，不调用回答快照复制 |
| `StreamMsgOverData` 没有 files；OutputMsgData.files 还标了 exclude | 只给对象补属性，序列化时文件仍丢失 | 显式补回调 DTO/序列化和 websocket/API 全消费链；契约测试抓真实 JSON |
| 升级前 common/chat/client.py 以有无 chat_id 分正式/调试，而 v2 API WS 也可有 chat_id | API 文件跨轮泄留或调试被错误落正式会话 | 受信 source_channel、窗口 context 与运行 scope 分开 |
| 现有会话读取支持匿名分享和某些已删消息的审计读取 | 直接复用 helper 可能绕过本次登录/关闭限制 | 新文件入口先验证登录/上下文存活，再走精确会话读取 |
| 超管或审计人员能读取他人会话，但不拥有续聊权；通用 HTTP 404 在助手 WebSocket 中被包装为 10499 | 页面误报助手服务异常，无法判断为何不能继续对话 | `AssistantBoundaryService` 对有效同租户、同助手的自然人会话复用 `require_session_read`；获准查看的非所有者返回 `10431`，仍拒绝运行；无查看权、已删除、跨租户、错应用和 API 主体不披露此原因 |
| 单机 Compose 共用本地卷不能证明多节点正确 | 本地脚本通过，换节点读不到文件 | SQL 指针+MinIO 恢复；多节点验证不挂共享本地卷 |
| 合并 F005 后助手替换工具 schema/执行入口丢失 `timeout_s` | 管理员时限不生效，或多段脚本失败前已提交文件 | `AssistantCodeTool` 继承既有时限 schema/夹取规则；Local/Container 全部脚本在一个私有视图共享预算，全部成功后统一暂存；E2B 同样转发时限 |
| 复制执行器丢失终止未知状态 | 同一会话下一次调用或另一节点会在旧执行未确认退出时再次运行 | 绑定时复制配置、本轮复用执行器状态并串行调用；Container 使用助手工作区标识接入既有 Redis 退出确认记录，E2B 保留待终止状态；后续重试须先确认原执行退出 |

## 6. 对外契约与依赖

### 6.1 当前提供/扩展的契约

下表对应当前实现；现有字段不删除，新浏览器接口集中在 `/api/v1/assistant/runtime`，不新增含 config 的路径。

| 契约 | 目标约定 | 消费者 |
| --- | --- | --- |
| 既有助手详情/更新、`GET /api/v1/assistant/runtime/skills` | 增加绑定摘要；更新 `skill_ids` 省略保留/空数组清空；名称/owner 仅服务端生成 | Platform 编辑/发布 |
| `GET /api/v1/assistant/runtime/models`、既有助手候选 API | 返回与搭建者工作台一致的模型及顺序；历史选择作为当前值单独显示，不扩充可选集合 | 助手/节点 ModelSelect |
| `POST /api/v1/assistant/runtime/contexts` | 请求 assistant_id/workflow_id、可选 chat_id、调试意图；服务端验证后返回 context_id、有效期，拒绝任意租户/owner 注入 | 正式首次上传、调试窗口 |
| `POST /api/v1/assistant/runtime/contexts/{context_id}/attachments` | multipart 文件；大小/类型校验；返回 file_id、filename、size、解析状态，回执只能用于绑定上下文 | Platform/Client 输入 |
| `POST /api/v1/assistant/runtime/contexts/{context_id}/heartbeat`、`DELETE /api/v1/assistant/runtime/contexts/{context_id}` | 仅合法窗口发起者续租/关闭；重复关闭幂等 | 调试窗口及 pagehide/刷新 |
| `POST /api/v3/assistant/{assistant_id}/contexts`（新增公开上下文） | public_execution 准入，返回 context_id/短期上传回执/有效期并设置服务器访客 nonce cookie；回执绑定 nonce 摘要，不改变原公开主体 | 公开应用首条消息前上传 |
| `POST /api/v3/assistant/{assistant_id}/contexts/{context_id}/attachments`（新增公开上传） | 公开应用准入+会话上传回执；不得接受任意 context/object_path；加入公开路由白名单测试 | 既有免登录应用输入 |
| `GET /api/v1/assistant/runtime/files/{file_id}` | 登录+正式会话/调试所有者；按当前指针代理流，可 Range；关闭/无权统一不可用 | 文件卡片、历史附件和现有预览器 |
| `GET /api/v1/assistant/runtime/files/{file_id}/metadata` | 与内容读取相同授权，返回当前 filename、content_hash、warning、size；不返回对象密钥 | 旧卡片与覆盖后的预览刷新 |
| `GET /api/v2/workflow/{workflow_id}/files/{file_id}` | 现有 workflow:invoke 会话凭据准入+SessionSubject 精确匹配；无签名公开地址 | 工作流开放 API 文件消费者 |
| 原输入/消息结构 | 继续消费 `inputs.input`、`chatHistory` 与附件数组；新增 context_id，不能替代会话授权 | v1/v3 对话、调试 |
| 消息 files / 节点输出事件 files | 保留 `file_name/file_url`，增加可选 `file_id/warning/content_hash`；API 格式仍与输出节点一致 | 卡片、历史、工作流 API |
| 助手 OpenAI messages | 支持 text/image_url，URL/base64；响应沿用原字段及流/非流选择，仅文字 | OpenAI 兼容调用者 |
| `AssistantRuntimeService.execute`（内部，新增） | 接收受信 RunContext，返回消息/引用/真实文件/警告；同步节点调用同一实现 | AssistantAgent、AgentNode、评测/API |
| `WorkspaceService.begin/renew/publish/close`（内部，新增） | begin 返回 workspace_id/run_id/epoch；publish 必须携带原令牌并检查 scope；close 幂等撤销访问 | 运行、上传、会话删除、GC |
| `ExecutorWorkspaceIO.prepare/stage_file/release`（内部，新增） | 读取本次消歧视图，暂存字节到运行私有层，释放按次缓存；stage_file 仅返回相对路径/指纹 | Local/Container/E2B，业务实现由助手注入 |
| 助手专用 `bisheng_code_interpreter` 参数 | 保留 python_code；增加可选 skill_id，只能来自当前绑定；同名执行未消歧返回工具错误，普通调用省略不变 | 本次助手图模型；其他场景工具 schema 不变 |
| `AssistantSkillsMiddleware` 目录 DTO（内部，新增） | skill_id、name、kind、owner、content_hash、path；ID 独立，唯一名有兼容别名，歧义名不自动选择 | 助手图与执行器视图 bridge |

文件项示例（新增字段均可选，不改变已有文件名/地址字段）：

```json
{
  "file_id": "server-issued-file-id",
  "file_name": "分析.xlsx",
  "file_url": "/api/v1/assistant/runtime/files/server-issued-file-id",
  "warning": "format_mismatch",
  "content_hash": "sha256-of-current-bytes"
}
```

`warning` 是稳定语义，界面按当前语言显示 AC-38 文案；回复中的缺执行器及解析警告由正常终止输出和日志持久化，不拼成假工具成功。节点文本变量只包含文件名与可鉴权地址；URL 不带令牌。

错误码沿用 104 助手模块，已检查占用并登记以下编号及三语 API errors：`10426` 配置技能不可用（kind/status/name 区分四种文案）、`10427` 工作区已关闭或不可用、`10428` 工作区写运行冲突、`10429` 附件引用越权/无效、`10430` 助手附件类型不支持、`10431` 已获准查看的他人会话仅可查看，须新建对话后使用助手。大小超限复用已有文件大小错误；解析失败和缺执行器为非致命警告。v1 保留原业务响应约定，v2 OpenAI 适配按已有错误渲染映射，不把内部异常/绝对路径拼入文字答案。

### 6.2 依赖与风险

| 依赖 | 使用方式 | 变化/故障风险 |
| --- | --- | --- |
| resource_reference 的助手/工作流读写准入、模型默认配置源 | 引用验证、配置事务及旧列表 slot 退休 | 缓存/提取版本不一致会错误拒绝合法旧配置；需覆盖兼容投影重建 |
| `permission.application` 与业务目标适配器 | 编辑/使用/知识/会话读取授权 | 不能将应用使用权替代文件会话权限，不能直接查 FGA 元组 |
| `dsh` 模型显示/可见范围、LLMService、vision | 候选投影、模型实例与图片能力 | 元信息列表不是完整 allow-list；不能让未配置显示名的模型消失 |
| Linsight 图/预算/WorkspaceBackend、deepagents 0.7.39 | 共享内核与文件协议、按 ID 的助手技能目录 | SDK 默认工具、按名发现和消息格式变更必须跑真实图测试；旧虚拟环境不能替代 |
| 技能模块及 SkillStore | 当前绑定、只读技能包、多文件内容 | 同名碰撞、物理删除后丢失名称、候选全量挂载均需明确规避 |
| ToolExecutor 与现有三类执行器 | 可选 I/O 端口、按次只读视图，保留工具权限/价格 | 任一回传绕过端口或残留签名 URL 都会破坏鉴权/清理；未注入场景保留原策略；统一遵循 F005 已确认的管理员脚本时限，助手只扩展 skill_id，保留 timeout_s 和终止确认 |
| 对象存储、MySQL/DM8、Redis、Celery Beat | 文件字节、指针/租约/清理事实、解析状态、回收 | SQL/对象写入非原子；以先写私有对象后发布指针处理，失败需重试 |
| 文档解析/OCR 和技能镜像依赖 | 原件/解析双轨及用户技能所需的工具 | 格式支持取现有能力；不为本特性增加 Office/导出服务或假产物兜底 |
| `@bisheng/chat`、`@bisheng/ui`、现有 FilePreview | 输入、附件卡片、格式警告、预览 | 补齐共享文件 DTO/序列化的消费链，不能只改一个页面 |

## 7. 测试、验证与可观测

### 7.1 验证策略与 AC 追溯

| 验证闭环 | AC（全部写全，不缩写） | 主要观察 |
| --- | --- | --- |
| 真实助手图、历史/引用/记忆和 ReAct 兼容 | AC-01、AC-02、AC-03、AC-04、AC-05、AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-12、AC-13 | ScriptedModel 抓系统提示词/最终工具、图内调用/压缩、原事件 JSON、冻结质量集 |
| 编辑/协作、技能全集验证和执行器 | AC-14、AC-15、AC-16、AC-17、AC-18、AC-19、AC-20、AC-21、AC-22、AC-23、AC-24、AC-25、AC-26、AC-27、AC-28、AC-29、AC-30 | 配置与候选权限、同名不同 ID、包更新、四种失效、缺工具/脚本失败、调用记录 |
| 文件判定/覆盖/批次/下载 | AC-31、AC-32、AC-33、AC-34、AC-35、AC-36、AC-37、AC-38、AC-39、AC-40 | 权威清单、真实签名/内容、旧卡片最新内容、无输出用户仍有变量、登录/调试拒绝路径 |
| 场景生命周期与分布式发布 | AC-41、AC-42、AC-43、AC-44、AC-45、AC-46、AC-47 | 节点/窗口/租户隔离、跨节点恢复、关闭与迟到写竞态、WS 逐轮清理、配额不变 |
| 模型候选与旧配置 | AC-48、AC-49、AC-50、AC-51、AC-52、AC-53、AC-54、AC-55 | 默认首项、空候选但存量可跑、非列表模型、自动优化值/引用兼容 |
| 附件与通用边界 | AC-56、AC-57、AC-58、AC-59、AC-60、AC-61、AC-62、AC-63、AC-64、AC-65、AC-66、AC-67、AC-68 | 正式/公开/调试/API 图片、原件完整、失败继续、权限拒绝、三语及原计费身份 |

单元测试验证纯文件选择、绑定差异、scope/租约状态机和事件映射；带真实锁版本的 ScriptedModel 图测试验证中间件顺序、最终工具集合、原生/文字工具调用、压缩和完整结果转存。DR-01 追加三类执行器端口、零独立上传、暂存/发布/关闭契约；DR-02 用未改字节的内置 Excel/Word/PPT 包验证固定路径，并验证同名两条目录、分别指定 ID 执行及歧义拒绝；DR-03 覆盖能力未知且 tools 被静默忽略的服务、无异常 Action/Final Answer、普通答案不重试及原生能力声明分支。API/数据库集成验证事务、权限、发布/关闭竞态和旧模型默认源兼容；前端组件测试覆盖技能/模型选择、上传/告警及历史卡片。端到端测试按项目 `/e2e-test` 覆盖真实主链，合入前执行 `/sdd-code-review`，MySQL/DM8 和真实多节点属于发布验收，缺失环境明确登记。

可复用测试入口包括 `test/chat/test_assistant_history_tool_pairing.py`、`test/assistant/test_memory_turn.py`、`test/workflow/test_agent_node_history.py`、`test/linsight/test_deepagents_07_compat.py`、`test/workstation/test_direct_workspace_and_skills.py`。新增测试放在对应模块目录，不将实现细节快照当作业务验收。

### 7.2 可操作验证路径

1. 在本工作区 `src/backend` 使用 `uv sync --frozen` 创建 Python 3.11 的独立依赖环境；不要复用主工作区的旧 0.6.12 虚拟环境。运行上述相关测试及新增助手测试。
2. 架构守卫当前按单个文件路径工作；对每个变更代码文件调用 `bash scripts/arch-guard.sh <绝对文件路径>` 并检查输出中的 VIOLATION/WARNING，不能仅凭退出码判定通过。前端按各子项目 AGENTS 执行质量命令，不能把计划中的自动门禁当作已执行。
3. 启动或连接具备本分支构建的后端、Platform 与 Client；调试页面从助手编辑页进入，正式页面从 `/workspace/apps` 打开助手。使用同租户搭建者 A、协作者 B（候选模型为空）、使用者 C、另一租户 D；不用预置或在文档中记录密码。
4. A 配置在线模型、一个租户技能和一个个人技能；B 打开不改模型后运行，C 无模型/技能可见权仍可使用。停用/删除技能后下一轮显示对应文案。
5. 正式/调试上传 XLSX/PDF/图片，让技能另存产物；第二轮修改同名产物，旧卡片下载最新内容。两个节点和两个批次各产同名文件，检查隔离与输出变量；关闭调试后复制旧链接到协作者会话验证拒绝。
6. 对助手 OpenAI URL/base64 图片各调用一次；对助手 v2 WS 连续两轮及断线重连，检查文字历史保留、上一轮文件不可读且临时工作区回收。工作流 API 相同会话后续调用则保留文件。
7. 让第二轮调度到不共享本地文件卷的另一个服务节点；注入发布前关闭/租约失效与对象删除失败，检查无错误卡片、无文件复活且可重试清理。

以上步骤按 validation/main-flow.md 逐项登记，不能用八项定向现场检查或无模型组件结果代替完整验收。完整质量集/评分、其余模型驱动主链、Excel 重算、页面和 DM8 数据库级验证仍待完成；已通过项与剩余问题见 validation/deployment-109.md。

### 7.3 日志与指标

每次运行结构化记录 tenant_id、source_channel、app/node/chat/context、run_id、workspace_id、lease_epoch、model_id、技能 ID/content_hash、输入/交付计数及终态；不打印文件正文、base64、技能密钥或上下文上传回执。错误仍走既有 FailureContext/业务错误链。

观察租约冲突/失效、技能失效分类、附件解析失败、文件发布失败/延迟、清理待办与最老年龄、原生工具协议适配次数。指标标签不放会话/文件 ID，明细通过日志关联；清理失败可告警，不静默记录完成。

### 7.4 D2 设计复评记录

2026-12-11 对照已确认 spec 的 AC-01 至 AC-68、版本七条不变量、模板及 sdd-review 24 项清单完成静态复评；三项问题的设计处理如下。结论 LGTM 仅针对方案可实施性及文档一致性，未将下列待实现验证标记为通过。

| 问题 | 已修订的契约 | 实施时必须提供的证据 |
| --- | --- | --- |
| DR-01 执行器绕过私有写入/鉴权发布 | §4.5、§4.7、§6.1：三类执行器可选 I/O 端口、回传不含 URL、仅事务发布后交付 | 三类契约测试、零旧上传/签名调用、关闭竞态及同轮/跨轮可读 |
| DR-02 固定包路径失效/SDK 同名覆盖 | 决策 3、§4.7、§6.1：ID 目录中间件、唯一名只读别名、同名按次 skill_id 视图 | 原字节内置包执行、同名两项保留/分别执行、歧义不执行及只读拒绝 |
| DR-03 原文字工具协议兼容设计 | 2026-12-14 用户撤销该兼容要求；决策 2 改为统一原生工具 | 原生工具、消息配对、Action 文本不执行及既有配置回归 |

## 8. 暂不实施的改进与已知限制

- 不为无限容量工作区新增用户可配容量、保留期或另一个对象存储；只做可见的清理积压观测。容量治理若成为真实运维需求，再改 spec。
- 不保存历史产物版本；本方案私有运行对象是发布/回收机制，不是可对用户查询的版本库。
- 不合并两套前端状态管理。Platform 用现有 Zustand/API 层，Client 复用现有状态，对新增服务端状态用 react-query；不新增 Recoil atoms 或全站迁移。
- 只迁移本次涉及的四个聊天协调器到 chat_session/application/chat，保留 common/chat 的中性 types/utils。路由及内部测试同步导入位置，WS/API 对外路径和事件不变；不开展全仓 DDD 改造。
- 真实旧模型的原生工具支持与文字协议适配、真实执行器复制语义、双 DB 锁/关闭竞态均尚未执行验证。若验证暴露已批准 AC 无法满足，按 SDD 偏差规则重新确认，不通过换模型、跳过技能或造文件绕过。

## 修订历史

| 日期 | 改动 | 触发原因 |
| --- | --- | --- |
| 2026-12-16 | 修复告警回调/格式、SQL 输出开关、历史配对/预算/恢复及优化重试；补齐知识预览适配、技能加载日志和历史模型受限恢复 | 用户确认截图排查结论并要求修复，BUG-08/13 保持原设计 |
| 2026-12-11 | 初版：当前代码证据、共享内核组装、引用/工作区/文件协议及验证策略 | 用户要求修复并复评 spec 后继续技术设计；尚未实现 |
| 2026-12-11 | 记录用户确认及复评结论；问题见 design-review.md，未修改已确认的方案正文 | 用户要求评审设计；发现执行器回传/发布、技能路径/同名发现、文字工具协议三处设计缺口 |
| 2026-12-11 | 修订 DR-01/02/03：三类执行器统一回传端口、ID 技能目录与原包路径兼容、首次调用前协议选择和成功文字协议归一 | 用户授权修复三项问题并在复评通过后生成 QA 用例及任务；业务 AC 和已确认模型权限规则不变 |
| 2026-12-11 | 完成 D2 设计复评，补清公开回执/访客 nonce 签发及租户清理派发；生成 QA 和任务并完成格式/覆盖及任务复评 | 首条上传与跨访客边界可准备，Worker headers→ContextVar 契约明确；111 条用例待执行、实现 0 / 34 |
| 2026-12-11 | 开始本地开发；落地三表/租户注册、运行 DTO/错误码和私有工作区核心，补清不可变对象键及锁定状态刷新 | 用户指示开始开发并稍后提供真实环境；首批本地测试 32 passed，真实质量/执行器/双 DB/跨节点未验证 |
| 2026-12-11 | D3：同步本地接口、execute 入口、窗口/节点 context、读写租约/公平回收、现有 slot 保存与聊天协调器归属；未改 AC 或模型规则 | 本地实现和自动化验证，真实验收仍待环境 |
| 2026-12-18 | 工作流交付变量仅为已发布文件提供 7 天 MinIO 签名直链，卡片保留鉴权路径 | 用户确认允许持有变量链接的人直接下载 |

### 本地实现接线记录（2026-12-11）

协议适配器位于共享内核所属的 Linsight 模块，避免工厂反向导入助手消费模块。无流式实现的 SDK 在调用前选择其原非流式生成方法，仍走原模型计费边界，不以失败重试探测能力。工作流评测使用独立 `workflow_evaluation` 来源。节点逐批传入同一运行服务，保留文本输出，追加每键交付变量；服务端技能绑定记录防止通用节点 JSON 伪造个人技能归属。


- `RunContext.require_existing_context` 区分浏览器显式选择和服务端内部生成。显式 ID 必须已由当前主体合法签发，不能借输入 ID 创建或捡走工作区。创建 context 的 chat_id 只是提示：父会话尚不存在时登记为 pending，首条消息按实际主体绑定；已存在时复用该会话工作区，避免第一轮没附件、移除附件或后续刷新造成两个工作区冲突。
- 首条消息持久化前，附件元数据只在已签发且归属匹配的 pending context 内校验，不提前绑定尚不存在的父会话；问题落库后，运行入口再锁定父会话并绑定。已有父会话必须检查归属/应用/删除状态，已绑定工作区不能切换会话。109 普通使用者真实验收复现了过早绑定导致 10427；修复前失败及修复后 46 项回归见 `validation/evidence/109-pending-attachment-*.log`。
- 画布调试通过 `assistant_context_ids` 按 node_id 传递窗口签发的上下文；单节点入口标记同样的 existing 要求。页面统一等待上下文准备后启动、每 30 秒心跳并在关闭/刷新逐项撤销；服务端续租同时复核当前 edit/visible 权，不接受前端 owner/source/tenant 事实。`workflow_evaluation` 和 `assistant_evaluation` 同为一次性模式。
- Redis ObjectLeases 为读取和生产者记录 90 秒租约、30 秒续租。读取在 SQL 指针锁内登记，取消时等待线程完成登记后释放；GC 先列对象，再重新读取当前指针/活动 run，不能用旧快照删正在发布的对象。生产者先登记再做最后存活检查，防止关闭后迟到 put；墓碑持续轮询，`last_cleanup_at` 保证有错误和新旧上下文间的公平扫描，每租户单次上限 500。
- 工作流节点按输出键保留独立历史和 batch_key，空输出配置仍产生 `output_deliverables`；`output_user` 只控制用户帧，变量及安全的 `assistant_files` 日志仍保留。版本复制依据被授权的原版本数据保留旧模型/技能，不能信任新 JSON 自报的归属；发布再次验证当前技能。
- 原生工具统一使用原模型账本；不再缓冲/解析 Action/Thought，也不做文字协议回退。执行器绑定保留原环境/已安装库说明，再追加助手只读与相对路径约定。
- 自动优化位于“其他模型”，和其余字段使用页面底部的保存按钮。工作台配置和原 `assistant_llm.auto_llm` slot 在同一事务内保存，避免两个独立请求只成功一个。typed 退休列表投影为空，保留原始 `llm_list` 数据。兼容投影脚本与回退注意见 [model-reference-upgrade.md](./model-reference-upgrade.md)。
- 技能包存储仅在确实需要装载包时初始化，空技能的普通编辑和保存不依赖执行器或包存储。
- 文件卡片沿用现有预览器，展示前/点击前读取当前 metadata，用 content_hash 使旧预览失效；format_mismatch 按当前语言显示。10426 的 kind/status/name 由共享错误适配器白名单解析为管理员/创建者停用/删除四种三语文案，包/解析内部异常不进入提示。



### 最新目标线集成（2026-12-11）

助手版本编号顺延 F004，保留原 68 AC。与 41f352c098 集成时，保留新版自检的页面标识及 Beat 心跳，助手名单消费者改为统一用户候选；自动填充仅保留原 auto_llm，不再生成退休 llm_list。公开三语错误采用逐键三方合并。109 部署进度见 validation/deployment-109.md。

2026-12-14 用户明确验收调整：仅原生工具协议；既有 Calc 问题与问答效果优化暂缓；本轮不做 DM8 实测，model/DAO/接口仍遵守 C2 双数据库规范；主 API 和工作流 Celery Worker 连接沙箱后继续低频功能 E2E。历史质量失败及旧设计评审记录保留其发生时含义。

后续批量验收按用户授权采用独立确定性模型服务，仅为两条批量合成输入返回原生工具调用，真实 Worker/执行器/工作区链路不替换。单独供应商和 profile 标注 `deterministic_test_stub`，不修改真实 M1/M2/M3 的参数；完成后恢复测试租户五类模型配置并删除临时供应商、容器。该服务位于测试目录，不进入产品运行路径，也不证明真实模型问答质量。


### 2026-12-15 合并接线

- 用户授权合并并推送 `feat/3.2.0-beta1`，独立合并工作区保留既有开发目录。
- 助手代码工具在绑定时复制执行器配置，按调用分配独立视图/沙箱；本轮保留停止状态。`workspace_prefix=assistant-workspace/<tenant>/<workspace_id>` 只让 Container 复用已有的跨节点退出确认记录，文件交付仍经过助手私有 I/O 和鉴权下载入口，不生成旧执行器 URL。
- `BaseExecutor._stage_workspace_files` 统一只读区校验和暂存；Local/Container 使用一个调用视图运行所有脚本后再暂存，异常/超时不交付本次产物；E2B 保留按次 prepare/release 并传递时限。管理员时限字段和默认值的 Owner 仍为 F005。
- 历史 `technical-review.md/html` 为 12-14 现场快照，当前实现及验证以本设计与 `validation/merge-review-20261215.md` 为准。


### 2026-12-16 本轮修订

按用户确认修复模型级联、受控文件读取、权限展示/预检、长知识条目分页及技能即时勾选。问题 6、7 保持忽略；验证和发布边界见 validation/usability-review-20261216.md。
