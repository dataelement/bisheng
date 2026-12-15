# Design: 日常模式与深度研究共用知识库检索，并提升检索效果

> **本文档定位 — 现状快照（Why this How）**。需求口径见 [spec.md](./spec.md)，执行流水见 [tasks.md](./tasks.md)。

**关联**: [spec.md](./spec.md) · [tasks.md](./tasks.md)
**版本**: v3.2.0-beta1
**最后更新**: 2026-12-11（实现完成，按 code review 同步）

---

## 1. 目标与非目标

- **目标**：工作台两种模式的 agent 只用一个知识库检索工具 `search_knowledge_bases`。这个工具按条数返回结果，标签过滤在召回之前生效，可选 rerank，并配有检索策略提示词。
- **非目标**：
  - 不改工作流、助手、知识空间问答、开放 API 检索接口的检索。它们走 `retrieval_engine.py` 或各自节点，与本工具无关。
  - 不改每个知识库的召回参数（Milvus/ES 各 100 条、`ef=110`、RRF 0.5/0.5）。
  - 不改问答知识库（type=1）的准入；不加相邻段落扩展。

---

## 2. 关键约束

- **C1 分层**：标签名到文件 id 的解析、标签清单的汇总放在 knowledge 领域：扩展 `KnowledgeSpaceTagFilterService`，查询写在它的 repository（`list_tagged_file_ids` 的同一个 repository）里。`chat_service` 只调用这个服务，不再直接用 `TagDao` 或 `KnowledgeFileDao`。现有的 `_resolve_tag_filter_file_ids` 和标签抽样代码一并删掉。
- **C2 双数据库**：新增一列 `linsight_session_version.knowledge_space_tag_filters`（JSON，可空）。走 alembic，在 MySQL 和 DM8 上都要验证。
- **C3 多租户**：rerank 模型从当前租户的 `knowledge_llm` 系统模型设置里读。F005 规定每个租户只读自己的配置行，不回落到根租户（`model_default_repository.py:_resolve`）。这一点正好满足 spec AC-26，不需要新逻辑。
- **C4 权限**：文件可见性仍由 `queryChunksFromDB` 的空间可见性判断、索引预过滤和结果层后过滤共同保证。标签只能缩小候选文件集合；rerank 只对已经过权限过滤的段落排序（AC-23）。
- **提示词和工具同步**（`linsight/AGENTS.md`）：检索策略和知识库说明只在工具实际绑定时出现。
- **多节点（C8）**：本特性不新增进程间共享状态。标签过滤存在会话版本行里，worker 恢复任务时从数据库读。
- **版本契约**：本特性在 release-contract 表 1 登记「工作台知识库检索设置」（默认条数、rerank 槽位）。

---

## 3. 方案对比与选定

### 决策 1：统一到哪个工具

- **备选**：
  - A. 用日常工具 `chat_service._build_knowledge_search_tool`，删掉 `SearchKnowledgeBase`。
  - B. 保留两个工具，只给深度研究补上标签和条数。
  - C. 另写一个新工具，两种模式都改用它。
- **选定**：A。
- **原因**：日常工具已经接好了统一装配（`tool_assembly.assemble_tools`）、引用句柄、读图和知识库图片暂存、多库查询、标签参数。深度研究的工具只多了一个 `limit`。方案 B 是现状，两个工具的行为会继续分叉。方案 C 改动最大，又没有额外收益。
- **何时该重新考虑**：深度研究需要日常模式不该有的检索能力时（例如跨轮去重已经看过的段落），在同一个工具上按 profile 加开关，不要再拆成两个工具。

### 决策 2：深度研究怎么拿到这个工具

- **备选**：
  - A. `task_exec` 直接调 `_build_knowledge_search_tool`，业务工具仍由 `assemble_planned_tools` 构建。
  - B. `task_exec` 改调 `assemble_tools`，所有工具一起换。
- **选定**：A。
- **原因**：B 会同时改变深度研究的业务工具、代码执行器和工作区的装配方式，超出本特性范围，回归面也大。A 只替换知识库工具，三条路径（新开、继续、恢复）改同一个辅助函数。
- **何时该重新考虑**：要把深度研究的全部工具装配迁到 `assemble_tools` 时，一并去掉这个辅助函数。

### 决策 3：可检索知识库之外的 id

- **备选**：
  - A. 现在日常工具的做法：所有 id 都不在白名单内时，改为检索全部白名单知识库（`chat_service.py:886-888`）。
  - B. 拒绝白名单外的 id，在结果里告诉 agent 原因；白名单内的照常检索。
- **选定**：B（spec AC-03）。
- **原因**：A 让 agent 以为自己检索了指定的库，结果却来自别的库。深度研究原来就是拒绝。拒绝的说明列出可用的 id，agent 下一次调用就能改正。
- **何时该重新考虑**：评测显示某类模型经常编造 id，导致检索次数明显增加时。

### 决策 4：结果条数在哪里截断

- **备选**：
  - A. 每个知识库各取 `top_k` 条。
  - B. 跨库合并（以及可选的 rerank）之后，统一取前 `top_k` 条。
- **选定**：B。
- **原因**：A 让返回条数随知识库个数成倍增加，而且不相关的库也会占名额。B 下 `top_k` 是 agent 实际拿到的条数，和参数的含义一致。
- **参数**：
  - 默认值在 `knowledges.agent_search.default_top_k`，定为 10。评测中深度研究的模型每次都显式传了 `top_k`（154 次，多数为 15 或 20），默认值只影响不传参数的模型和日常模式（eval-report.md §3）。
  - 上限 `max_top_k`，定为 50，评测中最大只用到 30。超出时按上限截断，不报错（AC-09）。
  - 结果首行写一条元信息：命中条数、返回条数、是否经过 rerank（AC-10、AC-21）。
- **何时该重新考虑**：评测显示 agent 很少调整 `top_k`，而且默认值下证据经常不足时，调大默认值。

### 决策 5：标签过滤在哪一层生效

- **备选**：
  - A. 现状：召回 100 条之后，按文件 id 后过滤。
  - B. 先把标签解析成文件 id 集合，作为候选文件范围下推到 Milvus 和 ES。
  - C. 召回后过滤加扩召回重试。
- **选定**：B。
- **原因**：A 在标签范围窄时常常一条都不剩（AC-14 不满足）。B 复用已有的业务范围下推：`KnowledgeFileVisibilityService.build_index_prefilter(candidate_file_ids=...)` 遇到业务范围时一定下推，即使文件数超过阈值也用 IN 或 NOT-IN，不会退化成只做后过滤（`knowledge_file_visibility_service.py:138-196`）。C 的成本更高，而且仍然不能保证覆盖。
- **做法**：
  - `queryChunksFromDB` 新增入参 `candidate_file_ids: dict[int, list[int]]`（每个知识库一组候选文件 id），由工具层计算，不再读 `UseKnowledgeBaseParam.knowledge_space_tag_filters`。这个字段保留，只用于提交时校验和保存选定标签。
  - 选定标签不再限于知识空间，组织知识库（`source=organization`）选了标签也按同样方式生效。
  - 工具层负责解析：
    1. 按名字查出标签 id。标签的作用域是业务对象：空间用 `TagBusinessTypeEnum.KNOWLEDGE_SPACE`，文档知识库用 `KNOWLEDGE`，写法同 `retrieval_engine.resolve_*_file_ids_by_tags`。
    2. 每个标签查一次关联文件，ANY 取并集，ALL 取交集。
    3. 用户有选定标签时，再和选定标签的文件集合取交集。
  - 选定标签仍先经过 `KnowledgeSpaceTagFilterService.validate_selection` 校验（标签可能已被删除）。
  - 某个知识库的候选集合为空时，不检索这个库。`queryChunksFromDB` 返回一条 `NO_SCOPED_FILES_ERROR` 失败项，工具层把它转成 `retrieval_summary.notes` 里的一句说明，不渲染成失败卡片（AC-16）。
  - 标签名先去掉首尾空格，再按原样精确匹配，区分大小写。MySQL 默认排序规则查询时不区分大小写，但工具层按原名取结果，所以两种数据库表现一致。
  - 某个知识库的标签解析出错（例如数据库连接打满）时，只把这个库记为失败并跳过，其他库照常检索。不能退回「不限范围」检索，那样会扩大标签范围。
- **何时该重新考虑**：单个知识库的标签文件数大到 IN 列表影响 Milvus 性能时（超过万级），改为在索引里写标签字段。

### 决策 6：rerank 放在哪一步

- **备选**：
  - A. 沿用 `KnowledgeRetrieverTool.rerank`，每个知识库各做一次。
  - B. 在工具层、跨库合并之后做一次，候选池取前 N 条。
- **选定**：B。
- **原因**：A 的调用次数随知识库个数增加，而且各库的分数不能放在一起比较，多库结果仍只能按名次交错。B 每次检索只调一次 rerank，跨库按同一个相关度排序（AC-19）。候选池上限 `knowledges.agent_search.rerank_candidate_size` 定为 50，用来控制成本和延迟：评测中合并后的命中为 62–73 条，单次 rerank 中位数 1.3 秒、P90 1.6 秒（eval-report.md §3）。
- **做法**：
  - 读 `LLMService.aget_knowledge_llm(slots=("rerank_model_id",))`，模型 id 为空时跳过 rerank。
  - 用 `LLMService.get_bisheng_rerank(model_id=..., app_type=当前运行类型, user_id=...)` 构造模型。用量检查和计量由 `BishengRerank` 上已有的 `wrapper_bisheng_model_limit_check_async` 负责（AC-22）。
  - 调用失败时，`logger.opt(exception=True).warning` 记录日志，结果保持合并后的原顺序，元信息写「本次结果未经重新排序」（AC-21）。
- **何时该重新考虑**：rerank 延迟让单次检索超过可接受时长（看 §7 日志里的耗时）时，调小 N 或改成异步。

### 决策 7：rerank 模型配置放在哪里，是否自动填充

- **选定**：
  - 放在 `KnowledgeLLMConfig.rerank_model_id`，注册为 `knowledge_llm` 的模型槽位。需要改 `default_reference_extractor.KNOWLEDGE_MODEL_SLOTS`，在 `model_default_slot_types` 里返回 `{"rerank"}`，这样引用索引和删除保护会自动生效。
  - **不**加进 `system_model_autofill.SLOTS`。
- **原因**：
  - 这是租户级的系统模型设置，和 embedding、摘要模型放在同一页，界面已经有现成的 rerank 选项列表（`SystemModelConfig.tsx:115`）。
  - 不自动填充，是因为一旦填充，管理员新增一个 rerank 模型就会悄悄改变所有检索的排序。spec AC-20 要求未配置时保持原排序，所以必须由管理员显式选择。
- **子租户**：F005 在挂载子租户时会复制一份根租户的设置（`child_model_snapshot`）。复制出来的就是子租户自己的配置，挂载之后不再跟随根租户（AC-26）。

### 决策 8：知识库列表和检索策略写在哪里

- **选定**：
  - 知识库清单（id、名称、描述、可用标签）只写在工具描述里。删掉深度研究首条消息里的「可用知识库」块，也删掉「委派时在 description 里写 knowledge_id」的规则。
  - 检索策略写成一段由工具名生成的文字，主图（direct、planned）和子代理共用，替换子代理模板里原来的那一行。
- **原因**：子代理拿到的是同一个工具实例，它的描述里本来就有知识库清单。`agent_factory.py:856` 的注释说明了：只有旧工具才需要在委派时写明 id。只保留一个出处，提示词和工具就不会不一致。
- **标签清单**：
  - 改成按知识库汇总「至少关联了一个文件的标签」，按文件数从多到少排列，最多列 `knowledges.agent_search.tag_list_limit` 个（初值 100），超出时写明还有多少个没列出（AC-17）。
  - 替换 `chat_service.py:1044-1085` 中「只看前 500 个文件、最多 50 个」的抽样。

---

## 4. 系统现状（接手必读）

### 4.1 数据流（改动后）

1. **日常模式**：`direct_run._default_assemble` 调 `assemble_tools`，再调 `_knowledge_tool`，最后到 `chat_service._build_knowledge_search_tool`。
2. **深度研究**：`task_exec` 的三条路径（`:1235` 恢复、`:1350` 继续、`:1525` 新开）调新辅助函数 `_build_task_knowledge_tool(session_model)`：
   - 用 `_resolve_user_knowledge_bases` 生成 `knowledge_bases_info`；
   - 从会话版本读 `knowledge_space_tag_filters`，填进 `selected_tag_id`；
   - 调 `_build_knowledge_search_tool`。
3. **工具执行** `_search(knowledge_base_ids, query, filters, top_k)`：
   1. 按白名单拆出合法 id 和越权 id（决策 3）。
   2. 解析标签，得到每个知识库的候选文件 id（决策 5）。
   3. 调 `WorkStationService.queryChunksFromDB(..., candidate_file_ids=...)`：每个知识库各自召回、做 RRF 融合、做权限后过滤，然后跨库交错合并，最多 100 条。
   4. 可选 rerank（决策 6），然后取前 `top_k` 条（决策 4）。
   5. 生成引用句柄、做图片标注、格式化。结果顺序是：元信息行、失败说明、段落。
4. **超长结果**：仍由 `agent_factory._result_budget` 按 F028 转存，不改。

### 4.2 对外字段约定

| 字段 | 类型 / 格式 | 说明 | 谁消费 |
|---|---|---|---|
| 工具名 | `search_knowledge_bases` | 两种模式唯一的知识库工具名 | 模型；前端按工具名渲染知识库卡片 |
| 工具参数 `top_k` | int，可选 | 缺省取配置值；超过上限按上限截断 | 模型 |
| 工具参数 `filters.knowledge_base_filters[].tags / tag_match_mode` | list[str] / `ANY`\|`ALL` | 在召回之前生效；ALL 不再返回 400 | 模型 |
| 结果元信息行 | `{"retrieval_summary": {"matched": n, "returned": m, "reranked": bool, "notes": [...]}}` | 第一行。notes 放越权 id、标签无文件、rerank 失败等说明 | 模型；前端需要跳过这一行（见 §6） |
| `KnowledgeLLMConfig.rerank_model_id` | int \| null | 租户级 rerank 模型 | platform 设置页、检索工具 |
| `knowledges.agent_search` | `{default_top_k, max_top_k, rerank_candidate_size, tag_list_limit}` | 系统配置，不提供界面 | 检索工具 |
| `linsight_session_version.knowledge_space_tag_filters` | JSON `{space_id: tag_id}`，可空 | 深度研究提交时保存的选定标签 | `task_exec` |

### 4.3 模块职责

| 模块 / 文件 | 职责 | 不做什么 |
|---|---|---|
| `workstation/.../chat_service.py::_build_knowledge_search_tool` | 参数、白名单、标签解析、rerank、截断、格式化 | 不做权限判断 |
| `workstation/.../workstation_service.py::queryChunksFromDB` | 每个知识库的召回、融合、权限过滤、跨库合并 | 不懂标签名，只接收候选文件 id |
| `knowledge/.../knowledge_file_visibility_service.py::build_index_prefilter` | 把候选文件和可见文件合成 Milvus/ES 过滤条件 | 不变 |
| `linsight/domain/task_exec.py` | 准备深度研究的知识库清单和选定标签 | 不再构建自己的检索工具 |
| `linsight/.../agent_factory.py` | 生成检索策略提示词 | 不再维护两个工具名 |

---

## 5. 已知坑 / 反直觉事实

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 1 | 深度研究提交时，`chat_service` 构造 `LinsightQuestionSubmitSchema` 会丢掉 `knowledge_space_tag_filters`（`chat_service.py:1444-1459`）。前端其实已经在传这个字段 | 只改工具，用户选定的标签在深度研究里仍然不生效 | 提交 schema 和会话版本都加上这个字段 |
| 2 | 只要传了业务范围，`build_index_prefilter` 一定下推，超过 5000 也会用 IN | 误以为大标签会退化成后过滤，又加一层多余的后过滤 | 不加后过滤；测试里断言大集合走 IN/NOT-IN |
| 3 | 标签按业务对象隔离：空间的标签挂在 `KNOWLEDGE_SPACE`，文档知识库的标签挂在 `KNOWLEDGE`，文件关联分别是 `SPACE_FILE`、`KNOWLEDGE_FILE` | 按名字全局查标签，会把别的知识库的同名标签算进来 | 解析时带上 business_id |
| 4 | 子代理会把整个 `task` 描述当作唯一的输入，但同时能看到工具描述 | 删掉首条消息里的知识库块后，误以为子代理找不到知识库 | 知识库清单只放在工具描述里；测试断言子代理绑定的工具描述里有清单 |
| 5 | 已暂停的深度研究恢复时，图必须和暂停前用同一套工具（工具名也算） | 升级前暂停的任务恢复时，工具名从 `search_knowledge_base` 变成 `search_knowledge_bases`，历史消息里有对旧工具名的调用 | 历史里的旧调用已经有结果，不会重放；新调用只会用新名字。恢复测试覆盖升级前的检查点 |
| 6 | 日常模式工具名比旧工具多一个字母 s，`agent_factory._KB_TOOL_NAMES` 兼容两个名字 | 收敛后漏改某处判断，提示词或读图中间件按旧名字判断 | 收敛成单一常量，全仓搜索旧名字 |
| 7 | 管理员新增模型时会自动填充空槽位（`system_model_autofill`） | 把 rerank 注册进去以后，新增一个 rerank 模型就会悄悄开启重排 | 决策 7：不注册 |
| 8 | 深度研究中途失败时，`tool_loop_middleware.assemble_partial_result` 会按工具名 `search_knowledge_base` 收集检索结果，拼进「检索到的关键资料」（`tool_loop_middleware.py:53`）。它为了避免循环导入，在本地单独写了一份工具名 | 改名后，失败时补救出来的结果里不再有检索资料，而且不报任何错 | 改成新工具名，并且继续认旧名字（升级前暂停的任务，见坑 5）；补两条测试 |
| 9 | `ToolServices.get_linsight_tools` 在深度研究的工具树里登记了 `tool_key="search_knowledge_base"`（id 100001），只用于界面展示 | 误以为删掉旧工具后，这里也要一起删掉 | 保留 id 和展示名，只把 `tool_key` 改成新名字；实现时核对前端有没有按 `tool_key` 判断 |
| 11 | 深度研究的 `LinsightCitationScope` 和日常的 `DailyCitationScope` 接口不同：前者的 `record_seen` 是异步的；句柄关闭或分配失败时，前者保留原始来源标识（F069 AC-17），后者不显示编号（F075 AC-17） | 统一工具直接调用日常的句柄函数，深度研究的来源记录丢失，或在 Redis 故障时引用全部消失 | `daily_citation.handles_for_chunks` 按 scope 类型分支；citation scope 在工具构建前创建（`task_exec._run_citation_scope`），工具闭包和 agent 共用 |
| 10 | `stream_event_mapper` 按名字片段 `search_knowledge` 识别知识库步骤，并从 `<file_title>` 里提取命中文件 | 以为前端的命中列表要跟着改 | 新旧名字都能匹配；新增的 `retrieval_summary` 行不带 `<file_title>`，不影响命中列表 |
| 12 | 组织知识库带上标签范围后，会走 F048 `knowledge_file` 的文件级可见性判断（`build_index_prefilter` → `_batch_visible_file_ids`）；不带标签时仍按整库放行 | 以为组织知识库的标签检索和以前一样整库放行；或反过来以为这是新引入的风险 | 与助手、工作流的知识库检索一致（`retrieval_engine.py:362` 对文档知识库同样调用 `build_index_prefilter`）。E2E 只覆盖了知识空间，组织知识库的标签检索要在手动验证里用非 admin 账号补一次 |
| 13 | 标签解析会访问数据库，原来这一步在每个知识库自己的 try 里 | 统一后放在 try 外面时，一次数据库错误就让整轮对话或整个深度研究任务失败（code review 发现，已修） | `chat_service._build_knowledge_search_tool` 对每个知识库单独捕获，失败只记这个库；测试 `test_tag_resolution_error_*` |

---

## 6. 对外契约与依赖

### 6.1 我提供给别人的（Outgoing）

| 契约 | 形式 | 谁在用 | 变化 |
|---|---|---|---|
| `search_knowledge_bases` 结果 | 工具结果（JSON 数组，每行一项） | 模型；client 前端按 `<retrieval_error>` 渲染失败卡片 | 新增第一行 `retrieval_summary`。实现时核对 client 对工具结果的解析，必要时让它跳过这一行 |
| `KnowledgeLLMConfig` | 系统模型设置接口 `/api/v1/llm/knowledge` | platform 设置页 | 新增可选字段 `rerank_model_id`。保存接口整体覆盖配置，旧前端（升级时浏览器缓存的旧页面）保存时不传这个字段，会把它清成未配置；前后端同版本发布，所以只影响升级当时的旧页面 |
| `linsight_session_version` 表 | 数据库 | 深度研究开放 API 的查询接口 | 新增可空列，不进开放 API 的响应 |
| `search_knowledge_base`（旧工具） | 工具名 | 升级前暂停的任务 | 删除，见 §5 坑 5 |

### 6.2 我依赖别人的（Incoming）

| 依赖 | 形式 | 风险点 |
|---|---|---|
| F004 统一运行骨架 `agent_factory.create_linsight_agent` | 内部 API | 提示词生成依赖实际绑定的工具名 |
| F028 `ToolResultBudgetMiddleware` 和知识库预算 | 中间件 | `top_k` 变小后转存会变少，但仍需要它兜底 |
| F005 系统模型设置按租户隔离 | 数据契约 | 如果将来改成跟随根租户，AC-26 会失效 |
| `BishengRerank` 和 rerank 服务商 | 模型调用 | 服务商超时或下线时走决策 6 的失败处理 |
| 标签数据（含自动打标签） | `tag` / `tag_link` 表 | 标签只挂在文件上，不进索引；这是决策 5 只能用文件 id 下推的原因 |

---

## 7. 测试与可观测

- **单元测试**：工具层的白名单、标签解析（ANY/ALL/选定标签取交集/空集合）、`top_k` 截断位置、rerank 成功和失败、元信息行；`queryChunksFromDB` 的候选文件下推；`agent_factory` 的提示词和工具同步；`task_exec` 三条路径绑定同一个工具；`default_reference_extractor` 的新槽位。
- **权限**：用非 admin 账号，在「标签范围内有无权查看的文件」场景下断言结果里没有这些文件。
- **评测**：用 `tools/taskmode_eval` 跑三组：改动前、统一工具、统一工具加 rerank，每组 `--repeat 3`。用例只取选了知识空间的 5 条，环境是 114。从 worker 日志统计每个任务的检索次数、`top_k` 和 token。结果和参数定稿见 eval-report.md。
- **手动验证**：测试环境是 116（地址和账号见 `.claude/docs/dev-environments.md`）。合入 release 后由 CI 自动部署；功能分支用 `~/.claude/scripts/bisheng-remote-pytest.sh` 跑后端测试，一次只跑一个 run。
  1. 用非 admin 账号打开 `http://192.168.106.116:3001/workspace/`，选一个带标签的知识空间并选定一个标签，提一个标签范围内才有答案的问题。
  2. 同样的问题打开「深度研究」再问一次。
  3. 在执行过程里展开知识库步骤，对照日志 `[search_kb]` 行的 matched、returned、reranked。
  4. 在平台「模型 → 系统模型设置 → 知识库模型」里配置、清空 rerank 模型，重复第 1 步，观察 reranked 的变化。
- **日志**：工具每次调用打印一行 `[search_kb]`，包含 kb_ids、候选文件数、matched、returned、rerank 是否启用、rerank 耗时（毫秒）、失败原因。

---

## 8. 后续改进 / 不打算做的事

- 相邻段落扩展、近似重复段落去重：等评测结果出来再决定。
- 问答知识库的召回：另起需求。
- 在索引里写标签字段：只有标签文件数大到 IN 列表影响性能时才考虑（决策 5）。

---

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-12-10 | 初版 | spec ★ 确认 |
| 2026-12-11 | 实现完成：决策 4、6 的参数按评测定稿（eval-report.md）；决策 5 补候选文件入参、组织知识库选定标签、标签名匹配规则、AC-16 改放 notes、标签解析单库失败；§5 补坑 12、13 | T011 评测和 `/sdd-code-review` |
