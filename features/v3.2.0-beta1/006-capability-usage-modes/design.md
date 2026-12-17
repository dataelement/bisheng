# Design: 工具与技能的使用方式与按需加载

> **本文档定位 — 现状快照（Why this How）**
>
> - `spec.md` 回答 **做什么**（目标、AC、边界）
> - `design.md`（本文）回答 **为什么这么实现**：关键决策、运行时不直观的事实、对外契约
> - `tasks.md` 是 **流水账**：拆了哪些任务、做了什么改动
>
> 调整原则（详见 `docs/SDD-Guide.md` §3-§4）：
> - 实现变化 → **覆盖更新本文档**，只留"今天的状态"、不留旧快照；但每个决策保留"为什么 + 被否方案"和坑（护栏，见 §3/§5）
> - **偏差分级**：推翻已 ★ 确认的决策 → 停下与用户重新确认；纯实现细节 → 直接改 design，不必停
> - `tasks.md`「实际偏差记录」只留一行指针（如"T7 偏离 → 更新 design 决策3"），论证在本文档，不重复

**关联**: [spec.md](./spec.md) · [tasks.md](./tasks.md) · [upgrade.md](./upgrade.md)
**版本**: v3.2.0-beta1
**最后更新**: 2026-12-17（第五版之后：114 部署验证，新增坑 #60；见 tasks.md）

**路径约定**：没有前缀的路径相对 `src/backend/bisheng/`；`platform:` 指 `src/frontend/platform/src/`；`client:` 指 `src/frontend/client/src/`；`ui:` 指 `src/frontend/packages/ui/src/`。行号以工作树 `feat/3.2.0-beta1-006-capability-usage-modes` @ `cb79c2eb0c` 为准。标「未核实」的条目没有用代码或运行结果证实，汇总在 §8.3。

**术语**：沿用 spec §0（使用权限、工具组、工具、使用方式、个人开关、操作过个人开关、已开启、勾选、直接挂载、按需加载、专用入口工具、固定接线工具）。本文新增四个术语：

- **可搜索池**：一次运行里 `search_tools` 能找到的工具，即已开启、没有直接挂载、也不是专用入口工具或固定接线工具的工具。
- **技能依赖池**：已开启技能声明依赖、用户有使用权限、但不在直接挂载和可搜索池里的工具。
- **迁移标记**：`config` 表里 key 为 `capability-usage-modes:{tenant_id}` 的一行，记录该租户升级迁移进行到哪个阶段。
- **空窗期**：新版本开始服务到该租户迁移标记变为 `done` 之间的时间。

---

## 1. 目标与非目标

**主线结论**：本特性把「使用方式」从工作台配置 JSON 移到工具组和技能的行上，并用一个纯函数 `is_opened(mode, explicit)` 判定「已开启」。页面、输入框、运行时、桌面端「工作」模式都调用这个函数。运行时在每次运行开始时算出三份清单：直接挂载、可搜索池、技能依赖池。可搜索池和技能依赖池交给新中间件 `DeferredToolsMiddleware`，它提供 `search_tools`；工具失败转成错误结果由另一个始终挂载的中间件 `ToolErrorToMessageMiddleware` 负责。升级时，一个后台迁移把旧「可用工具」名单转成工具组的使用方式，并为已有用户（含已停用的用户和租户）补写个人开关，让输入框的可选范围与升级前一致；迁移完成前，读取路径按旧语义处理「没有记录」，不出现全员为关。

| 区域 | 一句话 | 决策 |
|---|---|---|
| 存储与判定 | 工具组加两列；「没有记录」的含义从「开」改为「看使用方式」（本租户迁移完成后才生效）；个人开关豁免挂在 `ToolExecutor` 实例上 | 1–8 |
| 新装与升级 | 三个创建点写新装默认值和迁移标记；升级迁移在 API 启动时后台执行，可重复执行 | 9–16 |
| 运行时 | 服务端算三份清单；`search_tools` 用进程内 BM25；已加载工具存在图状态的私有键里；工具失败一律转成错误结果 | 17–23 |
| 管理端 | 复用 `ToolUsageSelect`，选择后立即保存；删除「可用工具」整条组件链 | 24–29 |
| 用户端 | 输入框只显示已开启项；默认勾选「只预勾一次」；裁剪移到布局层；1000 行虚拟化 | 30–37 |

- **目标**：管理员在「构建 > 工具与技能」一处为每个工具组和企业技能设置使用方式。用户在「工具与技能」页用个人开关决定哪些项进入输入框。没有勾选的已开启工具由 agent 通过 `search_tools` 按需加载。
- **非目标**：
  - 不按单个工具或按用户设置使用方式（spec 范围边界）。
  - 不改授权模型：使用权限仍由 F048 动作运行时决定（`permission/application/business_authorization.py:219`）。
  - 不改助手和工作流的工具与技能选择（INV-ASST-02）。
  - 技能不进入 `search_tools`。
  - 勾选不跨浏览器同步。
  - 不恢复 Root→Child 工具共享（决策 8）。

---

## 2. 关键约束

全局铁律见 `docs/constitution.md`。本特性涉及的条款和本特性特有的约束如下。

| 约束 | 对本特性的具体要求 | 落在哪 |
|---|---|---|
| C1 分层 | 新的写入放进 repository，不新增 DAO 入口 | 决策 2（`tool/domain/repositories/tool_usage_mode.py`） |
| C2 双 DB | 新列用 Integer NOT NULL + server_default 0，不加 CHECK 约束；复核 SQL 给 MySQL 和 DM8 两种写法 | 决策 1；§5 坑 #22 |
| C3 租户隔离 | 阶段 A 对 `t_gpts_tools_type`、`linsight_skill` 的批量写用 `apply_strict_tenant_filter`（`core/database/tenant_filter.py:326`）。`config` 表没有 `tenant_id` 列（`common/models/config.py:30-46`），阶段 B 的读写只靠 key 前缀 `user-tool-availability:{T}:` 隔离，末尾冒号不能省；脚本只在跨租户枚举时 bypass | 决策 10；§5 坑 #21 |
| C4 权限 | 所有使用权限判定走 `batch_check_business_actions`；权限运行时未就绪时迁移跳过阶段 B，不放行 | 决策 9、13 |
| C5 错误码 | 新错误码 `ToolUsageModeReadOnlyError` 建议 15041、`ToolUsageModeMigratingError` 建议 15042（`common/errcode/tool.py` 当前最大为 15040，:122），实现时按 C5 的命令复核 | 决策 2 |
| C8 多节点 | 迁移用每租户 Redis 锁（逐批续期、按 token 释放）加条件更新的迁移标记；迁移未完成时读取路径按旧语义，不静默降级（C8「Fail loudly」，`docs/constitution.md:180-181`）；已加载工具存进 checkpointer 状态，不存进程内存；技能依赖只缓存按内容哈希寻址的不可变数据 | 决策 3、9、10、20；§5 坑 #36 |
| Alembic | `down_revision` 必须是唯一 head，实现时用 `uv run alembic heads` 和 `test/database/test_alembic_single_head.py` 确认（`core/database/alembic/AGENTS.md` §0-§2） | 决策 1；§5 坑 #9 |
| 规模 | 一个用户最多约 1000 个已开启工具：工具菜单 300 ms 内打开，搜索每字 100 ms 内更新（AC-32）；执行器装配的个人开关查询必须是常数次 | 决策 3、36 |
| 框架版本 | deepagents 0.7.39、langchain 1.5.0、langgraph 1.2.22、langgraph-prebuilt 1.1.0（`uv.lock:1300-1301,2418-2419,2626-2627,2656-2657`）。决策 18、20 依赖这些版本的行为 | §6.2 |
| 前端 | client 的 Recoil 冻结，不新增原子；platform 测试是 Vitest；文案不出现租户字样（`src/frontend/AGENTS.md` 单租户规则） | 决策 29、33、37 |
| 发版 | 后端、platform、client 必须同一批发布；发版线 `feat/3.2.0-beta1`（spec D4） | upgrade.md |

---

## 3. 方案对比与选定

### 3.1 存储、已开启判定与管理接口

#### 决策 1：工具组的使用方式存成 `t_gpts_tools_type` 上的两个整数列

- **备选**：
  - A. `t_gpts_tools_type` 加 `default_checked`、`auto_enabled` 两列（Integer NOT NULL，server_default 0）。
  - B. 加一个 `usage_mode` 字符串列。
  - C. 在 `t_gpts_tools`（单个工具）上加列。
  - D. 新建租户级映射表 `(tenant_id, tool_type_id, mode)`。
- **选定**：A。读取端固定优先级：两列同为 1 时按自动启用处理。
- **原因**：
  - 使用方式的单位是工具组，授权单位也是工具组（`set_availability` 对 `category.id` 查 `visible`，`dsh/domain/services/capability_catalog.py:195-197`），所以不选 C。
  - 技能已经用同名同型的两列表达同一组三选一（`linsight/domain/models/linsight_skill.py:64-87`）。工具用同样的两列，后端可以共用 `usage_mode_of()`，管理端可以原样复用 `toolUsageOf` / `withToolUsage`（`platform:components/LinSight/ToolUsageSelect.tsx:6,13,18`）。
  - 升级迁移的输入 `ToolConfig` 正好是这两个布尔（`api/v1/schemas.py:467-476`），一对一映射。
  - D 要在子租户和根租户之间做行投影；今天每个租户的内置工具组都是本租户自己的一行（§5 坑 #8），A 天然按租户隔离。
- **代价**：两列可能同时为 1。写入端互斥（决策 2），读取端按上面的优先级。不加 CHECK 约束，避免 DM8 方言差异。
- **何时该重新考虑**：出现第四种使用方式，或产品要求按单个工具设置使用方式。

#### 决策 2：一次调用设置使用方式；只有租户管理员能改本租户的行；可编辑性由后端逐行返回

- **备选**：
  - A. 新增 `PATCH /api/v1/tool/{tool_type_id}/usage-mode` 和 `PATCH /api/v1/linsight/skill/{name}/usage-mode`，请求体是枚举 `usage_mode`，在一个事务里写两列。权限为 `UserPayload.get_tenant_admin_user`（`common/dependencies/user_deps.py:50-75`），并要求行的 `tenant_id` 等于当前租户。`GET /api/v1/tool` 每行返回 `usage_mode_editable`。
  - B. 沿用技能的两个独立 PATCH（`/default-checked`、`/auto-enabled`，`linsight/api/endpoints/skill.py:230-247`），工具也做两个，前端先后调两次。
  - C. 权限用工具组的 ReBAC `edit` 或行上的 `manage_permission`（`platform:pages/BuildPage/tools/index.tsx:94-95`）。
  - D. 前端自己推算能否编辑（`canManageWorkbenchConfig(user)` 加租户比较）。
- **选定**：A。
- **原因**：
  - B 的两次调用不在一个事务里。`LinsightSkillDao.set_default_checked` 不检查 `auto_enabled`（`linsight_skill.py:335-349`），中途失败会留下两个标记同时为真的行。
  - C 会越权。API 工具和 MCP 工具的创建者通常拥有自己工具组的 `edit`。使用方式是租户级策略：设为自动启用后，每个有使用权限的用户每次发送都会挂载它并产生计费。旧「可用工具」也只有租户管理员能写（`workstation/api/endpoints/config.py:131-140` 依赖 `get_tenant_admin_user`）。
  - D 依赖前端知道「当前租户」。`User` 同时有 `tenant_id` 和 `leaf_tenant_id`（`platform:types/api/user.ts:31,40`），前端推算会和后端检查分叉。前端只在字段缺失时按只读处理。
  - 技能接口在 `update_switches`（`linsight_skill.py:290-353`）里实现：增加 `default_checked` 参数并强制互斥；技能停用（AC-05）或为个人技能时抛 `SkillValidationError`；设为自动启用时清除「推荐」（AC-06）。旧的两个 PATCH 保留，内部改走 `update_switches`，因为 F005 的 e2e 仍在用 `/auto-enabled`（`src/backend/test/e2e/test_e2e_f005_auto_enabled_capabilities.py:71,130`）。
  - 工具接口拒绝专用入口工具（知识库检索）。
  - 根租户（tenant 1）下 `get_tenant_admin_user` 只放行全局超管（`user_deps.py:68-75`），与技能管理接口口径一致（§5 坑 #7）。
  - **空窗期保护（AC-14）**：本租户迁移标记不存在，或 `phase` 还没到 `modes` 时，工具和技能的 `usage-mode` PATCH、以及保留的 `/default-checked`、`/auto-enabled` 都返回 `ToolUsageModeMigratingError`（15042，「升级迁移进行中，请稍后再试」）。否则管理员在阶段 A 提交前设的值会被阶段 A 覆盖。阶段 A 是一个短事务，空窗通常只有启动后的几秒到几分钟。
- **何时该重新考虑**：产品要求部门管理员或工具组 owner 也能设置使用方式。

#### 决策 3：「已开启」由一个纯函数判定；显式记录优先，缺省看使用方式

```
is_opened(mode, explicit) =
    True               if mode == "auto"        # 自动启用忽略个人开关
    explicit           if explicit is not None  # 操作过个人开关（含 AC-11 迁移写入的记录）
    mode == "default"  otherwise                # 没操作过：默认勾选为开，用户自选为关
```

个人技能不套这条规则：`explicit if explicit is not None else True`（AC-26）。判定的前提是用户有使用权限、工具组或技能未删除、技能已启用。

- **备选**：
  - A. 保留今天的存储（`config` 表，key `user-tool-availability:{tenant}:{user}:{tool_id}` / `user-skill-availability:…`，值 `"true"`/`"false"`，`tool/domain/repositories/user_availability.py:13-46`），只改「没有记录」的含义。
  - B. 每用户一行 JSON，存已开启 id 列表。
  - C. 保留「没有记录 = 开」，另加「迁移前用户」标记。
- **选定**：A。
- **原因**：
  - 旧 UI 只在用户切换开关时调 `save`（`user_availability.py:31-46`），所以已有记录在新规则下都表示「操作过个人开关」，不需要改写。
  - AC-23、AC-24 直接由规则得出，修改使用方式时不批量改用户记录。自动启用期间残留的 `"false"` 记录（自动启用忽略它，`linsight/domain/services/user_skills.py:64-65`）在改回用户自选后重新生效，正是 AC-23 的「含自动启用之前就关闭过的用户」。
  - C 不可行：升级后新授权的工具也会被当成开，OpenFGA 元组没有授权时间可以区分。
  - 仓储改为一次读出该用户全部显式记录：`explicit_states(user_id) -> dict[int, bool]`（替换 `disabled_ids`，:19-23）和 `explicit_states_sync`。`_init_tools` 今天对每个工具调一次 `is_enabled_sync`，再解析租户配置找自动启用项（`tool/domain/services/executor.py:418-423`，`workstation/domain/services/workstation_service.py:634-643`），是 N+1；改动后每次装配只查 1 次。
  - 使用方式、个人开关都直接读 DB，没有缓存。100 秒 Redis 缓存只作用于 `config:initdb_config`（`common/services/config_service.py:522-555`），所以修改后下一次请求就生效，多节点一致。**约束**：不要把使用方式放进 initdb_config。
  - **迁移完成前按旧语义读（C8）**：本租户迁移标记的 `phase` 不是 `done` 时，`is_opened` 按旧语义处理：`explicit is not False` 即为开（与 `user_availability.py:25-29` 的 `!= "false"` 一致），自动启用照旧为开。这样空窗期和迁移失败都不会让全员工具和技能变为关，执行器也不会拒绝调用（C8 禁止静默降级，`docs/constitution.md:181`）。`done` 是终态，进程内按租户缓存「已 done」，没 done 时每次读一行 `config`。迁移失败时 `/dsh/capabilities` 返回 `usage_modes_migrating: true`，管理端「工具与技能」页显示「升级迁移未完成」提示，并由新增自检项报出（§4.4）。
  - 投影接口在 `/dsh/capabilities` 和 `/linsight/skill/center` 的每行返回 `availability_explicit: bool`（有显式记录为真），供「默认开启」标签判断用户是否操作过（决策 37、AC-17）。
- **何时该重新考虑**：显式记录数量远超「操作过的项」（例如迁移给每个用户写了上千行），改成 B。

#### 决策 4：个人开关豁免用 `ToolExecutor.require_personal_switch` 实例字段，不用 ContextVar 或 app_type

- **备选**：
  - A. `ToolExecutor` 新增字段 `require_personal_switch: bool = True`，由装配方在构造时决定。它只控制四处个人开关检查（`executor.py:355`、`:418-423`，以及逐次调用里的 `ensure_enabled_sync` / `ensure_enabled` 那一行，`:645`、`:701`）。逐次调用的外层分支条件仍是 `uses_account_availability(self.app_type)`（`:638`、`:694`），分支里的 `_require_current_use`（`:617-625`）照旧执行；不能把整个分支挂到新字段上，否则开放 API 和技能依赖池的工具会失去逐次的 `visible` 检查（AC-39、AC-41），也不能让分支「始终执行」，否则会给助手和工作流新增检查（INV-ASST-02）。
  - B. 新增 ContextVar，在开放 API 入口设置。
  - C. 开放 API 用新的 `ApplicationTypeEnum`，让 `uses_account_availability` 返回 False。
  - D. 代码执行器、技能依赖工具和开放 API 各自绕开 `ToolExecutor`。
- **选定**：A。四类工具传 False：开放 API 的全部工具（AC-46）、技能依赖池里的工具（AC-45）、因技能依赖进入 `pinned` 的固定接线工具（AC-45，例如个人开关为 `"false"` 的联网搜索被某技能依赖）、深度研究的代码执行器（AC-35）。逐项的值由 `RunToolPlan.pinned` 的每一项携带（决策 17）。
- **原因**：
  - 需要豁免的不只是开放 API，技能依赖和代码执行器按单个工具豁免，B 只能整次运行一刀切。
  - 接力运行在 worker 进程里重新执行 `execute_direct_run`（`workstation/domain/services/direct_run.py:1670-1690`），只恢复租户 ContextVar（:1684），B 会在接力后失效。A 在每次装配时按 `DirectRunContext.unattended`（`direct_run.py:200`，由 `run_send.py:1000` 写入，随上下文序列化）重新计算；深度研究按 `is_unattended_run(session_model)`（`linsight/domain/services/unattended_run.py:20-21`）。
  - C 不可行：app_type 同时驱动计费（`dsh/domain/services/chat_credits.py:65-77` 的 `governed`）和遥测。D 会断掉计费和遥测（`executor.py:683-754`）。
  - **今天的代码在新规则下会出错**：深度研究的代码执行器经 `init_by_tool_id` 以 `LINSIGHT` 构造（`linsight/domain/services/workbench_impl.py:2565-2571`），会走 `executor.py:355` 的个人开关检查，而 `workbench_impl.py:2532-2538` 只捕获前一步的权限异常。默认关以后，没打开代码执行器的用户每个深度研究任务都会失败。
  - 新参数在 `_init_by_tool_and_type_with_context` 显式声明，不放进 `**kwargs`（§5 坑 #5）。另加 `pre_checked`，`_init_tools` 批量判定后传 True，去掉 :355 的重复检查。图像工具分支经 `_current_image_tool`（:606-615）丢掉了 `group`，要改成一并返回。
  - `ToolAssemblyRequest`（`linsight/domain/services/tool_assembly.py:53-78`）新增 `channel: "workbench" | "open_api"`，由它决定整次运行的豁免；技能依赖和代码执行器的豁免由运行工具计划逐项携带（决策 17）。
- **何时该重新考虑**：出现「同一工具实例跨用户复用」。今天每个实例绑定一个 `user_id`（`executor.py:91`）。

#### 决策 5：自动启用的来源改为工具组列；注入从入口移到运行工具计划

- **备选**：
  - A. `awith_auto_enabled_tools`（`workstation_service.py:660-697`）改读列，仍在入口 `workstation/api/endpoints/chat.py:119` 注入 `data.tools`。
  - B. 删除入口注入，由运行开始时的 `plan_run_tools`（决策 17）读列，把自动启用的工具放进直接挂载。
  - C. 列和 JSON 两处都读，做兼容合并。
- **选定**：B。删除 `awith_auto_enabled_tools`、`auto_enabled_tool_ids` / `aauto_enabled_tool_ids`（:633-657）和 `chat.py:119` 的调用；`_auto_enabled_tool_keys_from`（:609-631）的逻辑只在迁移模块的冻结副本里保留（决策 11）。
- **原因**：
  - C 让同一事实有两个来源。AC-07 取消「可用工具」后，JSON 的 `tools` 不再维护，继续读就会读到过期数据。
  - B 让「直接挂载」只在一处计算，开放 API 用 `channel` 排除自动启用项（AC-47），不再依赖「入口没调用这个函数」。
  - 自检 `send_message` 绕过 `chat.py`，直接调 `stream_chat_completion`（`selfcheck/domain/checks/ws/_common.py:124`）。它不传 `session_subject`，所以 `unattended=False`（`run_send.py:1000`），走工作台通道，`plan_run_tools` 照样补入自动启用项。这一处调用随之删除，WS-015 / WS-018 / WS-036 的 `code_refs` 同步（§4.4）。
  - 发送请求的 `tools` 语义改为「本次勾选」：服务端剔除不是已开启的勾选，补上自动启用项。
- **何时该重新考虑**：不会。迁移完成后 JSON 的 `tools` 就是死数据。

#### 决策 6：开放 API 的工具白名单和任务的技能白名单按使用权限，不看个人开关

- **备选**：A. 白名单为调用方有 `visible` 的全部工具组，去掉专用入口工具，每组带 `usage_mode`；B. 白名单为调用方已开启的工具。
- **选定**：A。
- **原因**：spec D3、AC-46、AC-48。今天的白名单是「前台」配置经 `visible` 过滤后的工具组（`workstation_service.py:959-974`），配置取消后只能改用使用权限。技能侧 `enabled_skill_rows`（`open_api/domain/services/task_mode_service.py:196-233`）和 `materialize_session_skills`（`linsight/domain/services/skill_provisioning.py:271-293`）改用 `records(honor_switch=False)`。`check_tools` / `check_skills` 的逻辑不变，错误码 26067 不变，只换白名单来源。
  - **开放 API 日常对话不使用技能（AC-46）**：今天请求模型有 `skills` 字段（`open_api/domain/schemas/workstation.py:40`），`chat_service.py:1347` 对开放 API 写 `daily_data = data.model_copy(update={"skills": [] ...})`，传入的技能被丢弃。本特性保持这一行不变：`OpenDailyChatService._validate_model_and_tools`（`open_api/domain/services/daily_chat_service.py:32-38`）不调 `check_skills`，日常运行的 `_mount_skills` 在 `channel=open_api` 时不复制任何技能。只有开放 API 任务按使用权限校验并接受技能（§8.2 Q12 已确认）。
- **何时该重新考虑**：产品要求「管理员可对开放 API 隐藏某工具组」。

#### 决策 7：专用入口工具（知识库检索）只查使用权限

- **备选**：A. 新函数 `ensure_tool_key_permitted`，只查 `visible`；B. 沿用 `ensure_tool_key_enabled`（`dsh/domain/services/work_capabilities.py:48`）。
- **选定**：A。
- **原因**：spec §0 规定知识库检索只看使用权限。`ensure_tool_key_enabled` 基于「`visible` 减去关闭」判断（`work_capabilities.py:36-52`），新规则下用户没打开就会被拦。改调方是桌面端 `/knowledge/space/retrieve`（`knowledge/api/endpoints/knowledge_space.py:76`）和自检 KB-002（`selfcheck/domain/checks/kb/probes.py:116-118`）。日常模式的知识库工具不经过 `ToolExecutor`（`workstation/domain/services/chat_service.py:709` 起），不受影响。
- **何时该重新考虑**：知识库检索改回普通工具组。

#### 决策 8：根租户共享的工具组按防御式处理

- **选定**：
  - 使用方式随行所在租户。行的 `tenant_id` 不是当前租户时，管理接口拒绝修改，返回 `ToolUsageModeReadOnlyError`（AC-04）。
  - 个人开关接受「本租户或根租户」的行，前提是 `visible` 通过（AC-25）。`set_availability` 今天要求 `tool.tenant_id` 和 `category.tenant_id` 都等于当前租户（`capability_catalog.py:189,192`），放宽为「当前租户或根租户」。记录写在当前租户的 key 前缀下。
  - `/dsh/capabilities` 为这类行返回布尔 `availability_enabled`；用户端只在布尔值时渲染开关（决策 37、§5 坑 #50）。
- **原因**：今天子租户看不到根租户的工具组。`aget_tenant_tool_type` 写死 `GptsToolsType.tenant_id == tenant_id`（`tool/domain/models/gpts_tools.py:505-508`）；Root→Child 工具共享已在 F041 取消（`tenant/domain/services/resource_share_service.py:49-57`，`SUPPORTED_SHAREABLE_TYPES={"llm_server"}`）；内置工具在每个子租户都有副本（`workstation_service.py:141-148`）。所以 AC-04、AC-13、AC-25 里的「根租户共享的工具组」今天是空集。规则先按 spec 写对，避免将来恢复共享时越权或无法切换，但不为它新建子租户投影。
- **何时该重新考虑**：恢复 Root→Child 工具共享，此时补一个面向子租户的列表路径。

### 3.2 新装默认值与升级迁移

#### 决策 9：迁移入口为「API 启动时后台执行」加「同一实现的运维脚本」

- **备选**：
  - A. 只提供手工脚本。漏跑时，个人开关按「没有记录即为关」生效，全员工具和技能变为关，执行器拒绝调用，而且没有报错。
  - B. 放在 `init_default_data` 里同步执行。每个用户两次 BatchCheck，大规模时以分钟计（未核实），会阻塞启动、让健康检查失败；抢不到 `init_default_data` 锁的节点会跳过初始化直接服务（`common/init_data.py:23`），空窗期仍然存在。
  - C. 在 `entrypoint.sh` 的 `alembic upgrade head` 之后执行。Helm 的 `api-managed` 模式不走这段（`src/backend/entrypoint.sh:59-63`），权限运行时这时可能未就绪。
  - D. API lifespan 在 `seed_builtin_skills()`（`main.py:223`）之后、`yield`（`main.py:227`）之前启动后台任务，不阻塞启动；同时提供脚本 `src/backend/scripts/backfill_capability_usage_modes.py`（默认预览，`--apply`、`--tenant-id`、`--verify`）。
- **选定**：D。
- **原因**：决定性因素是「漏跑的后果」。A 漏跑是全员静默失效（C8 禁止静默降级）。D 最多有几分钟空窗期；空窗期内读取路径按旧语义（决策 3），用户看到的与升级前的个人开关一致，只是输入框不再按旧名单收窄。迁移只在 API 进程执行，但 worker 不依赖它：worker 读同一份迁移标记，没完成时同样按旧语义，所以不违反 C8「只在 lifespan 初始化」（`docs/constitution.md:180`）。大规模环境可以先离线跑脚本再启动 API（upgrade.md 4.2），后台任务看到全部租户已完成就不做事。仓库已有先例：`scripts/backfill_workbench_upgrade.py:4` 的两步也在启动时自动运行，模块结构参照 `dsh/domain/services/workbench_visibility_backfill.py`。
- **多节点（C8）**：
  - 只在 API 进程注册。`entrypoint.sh` 的 `api` 和 `api-managed` 模式都启动 `bisheng.main:app`；Celery 和 Linsight worker 只读迁移结果。
  - 每个租户一把 Redis 锁 `capability-usage-modes-backfill:{tenant_id}`，用 `asetNx(key, token, expiration=1800)`（`core/cache/redis_conn.py:117-122`）获取，拿不到就跳过。`asetNx` 本身不续期，所以每批开始前先校验锁里的 token 仍是自己的，再把过期时间续到 1800 秒（一段 Lua 比较后续期）；token 不符就停止本租户。`finally` 里按 token 删除锁，所以 shutdown 取消任务时也释放；进程被强杀时锁要等 30 分钟过期。
  - 每个阶段的写入幂等：只插入没有的记录，唯一键冲突时忽略。迁移标记的更新是条件更新：`UPDATE config SET value=:new WHERE key=:k AND value=:old`，只允许 `phase` 按 `modes → cleaned → done` 前进、`last_user_id` 只增不减；条件不满足就重读标记并停止本租户。阶段 A 首次插入标记时由 `config.key` 唯一约束互斥（`common/models/config.py:31`）。
  - 迁移范围是 `tenant` 表的全部行，不按 `status` 过滤（停用、归档的租户重新启用后不需要再迁移，AC-09）。后台任务跳过 `create_time ≥ 任务开始时间` 且没有标记的租户，它们属于创建路径（决策 12）。
  - 后台任务先等 Redis key `init_default_data` 消失（上限 10 分钟），否则全新安装的多节点首启时，节点 B 可能在节点 A 写新装标记之前，把根租户当成升级租户迁移。
  - 失败记 `logger.exception`，由新增自检项报出（§4.4）。权限运行时未就绪时跳过阶段 B，下次启动或手工执行时续跑。这期间读取路径按旧语义（决策 3），不会出现全员为关。
- **何时该重新考虑**：实测单租户在 1 万用户规模下超过 5 分钟，或现场不接受空窗期，改成 C。

#### 决策 10：每租户一个迁移标记，迁移分三个阶段

- **备选**：全局一个标记（否决：AC-13 要求按租户迁移，新租户要单独标记）；在每个用户身上记标记（否决：无法区分「第一次迁移之后新建的用户」）；每租户一个标记（选定）。
- **选定**：`config.key = capability-usage-modes:{tenant_id}`，value 为 JSON `{phase, started_at, user_id_ceiling, last_user_id, source_state, stats, prior_skill_default_checked, at}`。

| 阶段 | 内容 | 事务 | 完成后 `phase` |
|---|---|---|---|
| A | 写本租户拥有的工具组的两列；清除本租户企业技能的 `default_checked`（清除前为 1 的 id 记进 `prior_skill_default_checked`）；用 DB 时间 `CURRENT_TIMESTAMP` 记 `started_at`；记录 `user_id_ceiling` 为当时最大 user id | 与标记在同一个 DB 事务里提交；两张业务表的批量写用 `apply_strict_tenant_filter` | `modes` |
| B1 | 删除本租户的工具 `"true"` 记录，条件同时满足：所在组迁移后为用户自选、工具不在生效的「可用工具」`children` 里、`update_time < started_at`、`user_id ≤ user_id_ceiling`（决策 13） | 按 key 前缀 `user-tool-availability:{T}:` 分页读，再按 `config.id` 批量删除 | `cleaned` |
| B2 | 按 `user.id` 升序游标，每批 200 个用户，为每个用户写 `"true"` 记录 | 每批先在事务外完成两次 BatchCheck，再用一个短事务批量插入并条件更新 `last_user_id` | `done` |

- **原因**：AC-14「不覆盖管理员升级后新设的使用方式」由阶段 A 的原子提交加决策 2 的空窗期保护共同保证，提交后重跑不再写列。「不为新用户写状态」由 `user_id_ceiling`（以及子租户的 `join_time ≤ started_at`，决策 13）保证。B1 的 `update_time < started_at` 保证空窗期内用户按新规则打开的记录不被删，中断重跑也不会删（`config.update_time` 有 `onupdate`，`common/models/config.py:37-42`）。B2 中断后从 `last_user_id` 续跑；游标、上限和标记都用 `user.id`，不混用 `user_tenant.id`。B2 不在事务里调 OpenFGA，避免长时间占用连接（BatchCheck 对每个资源 `registry.resolve`，`business_authorization.py:248-258`）。
- **何时该重新考虑**：使用方式改存到单独的新表，阶段 A 的事务边界不变，只换表。

#### 决策 11：用冻结的旧解析逻辑读取升级前状态

- **备选**：A. 调 `WorkStationService.get_daily_chat_config()`；B. 迁移模块里放一份 `cb79c2eb0c` 旧逻辑的副本 `_legacy_effective_tools(tenant_id)`。
- **选定**：B。副本复制 `parse_config`（`workstation_service.py:812-899`）、`_abuild_default_daily_config`（:135-195）和按 `tool_key` 投影到子租户的逻辑（:453-533）里与 `tools` 有关的部分。读取配置继续调 `_aresolve_tenant_config`（:218-231），本特性不改它。
- **原因**：AC-10 要求「按升级前的实际行为」迁移。A 读的路径会被本特性改掉（决策 5、16），读到的是升级后行为。用当前代码生成 golden 输出，再和副本比对（§7）。
- **何时该重新考虑**：确认所有现场都已迁移完，删除副本和整个迁移模块。

#### 决策 12：新装和新建租户在创建时直接写 `phase="done"` 的标记

- **备选**：按「没有工作台配置记录」判断新装（否决：AC-10 第一条说明升级环境也会「从未保存过配置」）；用 `installation_bootstrap` 判断（否决：3.1 之后新装、现在升级的环境也有这条记录，`tenant/domain/models/installation_bootstrap.py:8`）；在创建点写标记（选定）。
- **选定**：三个创建点写标记：
  1. `init_default_data` 首次写入预置工具分类的分支（`common/init_data.py:135-136`，`seeded_preset_tool_types = True`），写根租户标记；
  2. `TenantService` 创建租户，在租户行写入之后、`acopy_root_builtin_tools_to_tenant`（`tenant/domain/services/tenant_service.py:182`）**之前**；
  3. 部门挂载为租户，同样在 `acopy`（`tenant/domain/services/tenant_mount_service.py:267`）之前。

  标记写在 `acopy` 之前，后台迁移就不会在「租户行已提交、标记还没写」的间隙把新租户当成升级租户（状态 ①），让代码执行器变成默认勾选（违反 AC-08）。决策 9 的「跳过 `create_time ≥` 任务开始时间的租户」再挡一层。
- **原因**：`acopy_root_builtin_tools_to_tenant` 还有三处懒调用（`workstation_service.py:149`、`:511`，`common/init_data.py:623`），面对的是已有租户，所以写标记不能放进 `acopy` 本身（§5 坑 #18）。
- **何时该重新考虑**：新增第三条租户创建路径时，必须同时调用写标记的 helper `mark_tenant_usage_modes_fresh`。tasks.md 要有一条测试枚举 `acopy` 的调用方。

#### 决策 13：升级迁移为谁写个人开关记录

| 对象 | 规则 | 依据 |
|---|---|---|
| 工具：组使用方式为用户自选，工具在本租户**生效的**「可用工具」`children` 里，用户对工具组有 `visible`，且没有 `"false"` 记录 | 写 `"true"` | AC-11 第 1 条。输入框现状只含管理员挑选的 `children`（`capability_catalog.py:133-142`） |
| 工具：组使用方式为默认勾选或自动启用 | 不写 | AC-11 第 2 条 |
| 工具：已有 `"false"` 记录 | 保留 | AC-11 第 3 条 |
| 工具：已有 `"true"` 记录，所在组迁移后为用户自选，工具不在生效的 `children` 里，记录写于迁移开始之前 | 删除（阶段 B1） | AC-11 第 4 条。旧 UI「关了又开」留下的 `"true"`（`user_availability.py:38`）在新语义下会让工具变为开 |
| 工具：已有 `"true"` 记录，所在组迁移后为默认勾选或自动启用 | 保留 | AC-11 第 2 条由使用方式决定；保留这条记录，管理员以后把组改回用户自选时它仍为开（AC-23「操作过且为开的保持打开」） |
| 技能：企业技能（`owner_user_id=0` 且 `source!='personal'`），`auto_enabled=0`，用户有 `visible`，没有 `"false"` 记录；**含 `enabled=0` 的停用技能** | 写 `"true"` | AC-12。停用期间技能不生效（AC-05），提前写记录没有副作用；管理员升级后重新启用它时，用户保持升级前的可用状态 |
| 技能：自动启用、个人 | 不写 | AC-12、AC-26 |

- **备选**：按资源反查用户（否决：`list_effective_direct_user_ids_by_model` 不展开部门和用户组，`permission/application/runtime.py:1669-1671`，会漏掉大部分用户）；每个用户两次 `batch_check_business_actions`（`resource_type="tool"` 和 `"linsight_skill"`）（选定）。
- **原因**：不做 `visible` 判定，就会为看不到某工具的用户写 `"true"`，以后管理员授权时它直接显示为开，违反 AC-16。`UserPayload` 的构造方式与 `UserSkillsService.records` 相同（`user_skills.py:46-55`，含 `_check_is_global_super`）。
- **用户枚举**：不按 `user.delete` 过滤。`user.delete` 表示用户被禁用、可以恢复（`user/domain/models/user.py:60`），AC-11 要求「每个已有用户」，所以停用的用户也写，重新启用后与升级前一致。
  - 子租户 T：`user_tenant.tenant_id = T AND is_active = 1 AND join_time ≤ started_at`（语义同 `UserTenantDao.aget_active_user_ids_by_tenant`，`database/models/tenant.py:849-865`；`join_time` 见 :173-180）。
  - 根租户：「active 行在根租户」∪「没有任何 active 行」的用户。后者在运行时按根租户处理（`common/dependencies/user_deps.py:43-44` 的 `active.tenant_id if active else DEFAULT_TENANT_ID`），漏掉他们会让这些人升级后全部为关。
  - 单租户：全部用户。
  - 三种情况都加 `user.id ≤ user_id_ceiling`，按 `user.id` 升序分页，`last_user_id` 记的也是 `user.id`。
- **何时该重新考虑**：F048 提供展开部门和用户组的「按资源列出有效用户」接口，调用次数可从「用户数 × 2」降到「资源数」。

#### 决策 14：内置技能首次创建时一律为默认勾选，不再读 SKILL.md 的标记

- **备选**：保留 `metadata.default-checked`，给每个内置技能都写上（否决：D5 是一条规则，保留开关会让新技能漏写）；只给已迁移的租户设为默认勾选（否决：多节点首启时有竞态）；创建时固定 `default_checked=True`（选定）。
- **选定**：`_seed_one` 创建行时固定写 `default_checked=True`（`linsight/domain/services/builtin_skill_seeder.py:179`），删除 `_default_checked_of` 和 `DEFAULT_CHECKED_META_KEY`（:124-135），删除 `linsight/builtin_skills/html-report/SKILL.md:13` 的 `default-checked: true`。
- **原因**：只在首次创建时写入的约束不变（:122-127）；后续启动走 `existing` 分支（:161-168），不改这一列。升级环境里在迁移之前创建的新内置技能会被阶段 A 清零，并在 B2 为已有用户写 `"true"`，与「升级前全部可用」一致。
- **何时该重新考虑**：产品要求某个内置技能不默认勾选，加显式排除名单，不恢复按 SKILL.md 读标记。

#### 决策 15：子租户的内置工具副本使用新装默认值，不复制根租户当前值

- **备选**：复制根租户分类的当前值（否决：根租户把代码执行器改成用户自选后，新子租户会跟着变，违反 AC-08）；用新装默认值（选定）。
- **选定**：`acopy_root_builtin_tools_to_tenant` 逐字段构造新分类（`workstation_service.py:1186-1200`），新列默认会落成 0。只对**本次新建**的分类按 `tool_key` 套用 `FRESH_TOOL_GROUP_MODES = {"bisheng_code_interpreter": "auto", "web_search": "default"}`；按名称匹配复用的已有分类（:1180-1183）不改。这张表与种子 JSON（`database/data/t_gpts_tools_type.json` 中 id 6 加 `auto_enabled: 1`，id 16 加 `default_checked: 1`）由测试保证一致。
- **何时该重新考虑**：产品要求子租户继承根租户的使用方式，这需要修订 AC-08。

#### 决策 16：「前台」保存时原样保留已存的 `tools`

- **备选**：A. 服务端用该租户已存的 `tools` 覆盖请求里的值，没有已存值时去掉这个 key；B. 照旧整块覆盖。
- **选定**：A 的修正版，在 `update_daily_chat_config`（`workstation_service.py:978-987`）实现：
  - 本租户有自己的配置行：原样保留行里的 `tools`（含 `null` 和 `[]`），忽略请求里的值。
  - 本租户没有自己的行、继承根租户（`TenantWorkstationConfig.aresolve` 返回 `inherited=True`，`workstation/domain/models/tenant_workstation_config.py:116-144`）：新行写入根租户名单在本租户的投影（本租户自己的工具组和工具副本 id），`webSearch` 写根租户原值。根租户原始 `tools` 里是根租户的 id，按 id 解析会落到根租户的行上，迁移计划和旧输入框都会变。名单为 `null` 或 `[]` 时原样写入。
  - 从未保存过（状态 ①）：新行写入冻结的 `_abuild_default_daily_config` 名单（`workstation_service.py:135-195`，决策 11 的副本）。
- **原因**：保存是整块覆盖，`tools` 缺省为 `None`（`api/v1/schemas.py:533`）；`AppCenter` 回传 GET 拿到的整块配置（`platform:pages/BuildPage/bench/AppCenter.tsx:60-68`）。管理端不再发送 `tools` 后，下一次保存会把名单写成 `null`。如果「没有已存值时去掉 tools」，继承的子租户保存一次就从「继承根租户名单」变成状态 ②（只剩联网搜索），状态 ① 的租户保存一次后代码执行器从默认勾选变成不在名单里；空窗期内这样保存，迁移就按错误的状态计算（违反 AC-10、AC-13），回退到旧代码后输入框也会少掉这些工具。写入「解析后的有效值」让迁移结果和旧代码的行为都不变。这同时满足 AC-07「不再接受对该名单的保存」。golden 测试覆盖「继承子租户、状态 ① 租户各保存一次后，迁移计划不变」。
- **何时该重新考虑**：确认所有现场都迁移完，下一个版本删除这个字段。

### 3.3 运行时：直接挂载与按需加载

#### 决策 17：服务端在运行开始时算三份清单（`plan_run_tools`）

- **备选**：A. 入口注入自动启用项，前端或入口另传未勾选的已开启工具；B. 运行时调用已开启判定，一次算出直接挂载、可搜索池、技能依赖池。
- **选定**：B。新函数 `plan_run_tools`（放在 `linsight/domain/services/tool_assembly.py`），输出 `RunToolPlan{pinned, searchable, dependency}`。`pinned` 的每一项是 `PinnedTool{tool_id, require_personal_switch}`：自动启用项和勾选项为 True；因技能依赖进入 `pinned` 的固定接线工具、开放 API 的全部项、深度研究的代码执行器为 False（决策 4）。同一工具因多个来源进入 `pinned` 时，只要有一个来源为 False 就取 False。

| 清单 | 工作台（`channel=workbench`） | 开放 API（`channel=open_api`） |
|---|---|---|
| 直接挂载 `pinned` | 自动启用的工具 ∪（勾选 ∩ 已开启）∪ 技能依赖中的固定接线工具（有使用权限即可，不看个人开关）。深度研究另按 AC-35 绑定代码执行器 | 调用方传入且有使用权限的工具；深度研究另按 AC-35 绑定代码执行器 |
| 可搜索池 `searchable` | 已开启 − `pinned` − 专用入口工具 − 固定接线工具（另排除已退役的 `image_view`） | 空 |
| 技能依赖池 `dependency` | 已开启技能声明的依赖工具，有使用权限、不是固定接线工具，再减去 `pinned`、`searchable` 和专用入口工具 | 空 |
| 知识库检索 | 用户选了知识空间时构建（不变） | 同左 |

- **原因**：
  - 前端不知道哪些工具「已开启但没勾选」，可搜索池只能在服务端算。A 还会让深度研究的会话版本和接力消息带上上千条工具（`workstation/domain/services/run_dispatch.py:312`、`:792`）。
  - 三份清单按同一份快照计算，去重和互斥只有一个落点。同一个工具既被勾选又是自动启用或技能依赖时只挂载一次（spec §3）。
  - 技能依赖有两种声明方式：服务端运行时读 SKILL.md 的 `allowed-tools`（工具名，`deepagents/middleware/skills.py:443-460`）；桌面端读 `metadata.bisheng-work.tool_ids`（整数 id，`dsh/domain/services/work_capabilities.py:268-280`）。`ToolExecutor` 的 LLM 名等于 `tool_key`（MCP `executor.py:303`，API `:294`，预置 `:282`）。预置工具的 `tool_key` 是固定名字，但 MCP 工具的 key 是 `{name}_{uuid8}`，API 工具是 `tool_type_{id}_{md5(name)}`（`tool/domain/models/gpts_tools.py:717-722`），技能作者写不出来，同一工具在不同租户也不同。所以 `allowed-tools` 的每个名字按两步匹配：先按 `tool_key`；没命中时按 `t_gpts_tools.name`（MCP 原名、API 的 operation 名）在用户有使用权限的组内匹配。按名字命中多个时不算依赖并记日志。两步都匹配不到的名字（如 `Bash(git:*)`）不算依赖（§5 坑 #33）。
  - **接力沿用第一次的清单（spec §3「正在进行的运行不新增工具」）**：`before_agent` 在 `keep_loaded=False` 时把三份清单的 id 写进私有状态键 `deferred_tools_plan`（LastValue，`PrivateStateAttr`）。接力时 `_prepare` 先从 checkpointer 读该线程最近的检查点（`checkpointer.aget_tuple`）取出这份快照，传给 `plan_run_tools(prior_plan=...)`；`plan_run_tools` 照常按当前使用权限和已开启状态计算，再与快照取交集。这样运行中途新打开或新改成自动启用的工具不会出现，收回的权限照常生效。读不到快照时（例如深度研究的旧线程 id 按 session version 区分，`linsight/domain/models/linsight_session_version.py:25-36`）按当前状态重算并记日志。从检查点读私有键的写法要用探针确认（§8.3）。
  - 技能复制已在工具组装之前（日常 `direct_run.py:1182-1183`；深度研究 `linsight/domain/task_exec.py:1236/1348/1511`），所以依赖可以从已复制的 `file_dir/skills/*/SKILL.md` 解析。
  - 日常模式按 `pinned` 是否含代码执行器设置 `file_dir`，替换只看勾选的判断（`direct_run.py:1455`）。深度研究一直设置 `file_dir`，代码执行器传 `require_personal_switch=False`（决策 4）。日常模式的工作区代码执行器沿用 `pinned` 那一项的 `require_personal_switch`（勾选或自动启用为 True），所以每次调用都检查个人开关（AC-41）。
  - 工作台复制的技能为「已开启 ∪ 自动启用」，由 `records()` 的新语义提供（AC-44）。开放 API 任务只复制调用方传入的技能，改掉 `_materialize_candidates` 复制全部候选的行为（`skill_provisioning.py:163-200`）；开放 API 日常对话不复制技能（决策 6）。
- **何时该重新考虑**：已开启判定在 1000 个工具规模下单次超过约 200 ms，改为按用户缓存快照，并在个人开关或使用方式变化时失效。

#### 决策 18：用自写中间件 `DeferredToolsMiddleware` 动态加载工具

- **备选**：
  - A. `ProviderToolSearchMiddleware`（`langchain/agents/middleware/provider_tool_search.py`）：只支持 Anthropic/OpenAI 服务端检索，其他 provider 直接 `ValueError`，而客户主要用 Qwen、DeepSeek 等 OpenAI 兼容网关。
  - B. `LLMToolSelectorMiddleware`（`langchain/agents/middleware/tool_selection.py`）：每轮多一次 LLM 调用，不是 agent 自己按需检索。
  - C. 运行开始时初始化并绑定全部已开启工具：每次模型调用带上千份 schema，不可行。
  - D. 自写中间件：`awrap_model_call` 追加 `request.tools`，`awrap_tool_call` 用 `request.override(tool=...)` 执行。
- **选定**：D。放在新模块 `linsight/domain/services/deferred_tools_middleware.py`。主 agent 一个实例，研究员子 agent 一个实例（AC-43）；数据分析子 agent 不挂。工作台渠道总是挂这个中间件，可搜索池和技能依赖池都为空时也挂：这时它只写快照、清空已加载，不提供 `search_tools`，否则接力会读到更早一次发送的旧快照。与快照取交集的入口有日常接力、日常 HITL 恢复（`ctx.is_resume`）、深度研究接力和深度研究 ask_user 恢复。技能 `allowed-tools` 写的是工具名时记为别名，隐式调用和技能列表的「需要的工具」都按别名映射到 `tool_key`。
- **原因**：已安装版本原生支持这个模式。
  - 存在 `wrap_tool_call` 中间件时，`create_agent` 跳过「未知工具」校验（`langchain/agents/factory.py:1373-1385`）；`factory.py:130-158` 的 `DYNAMIC_TOOL_ERROR_TEMPLATE` 写明了官方推荐做法。
  - ToolNode 遇到未注册的名字时 `tool=None`，校验推迟到执行时（`langgraph/prebuilt/tool_node.py:1177-1186`），并为动态工具补做 `InjectedState` 注入（:1338-1340）。
  - 探针已验证动态工具能被调用并返回 `ToolMessage`（`/private/tmp/claude-501/s/586308695029/scratchpad/f006-design/probe/probe_dyn.py`，实现时把探针转成单测）。
- **接线**（`linsight/domain/services/agent_factory.py`）：
  - **位置在 resilience 外层**。列表靠前的中间件在外层（`factory.py:1094-1111`）。resilience（:2100）的 `awrap_model_call` 先调 `_apply_turn_budget`，在回合预算的 stage 2 把 `request.tools` 收窄成交付工具、stage 3 收成 `[]`（`resilience_middleware.py:257-260`、:544、:698），然后才调 `handler`。如果 Deferred 在它内层，就会在收窄之后再追加已加载工具和 `search_tools`，收窄失效，模型继续调工具，每次被 stage 3 拒绝都多一次模型调用（同类超支的实测记录见 `resilience_middleware.py:189-195`）。所以主 agent 把 Deferred 放在 `_summarization(...)` 之后、`build_resilience_middleware(...)`（:2100）之前；研究员子 agent 的 `_subagent_middleware`（:2489-2502）同样放在 `_summarization` 之后、`resilience` 之前。
  - 放在外层后，它先替换 `request.tool`，内层的 tool-loop breaker、`_result_budget` 照常作用于按需加载的工具，`SkillSelectionMiddleware._missing_reply`（`agent_factory.py:1817-1834`）也不会拦截已加载工具。resilience 的 stage 3 阻断（`awrap_tool_call`，`resilience_middleware.py:632-636`）按名字判断，对已加载工具同样生效。
  - 子 agent 的池子按 `_SUBAGENT_TOOL_DENY` 过滤。主 agent 的中间件不包裹子 agent 的调用（:2244-2247），所以子 agent 用独立实例。
  - `SkillSelectionMiddleware` 的 `tool_names`（:2180）并入可搜索池和技能依赖池的名字，有使用权限的依赖工具不会被标成不可用（AC-45）。
  - **技能依赖工具让模型看得到（AC-45）**：技能依赖池不进 `search_tools`（AC-37）。Deferred 在 `awrap_tool_call` 里识别读取 `skills/<name>/SKILL.md` 的 `read_file` 调用，调用成功后把该技能的依赖工具 id 加进 `deferred_tools_loaded`（返回 `Command(update=...)`），下一次模型调用起这些工具的 schema 出现在 `request.tools` 里。技能提示（`skills_prompt.py`）在每个技能的简介后列出它依赖的工具名，模型按名字直接调用时由隐式加载兜底（决策 23）。技能依赖带来的加载不计入决策 23 的上限。
  - **挂载条件**：可搜索池或技能依赖池任一非空时挂 Deferred；只有可搜索池非空时才提供 `search_tools` 并写那一行提示（AC-38 只约束 `search_tools`）。两个池都为空时（含开放 API）不挂 Deferred。
  - 提示词：`_build_linsight_system_prompt`（:575）和 `_build_researcher_prompt`（:946）新增 `has_search_tools`；`_build_direct_system_prompt`（:780）的名字集合（:2318-2320）并入 `search_tools`。
  - `has_code_interpreter` / `has_kb` / `has_web`（:2082-2089）在整次运行中不变，因为池里排除了固定接线工具和专用入口工具。
  - 无效调用修复中间件对未知名字直接放行（`invalid_tool_call_middleware.py:180-187`），不需要改（探索记录里「必须传入已加载工具」的说法不成立）。
- **何时该重新考虑**：框架升级后 `has_wrap_tool_call` 跳过校验的逻辑被移除，改为启动时注册占位工具。

#### 决策 19：`search_tools` 命中时就初始化工具；调用时仍逐次检查

- **备选**：A. 只返回名称，第一次调用时初始化；B. 对最多 5 个命中逐个调 `ToolExecutor.init_by_tool_id`，成功的写入状态，失败的写进本次结果文本。
- **选定**：B。初始化后执行 `_finish_selected`（`tool_assembly.py:180-205`），挂上引用包装和图片阶段。
- **原因**：模型需要 schema 才能正确调用，预置工具的 schema 只有经 `load_tools` 实例化才拿得到（`executor.py:236-286`），不能用数据库行做占位。初始化很轻：MCP 只构造客户端对象、不建立连接（`mcp_manage/manager.py:49-59`），每个工具约 2 次 DB 读、1 次 `visible` 检查、1 次个人开关检查（`executor.py:373-403`）。计费和逐次权限都在 `ToolExecutor._arun`（`executor.py:683-754`），与初始化时机无关，所以 AC-39、AC-41 自动成立。
- **何时该重新考虑**：出现初始化就要联网握手的工具类型，改为第一次调用时初始化，`search_tools` 返回 schema 摘要。

#### 决策 20：已加载工具存在图状态的私有键里；新发送清空，接力和恢复保留

- **备选**：A. 存在中间件实例内存（接力和 HITL 恢复在另一个 worker 重建 agent，内存丢失，违反 AC-42 和 C8）；B. 从消息历史反推（摘要中间件会压缩旧消息）；C. 状态键 `deferred_tools_loaded: NotRequired[Annotated[list[int], PrivateStateAttr, _merge_loaded]]`，由 Redis checkpointer 持久化。
- **选定**：C。`_merge_loaded(a, b)`：`b is None` 时返回 `[]`，否则保持顺序取并集。
- **原因**：
  - 日常模式和深度研究的 `thread_id` 都是会话 id（`direct_run.py:216-218`；`task_exec.py:1908-1911`），同一会话的多次运行共用状态，所以 `before_agent` 在 `keep_loaded=False` 时写 `None` 清空。
  - HITL 恢复经 `Command(resume=...)` 从中断节点继续（`direct_run.py:1123-1126`），不再跑 `before_agent`，状态自然保留。
  - 接力是新的 `astream` 调用和新的 `run_id`（`run_dispatch.py:564`），靠构造参数 `keep_loaded` 保留。各入口的取值如下：

| 入口 | 含义 | `keep_loaded` | 依据 |
|---|---|---|---|
| 日常 `DirectRunner._prepare`，`ctx.relay=False` | 用户的一次新发送 | False | `direct_run.py:180` |
| 日常 `DirectRunner._prepare`，`ctx.relay=True` | 接力：回答上一次运行期间发来的消息 | True | `direct_run.py:1128-1129` |
| 日常 HITL 恢复 `Command(resume=...)` | 从中断节点继续 | 不经过 `before_agent`，状态自然保留 | `direct_run.py:1123-1126` |
| 深度研究 `_execute_workflow`（`async_run`） | 新任务；或接力（`_start_planned_relay` 经 `submit_task_turn` 建新版本，`linsight/worker.py:656-690`） | `run.relay` | `task_exec.py:1479` |
| 深度研究 `_continue_workflow`（`async_continue`） | 已结束会话上的又一次发送；或接力 | `run.relay` | `task_exec.py:1284-1331` |
| 深度研究 `_resume_workflow`（`async_resume`） | 回答 ask_user，`Command(resume=...)` | 不经过 `before_agent`，状态自然保留 | `task_exec.py:1215-1279` |

  深度研究的接力标志今天只是 `_UnifiedRun.open` 里的局部变量 `relay_ids`（`task_exec.py:411-418`），只写进 `run_started` 事件。改为同时存成 `self.relay = bool(relay_ids)`。`open` 在 `_managed_execution` / `_managed_resume` 进入时执行（`task_exec.py:621-623`），早于 `_create_agent`（:2156），所以 `_create_agent` 读 `self._unified.relay` 即可。
  - `PrivateStateAttr` 让这个键不进入子 agent 输入、也不随结果回传（`deepagents/middleware/subagents.py:929`、`:847`；`deepagents/graph.py:1005-1011`），所以主 agent 和子 agent 各自加载（AC-43）。
  - reducer 必须有：同一步并行两个 `search_tools` 会同时写这个键（§5 坑 #26）。
  - 在另一个 worker 重建后，`awrap_model_call` 按 id 重新初始化（失败的 id 记住不再重试）。重新初始化同样经过权限和个人开关检查，满足 AC-42「当前仍已开启并有使用权限」。
  - 探针 `probe_state2.py` 验证：第一次运行加载 `[7, 8]`；`keep=True` 的接力仍看到 `[7, 8]`；下一次新发送看到 `[]`。
- **何时该重新考虑**：产品要求跨发送记住加载过的工具，删掉 `before_agent` 的清空。

#### 决策 21：`search_tools` 用进程内 BM25 排序

- **备选**：A. 向量检索（要建 embedding 和维护索引，而工具名单随个人开关实时变化）；B. 每次查询调 LLM 选工具；C. 每次运行开始时对可搜索池（≤ 1000 行）建内存 BM25 索引。
- **选定**：C，纯函数放在新模块 `linsight/domain/services/tool_search_index.py`。
  - 字段与权重：显示名 ×3，工具组名 ×2，`tool_key` 分词 ×2（只对预置工具；MCP 和 API 工具的 key 含随机后缀或哈希，`gpts_tools.py:717-722`，分词只产生噪声），描述 ×1，工具组描述 ×1。
  - 分词：中文用 jieba（复用 `common/utils/query_terms.py:20,140`）的 `cut_for_search` 加 CJK 二元组；ASCII 转小写，按 `[_\W]+` 切分。
  - 查询与 `tool_key` 或显示名完全一致时排第一；分数为 0 的不返回；同分按 `tool_id` 升序。
  - 每次最多返回 5 条（AC-37），`top_k` 截断到 1..5。
- **原因**：池子小，建索引毫秒级；字段用用户在「工具与技能」页看到的名字，和 agent 描述用途的词是同一套。
- **何时该重新考虑**：评测中「描述用途 → 找到正确工具」的 top-5 命中率低于约 80%，加同义词表或向量检索。

#### 决策 22：工具异常一律转成错误 `ToolMessage`，由独立中间件负责；深度研究直接挂载的初始化失败改为降级

- **备选**：A. 维持现状：工具抛出的非 `ToolInvocationError` 异常会被 ToolNode 默认处理器重新抛出（`tool_node.py:383-391`），整次运行中断；B. 转换写在 `DeferredToolsMiddleware.awrap_tool_call` 里（否决：Deferred 只在池非空时挂载，开放 API、可搜索池为空的用户、没有池子的研究员子 agent 都会漏掉，AC-40 的范围是「任一工具」）；C. 新增独立中间件 `ToolErrorToMessageMiddleware`（新模块 `linsight/domain/services/tool_error_middleware.py`），主 agent 和研究员子 agent 都始终挂载，与 `deferred` 无关。它对除 `task` 以外的全部工具捕获 `Exception`，返回 `ToolMessage(status="error", content=FailureContextAdapter.safe_detail(e))`；`GraphBubbleUp`（含 HITL 中断）和 `CancelledError` 原样抛出。
- **选定**：C。位置在工具调用链的最内层：主 agent 放在 middleware 列表末尾；研究员子 agent 放在 `build_invalid_tool_call_repair_middleware`（`agent_factory.py:2501`）之前。它只实现 `awrap_tool_call`，不影响 after_model 钩子的逆序。排除 `task`，是因为 `SubagentContextOverflowMiddleware`（:2112）在外层把 `ContextOverflowError` 转成结果，内层先吞掉就会改变 F087 的语义。深度研究的 `_generate_tools`（`task_exec.py:1893`）改用 `assemble_tools`；每个初始化失败调用新方法 `_push_tool_init_failure`，写法同 `_push_skill_load_failure`（`task_exec.py:2268-2297`），写成执行步骤，任务继续。`assemble_planned_tools`（`tool_assembly.py:268`）和它唯一的调用方 `LinsightWorkbenchImpl.init_linsight_config_tools` 删除。错误 `ToolMessage` 只透出 `PermissionError` 的文字（AC-41），其他异常只给安全引用。
- **原因**：AC-40、AC-41 要求失败原因交给 agent、运行继续，日常模式、深度研究和开放 API 一致。探针（`probe_dyn.py`、`probe_deep.py`）确认今天会中断；BiSheng 中间件栈里只有 `task` 工具的 `ContextOverflowError` 会被转换（`resilience_middleware.py:956-962`）。HITL 中断和 `task` 工具不在捕获范围内，中断和子 agent 溢出的语义不变。错误 `ToolMessage` 仍计入 `tool_loop_middleware.py:445` 的连续失败计数，因为 breaker 在外层。
- **何时该重新考虑**：框架提供全局 `handle_tool_errors` 注入点（目前 `factory.py:1143-1147` 构造 ToolNode 时不传），把转换移过去。

#### 决策 23：每个 agent 每次运行最多加载 20 个工具；池内工具也能按名字直接调用

- **备选**：A. 不设上限，只靠每次最多返回 5 条约束；B. 上限 20，超过时 `search_tools` 提示「已达上限」；模型直接调用池内工具名时隐式加载并执行。
- **选定**：B。上限只计可搜索池中不属于任何技能依赖的工具（经 `search_tools` 或隐式加载）；技能依赖的工具不计入（AC-45 不能因上限失效）。上限即 spec AC-50（§8.2 Q13 已确认）。同一步并行的多个调用拿到的是这一步开始时的状态，看不到彼此的加载，所以中间件按这一步的 tool call id 记一份「正在加载」的 id 集合，计数时与已加载取并集；初始化失败的 id 从集合里移除。
- **原因**：每个已加载工具的 schema 会出现在之后每一次模型调用里，MCP 和 OpenAPI 工具的 schema 往往很大。隐式加载让 SKILL.md 里写着「需要的工具：X」的依赖工具不必先搜索（AC-45）；参数写错时 ToolNode 返回 `ToolInvocationError` 文本，下一次调用起模型能看到完整 schema。
- **何时该重新考虑**：运行指标显示单次运行加载数的 P95 达到 10 个以上。

### 3.4 管理端界面

#### 决策 24：使用方式控件复用 `ToolUsageSelect`

- **备选**：A. 复用 `platform:components/LinSight/ToolUsageSelect.tsx` 的选择器（三项各带一行说明，已有测试 `platform:pages/BuildPage/bench/toolUsage.test.tsx:25-31`）；B. 分段控制器把三项摆开。
- **选定**：A。工具组放在三个工具分类（内置、API、MCP）的每个行头；技能表把「自动启用」Switch 列（`platform:components/LinSight/skill/SkillManagement.tsx:213-219,273-289`）换成「使用方式」列。控件宽度 128px（技能列 `w-36`），`size="small"`。
- **原因**：选择器规范 §1 允许版面紧时用选择器（`src/frontend/packages/ui/docs/组件-Select选择器.md`）。三段中文标签约 240px，技能表已有 8 列（`SkillManagement.tsx:209-222`），工具行头还要放名称、描述和图标；每个选项还需要一行说明。
- **何时该重新考虑**：工具页改成表格布局且列宽富余。

#### 决策 25：选择后立即保存，先改界面，失败回滚

- **备选**：A. 立即保存，失败恢复原值并 `showApiError`；B. 页面级「保存」按钮。
- **选定**：A。成功后用响应里的两个标记覆盖该行，`toast.show({type:'success'})`，不重拉列表（列表接口会重跑整批权限检查，`ToolSet` 已用原地更新，`platform:pages/BuildPage/tools/index.tsx:275-285`）。技能侧：改为自动启用时立即把推荐开关置为关并禁用（禁用条件沿用 `!skill.enabled || skill.auto_enabled`，`SkillManagement.tsx:266`）；响应带 `recommendation_cleared` 时用对应提示；失败时三个值一起恢复。
- **原因**：AC-03 要求立即保存。技能表的启用、推荐开关已是同样模式（`SkillManagement.tsx:92-122`）。新提示用 `toast.show`，不照抄 `notification.open`（:111，§5 坑 #48）。
- **何时该重新考虑**：产品要求切换为自动启用前二次确认，只在 `auto` 分支前加 `bsConfirm`。

#### 决策 26：控件放在 `AccordionTrigger` 外面，由 `ToolItem` 新增插槽 `headerAction` 承载

- **备选**：A. `ToolItem` 新增 `headerAction?: ReactNode`，渲染在 `AccordionTrigger` 同级，只由 `TabTools` 在 `select === null` 时传入；B. 直接写进 `ToolItem` 标题区（`platform:pages/BuildPage/tools/ToolItem.tsx:94-127`）。
- **选定**：A。行头结构为 `AccordionItem > div.flex.items-center.gap-4.pr-4 > [div.flex-1.min-w-0 > AccordionTrigger] + [div.w-[128px].shrink-0]`。
- **原因**：`AccordionTrigger` 渲染 `<h3><button>…children</button></h3>`（`platform:components/bs-ui/accordion/index.tsx:24-43`），控件放在里面时点击和 Enter 会展开或收起整行。`ToolItem` 还被助手的工具选择抽屉使用（`platform:components/bs-comp/sheets/ToolsSheet.tsx:11`），内置控件会违反 INV-ASST-02。
- **何时该重新考虑**：工具页改成表格布局。

#### 决策 27：保存中把控件设为只读，不设为禁用；只读原因分两条提示

- **备选**：A. 保存中 `readOnly` 加单元格 `aria-busy`；B. 保存中 `disabled`（技能开关现状，`SkillManagement.tsx:254`）。
- **选定**：A。
- **原因**：`@bisheng/ui` 的 `Select` 禁用时 `tabIndex=-1`（`ui:components/Select/Select.tsx:356`），键盘用户选完后焦点丢失；只读时 `tabIndex` 保持 0、面板不能打开（`Select.tsx:97`），第二次修改也被挡住。只读时外包 `Tooltip`：`canManageWorkbenchConfig(user)` 为假时提示 `capabilityUsage.readOnlyNoPermission`，为真时提示 `capabilityUsage.readOnlyShared`。前端只用它选文案，可编辑性以 `usage_mode_editable` 为准。技能停用时用 `disabled`，原因另放进单元格 `title` / `aria-describedby`。技能页只对管理员可见（`platform:pages/BuildPage/tools/index.tsx:190`），技能没有只读分支（§5 坑 #47）。
- **何时该重新考虑**：`Select` 提供保持焦点的 `loading` 状态。

#### 决策 28：「可用工具」整条组件链删除，不保留只读展示

- **备选**：A. 删除 `DailyChatConfig` 的区块（`platform:pages/BuildPage/bench/DailyChatConfig.tsx:20,206-210`），并删除只被它使用的 `ToolsConfig.tsx`、`ToolSelectorContainer.tsx`、`ToolSelector.tsx` 和已是死代码的 `WebSearchConfig.tsx`；B. 区块改为只读加跳转链接。
- **选定**：A。`useChatConfig` 不再请求 `getToolsApi("default")`（`platform:pages/BuildPage/bench/index.tsx:168`），删除 `buildDefaultTools`（:187-211）、`toolsFromCfg`（:227-233,269）和 `dataToSave.tools`（:468）。`linsightConfig.tools` 只在 `bench/index.tsx:178,479` 原样回传，不动。
- **原因**：AC-07 要求不再展示。消费方已用 grep 核对：`ToolSelector` 只被 `ToolSelectorContainer.tsx:3` 引用，`ToolSelectorContainer` 只被 `ToolsConfig.tsx:7` 引用，`ToolsConfig` 只被 `DailyChatConfig.tsx:20`、`bench/index.tsx:22`（类型）和三个测试引用；`WebSearchConfig` 没有引用方。
- **何时该重新考虑**：不需要。

#### 决策 29：使用方式文案移到 `capabilityUsage.*`

- **备选**：A. 新建 `bs` 命名空间的 `capabilityUsage.*`，删除 `bench.toolUsage.*`；B. 继续用 `bench.toolUsage.*`。
- **选定**：A。三种语言的文案见 §4.3。现有 `skillManage.recommendationNeedsManual` 改值为「自动启用的技能不在用户端展示，不能推荐」。
- **原因**：`bench` 是「前台」页的前缀，本特性之后该页不再用这组键。「用户自选」的含义也变了：旧描述「出现在工具菜单，默认不勾选」（`src/frontend/platform/public/locales/zh-Hans/bs.json:1431` 起），新含义是「用户打开后才能使用」，三种语言都要重写。
- **何时该重新考虑**：不需要。

### 3.5 用户端界面

#### 决策 30：输入框工具菜单沿用 `bsConfig.tools`，删除 `agentMode`

- **备选**：A. 沿用 `GET /api/v1/workstation/config` 的 `tools`，服务端改为只返回已开启的工具组；B. 新建独立查询（如 `/dsh/picker-tools`）。
- **选定**：A。`agentMode`（`client:components/Chat/AiChatInput.tsx:363`）整体删除：工具入口条件改为 `tools && !isLingsi && !!onSelectedOrgKbsChange`（原 :370）；标签显示去掉 `agentMode`（原 :375）；「加文件清空知识库和联网搜索」「选知识库清空文件」两段旧互斥（:714-719、:770-774）一起删除（spec §5）。
- **原因**：今天的失效链已接好：页面开关调 `invalidateQueries([QueryKeys.bishengConfig])`（`client:pages/capabilities/CapabilityCenterPage.tsx:41`），`MainLayout` 一直挂着这个查询（`client:layouts/MainLayout.tsx:40-41`），失效后立即重取，满足 AC-21。字段形状 `AvailableToolGroup`（`client:components/Chat/Input/AgentToolSelector.tsx:35-42`）和请求体（`client:hooks/useAiChat.ts:603-615`）都不变。`agentMode` 在名单取消后没有剩下任何语义。
- **何时该重新考虑**：`/workstation/config` 因 1000 个工具超过约 500 KB，或它的重取拖慢首屏其他字段，改成 B。

#### 决策 31：删除整条 `searchType` 链路（AC-31）

- **备选**：A. 只删 `ComposerToolPicker` 的 `web-search` 行；B. 删除整条链路。
- **选定**：B。删除 `client:components/Chat/ChatView.tsx:99,158-180,321,512`、`ChatLanding.tsx:20,61-62`、`ChatSurfacePresentation.tsx:47,310-311` 的透传和回填，`store/modeltype.ts:27-28,82` 的原子（删除不违反冻结规则），`utils/mobileHostBridge.ts:10,98` 的 `searchEnabled`，以及只被测试 mock 的 `components/Chat/Input/ChatFormTools.tsx`。
- **原因**：`searchType` 不进请求体，`useAiChat.ts` 里没有任何地方读它（grep 核对），删掉它不改变运行时行为。只删一行会留下 localStorage 回填、手机宿主草稿字段等死状态。
- **何时该重新考虑**：确认手机 App 宿主依赖 `searchEnabled`（未核实，宿主源码不在本仓库），宿主改为在 `tools` 里传联网搜索工具组。

#### 决策 32：没有已开启工具时保留「工具」入口，打开后显示一行说明

- **备选**：A. 隐藏入口（今天 `agentMode=false` 时的做法）；B. 保留入口，显示说明「在「工具与技能」页打开工具后，可以在这里勾选」，不放跳转链接。
- **选定**：B。样式沿用无结果行（`client:components/Chat/Input/ComposerToolPicker.tsx:61`），目录为空时不渲染搜索框。
- **原因**：D1 的升级口径让大部分工具显示为关，隐藏入口会让用户没有线索。不放链接，因为桌面端「对话」由宿主管导航（`client:components/Chat/desktopConversationBridge.ts:21`），站内跳转是否符合预期未核实。
- **何时该重新考虑**：设计师要求统一空态组件，或桌面端确认支持站内跳转。

#### 决策 33：工具和技能共用「默认勾选只预勾一次」的纯函数；技能勾选改为持久化

- **备选**：A. 工具沿用 `applyToolDefaults`（`client:components/Chat/Input/agentToolDefaults.ts:34-53`），技能另写一份；B. 抽出 `applyDefaultsOnce`，工具和技能各传 id 函数和 localStorage 键。
- **选定**：B。规则：默认项不在已应用记录里、也不在当前勾选里，就加入勾选；之后把全部当前默认项写进已应用记录。键名：工具保留 `bs:${userId}:selectedAgentTools`、`bs:${userId}:agentToolDefaultsApplied`（`AgentToolSelector.tsx:100-104`）；技能新增 `bs:${userId}:selectedSkills`、`bs:${userId}:skillDefaultsApplied`（以技能 `name` 为准，与请求体 `useAiChat.ts:614` 一致）。
- **原因**：
  - 两份实现会各自漂移。
  - 今天默认项只在每个用户首次水合时应用（`AgentToolSelector.tsx:98`），会话中途变为默认勾选的项（AC-24）要刷新后才预勾。改为每次目录变化都执行。
  - 技能勾选今天只放在内存原子（`client:store/linsight.ts:276` 的 `taskModeSkillsState('new')`），刷新即丢，与 spec §0「勾选按账号保存」不一致。改为按工具的方式写 localStorage；Recoil 冻结，所以只在布局层 hook 里读写现有原子。
  - 删除 `NEW_DEFAULT_TOOL_KEYS` 垫片（`agentToolDefaults.ts:23-26,42-44`）：它只针对 v3.1.0-alpha1 之前的快照（已应用记录随 `1bca9be1f8` 引入，`git tag --contains` 显示从 `v3.1.0-alpha1` 起包含），唯一作用是补进代码执行器，而新装时代码执行器为自动启用，不进工具菜单。残余影响见 §5 坑 #45，写进 upgrade.md。
- **何时该重新考虑**：产品要求勾选跨浏览器同步，记录移到服务端。

#### 决策 34：勾选裁剪（AC-30）移到布局层 hook

- **备选**：A. 现状：工具在 `useAgentToolSelection`（`AgentToolSelector.tsx:121-133`）裁剪，技能在 `AiChatInput.tsx:224-229` 和 `client:components/Linsight/Input/SkillSelector.tsx:121-126` 两处裁剪；B. 统一放进 `useAgentToolPreferences` 和新增的 `useSkillPreferences`，与默认预勾在同一个 effect 里。
- **选定**：B。目录为 `[]` 时全部清空；目录为 `undefined`（加载中或失败）时不裁剪。工具子项被关掉时用 `selectedToolGroup(current)`（`agentToolDefaults.ts:9-21`）收窄。
- **原因**：A 有真实缺口：`ChatResourceMenu` 调 `useAgentToolSelection(showTools ? availableTools : undefined)`（`client:components/Chat/Input/ChatResourceMenu.tsx:73`），入口隐藏时裁剪直接返回，而 `useAiChat` 仍发送 `store.selectedAgentTools`（`useAiChat.ts:196,448`）。技能裁剪写在两处属于重复。
- **何时该重新考虑**：出现不经过 `MainLayout` 的聊天入口。

#### 决策 35：推荐技能由 `selectable` 一并返回；点击未开启的推荐技能即打开并勾选（AC-33）

- **备选**：A. `GET /api/v1/linsight/skill/selectable` 额外返回「有使用权限、被推荐、未开启」的企业技能，标 `enabled:false`，每行增加 `id`；B. 新增 `GET .../skill/recommended`。
- **选定**：A。前端统一用 `pickerSkills(rows) = rows.filter(r => r.enabled !== false)` 过滤选择器、裁剪和默认预勾；`RecommendedSkills` 用全部行里 `recommended` 的项。点击流程：
  1. `cancelQueries(['linsightSelectableSkills'])`；
  2. `setQueryData` 把该行 `enabled` 改为 `true`；
  3. 把技能加入勾选；
  4. 调 `PUT /api/v1/dsh/skills/{id}/availability {enabled:true}`（`setSkillAvailability` 改为收 id，`client:api/skillCenter.ts:221-223`）；
  5. 成功：失效 `['linsightSelectableSkills']`、`['skill-center']`、`['capability-center']`，提示「已允许在对话中选用「X」」；
  6. 失败：回滚缓存、取消勾选、toast 提示。
- **范围说明**：本设计把推荐技能加入勾选，勾选按决策 33 按账号持久化，所以下一次发送仍是勾选状态（§8.2 Q14 已确认）。
- **原因**：landing 页已为技能选择器拉取 selectable，B 多一次请求。先写缓存再勾选，是因为裁剪 effect 会在下一次渲染时删掉「不在已开启集合里」的勾选（§5 坑 #44）。`getSelectableSkills` 只有 `AiChatInput.tsx:222` 和 `SkillSelector.tsx:113` 两个消费者（grep 核对），混入 `enabled:false` 行不影响其他消费者。
- **何时该重新考虑**：服务端认为在 selectable 里混入未开启行会污染新消费者。

#### 决策 36：1000 行列表用 `@tanstack/react-virtual` 虚拟化，并设阈值（AC-32）

- **备选**：A. 只渲染前 N 条（不满足 AC-27「列出全部」）；B. 虚拟化；C. CSS `content-visibility:auto`（不减少 React 渲染和 Radix 项注册成本）。
- **选定**：B。依赖已存在（`src/frontend/client/package.json:72`），有现成写法（`client:components/ui/DataTable.tsx:2,273-283`，padding 占位）。工具菜单超过 100 行、页面工具列表超过 200 行时启用。不引入 `react-window` / `react-virtuoso`。
- **原因**：1000 个 Radix 菜单项逐个注册到 Collection，信创 CPU 上不可能在 300 ms 内完成。键盘导航在虚拟化后仍可用：Radix roving focus 调 `candidate.focus()` 时不传 `preventScroll`（`@radix-ui/react-menu@2.2.1 dist/index.mjs:811-816`），焦点移到 overscan 行时浏览器原生滚动。阈值让常见规模的行为和已有 jsdom 测试不变（jsdom 里虚拟器渲染 0 行，§5 坑 #43）。配套：已勾选集合改为 `Set`（今天 `isChecked` 是 `selected.some`，`AgentToolSelector.tsx:135`）；`localizeCapability` 结果只按数据缓存（§5 坑 #46）；关键词变化时 `scrollToIndex(0)`（§5 坑 #49）。
- **何时该重新考虑**：技能数量也达到几百个（目前 `SkillSelector` 和 `SkillList` 不虚拟化，现网规模未核实）。

#### 决策 37：开关文案统一为一个键；「默认开启」标签按使用方式显示

- **选定**：
  - 新增 `com_capability_center.allow_in_chat`「允许在对话中选用」，工具和技能共用；删除 `com_capability_center.tool_enabled_setting`、`com_skill_center_enabled_setting`、`com_skill_center_status_enabled`、`com_skill_center_disabled_tag`（grep 核对只被本特性要改的文件引用）。
  - 「默认开启」标签只在 `usage_mode === 'default' && !availability_explicit` 时显示，即用户没有操作过（AC-17 把标签和「没有操作过时显示为打开」绑在一起）。用户操作过之后，开关本身表达状态，不再显示标签。`availability_explicit` 由服务端逐行返回（决策 3），前端不自己推算。
  - 每个 tab 一句说明（AC-20），技能详情的状态胶囊（`client:components/Skills/SkillDetails.tsx:221-227`）换成可见 label；关闭的行标题改为 `text-text-3`；删除「已停用」Tag。
  - 开关只在 `availability_enabled` 为布尔值时渲染（今天 `null` 时也渲染为关，`CapabilityCenterPage.tsx:92`）；开关改为乐观写缓存，不再 `await` 两次失效（:38-43）。
  - 文案把 agent 称为「AI」，先例为 `src/frontend/client/src/locales/zh-Hans/translation.json:3030`；不用「助手」「智能体」，它们已指应用类型（:126-177）。
- **原因**：AC-19 要求文案统一；一词一义。
- **何时该重新考虑**：产品要求标签表达「管理员的设置」而不是「用户没操作过」，改为按使用方式一直显示。

---

## 4. 系统现状（接手必读）

### 4.1 数据流

#### 4.1.1 今天：使用方式有两份事实，「没有记录」等于开

```mermaid
flowchart LR
  WS["WORKSTATION JSON tools[]"] -->|auto_enabled_tool_ids<br/>workstation_service.py:634-657| UA["UserToolAvailabilityService"]
  WS -->|picker_tools configured_tools<br/>capability_catalog.py:111-147| PK["GET /workstation/config<br/>config.py:52"]
  WS -->|awith_auto_enabled_tools<br/>workstation_service.py:660-697| SEND["chat.py:119 / ws/_common.py:124"]
  WS -->|get_open_api_daily_config<br/>workstation_service.py:959-974| OA["开放 API 白名单"]
  ROW["config 行 user-*-availability:*<br/>没有记录 = 开"] --> UA
  UA --> EX["executor.py:355 / 418-423 / 638-645 / 694-701"]
  SKL["linsight_skill.default_checked / auto_enabled"] --> REC["UserSkillsService.records<br/>user_skills.py:30-66"]
```

图题：今天工具的使用方式在工作台 JSON 里，技能的在 `linsight_skill` 行上。

1. **管理端写入**：`DailyChatConfig` 的 `ToolsConfig` → `ToolSelector.tsx:287` 的 `ToolUsageSelect` → `POST /api/v1/workstation/config/daily`（`config.py:133`）→ `update_daily_chat_config` 整块覆盖 JSON（`workstation_service.py:978-985`）。工具页上没有使用方式。
2. **输入框**：`picker_tools(configured_tools=...)`（`capability_catalog.py:111`）返回「前台」名单减去自动启用项；`agentMode` 由名单是否为空决定（`AiChatInput.tsx:363`）。默认预勾只在首次水合时执行（`AgentToolSelector.tsx:96-109`）。技能选择器的 `default_checked` 写死为 False（`linsight/domain/services/skill_service.py:175`）。
3. **日常模式运行**：`POST /chat/completions`（`chat.py:103`）在 :119 注入自动启用项 → `run_send._send`（`run_send.py:801`）把 `tools` 写进消息 → `DirectRunner._prepare`（`direct_run.py:1161`）依次 `_mount_skills`（:1232）、`_default_assemble`（:1443，调 `assemble_tools`，`tool_assembly.py:363`，失败写成 `tool_call` 事件）、`_default_build_agent`（:1598）→ `_work_graph`（:1097）。
4. **深度研究运行**：`_execute_workflow` / `_continue_workflow` / `_resume_workflow`（`task_exec.py:1479`、`:1331`、`:1215`）→ `_generate_tools`（:1893）→ `assemble_planned_tools`（`tool_assembly.py:268`），**任何初始化失败都会抛出，任务中止** → `_create_agent`（`task_exec.py:2155`）。
5. **执行器**：初始化和每次调用都检查个人开关；`_init_tools` 对每个工具查一次 DB（N+1）。
6. **用户端页**：`/dsh/capabilities` 跳过自动启用项（`capability_catalog.py:52-57`），非托管工具 `availability_enabled` 为 `null`（:72）；技能列表来自 `/linsight/skill/center`（`client:api/skillCenter.ts:69-75`），后端已去掉自动启用技能（`linsight/api/endpoints/personal_skill.py:67-74`）。

#### 4.1.2 改动后：一处存储、一个判定函数、三份清单

```mermaid
flowchart LR
  TT["t_gpts_tools_type.default_checked / auto_enabled（新）"] --> MODE["usage_mode_of(row)"]
  SK["linsight_skill.default_checked / auto_enabled"] --> MODE
  ROW["config 行 user-*-availability:*（不变）"] --> EXP["explicit_states(user) 一次查询"]
  MODE --> OPEN["is_opened(mode, explicit)"]
  EXP --> OPEN
  OPEN --> P1["picker_tools / dsh capabilities / skill center / selectable"]
  OPEN --> P2["plan_run_tools → pinned / searchable / dependency"]
  OPEN --> P3["Desktop Work _tools / _skills"]
  OPEN --> P4["executor 检查（require_personal_switch=True 时）"]
  PERM["visible 使用权限"] --> OAPI["开放 API 白名单（不看 OPEN）"]
  PERM --> KB["知识库检索 ensure_tool_key_permitted"]
```

图题：改动后所有消费方都经过同一个 `is_opened`，只有开放 API 和知识库检索只看使用权限。

```mermaid
flowchart TD
  A[DirectRunner._prepare / task_exec._generate_tools] --> B[复制技能：已开启 ∪ 自动启用]
  B --> C[plan_run_tools]
  C -->|pinned| D[assemble_tools：ToolExecutor 并发初始化，失败写成事件或步骤]
  C -->|searchable + dependency| E[DeferredToolPool：只有 DB 行]
  D --> F[create_linsight_agent]
  E --> F
  F --> G[主 agent：DeferredToolsMiddleware]
  F --> H[研究员子 agent：独立实例]
  G -->|search_tools| K[BM25 top≤5 → 初始化 → 写状态 ids]
  G -->|调用池内工具名| L[隐式加载 → override tool]
  K --> M[ToolExecutor._arun：权限 / 个人开关 / 计费逐次检查]
  L --> M
```

图题：运行时只多了一步「算三份清单」和一个中间件，执行路径仍是 `ToolExecutor`。

```mermaid
sequenceDiagram
    participant R as 迁移执行者（启动任务或脚本）
    participant DB as MySQL/DM8
    participant P as F048 权限运行时
    R->>DB: 读迁移标记 capability-usage-modes:{T}
    alt phase=done
        R-->>R: 跳过
    else 没有标记或未完成
        R->>DB: 子租户先 acopy_root_builtin_tools_to_tenant（幂等）
        R->>DB: 阶段 A（一个事务）：写组两列、清技能 default_checked、记 started_at、phase=modes
        R->>DB: 阶段 B1：删用户自选组里可用工具之外、迁移前写的 "true"，phase=cleaned
        loop 每批 200 个用户（user.id ≤ user_id_ceiling），先续期锁
            R->>P: 事务外：每用户两次 batch_check_business_actions
            R->>DB: 短事务：前缀读出已有记录，只插缺少的 "true"，条件更新 last_user_id
        end
        R->>DB: phase=done，写统计
    end
```

图题：迁移按租户分三个阶段，每个阶段的完成状态记在迁移标记里，所以可以续跑。先迁根租户，再迁子租户（含停用和归档的租户）；根租户阶段 A 失败时跳过本次全部子租户。

**升级前状态到使用方式的对照**（决策 11 的冻结逻辑按此实现，upgrade.md 第三节引用）：

| 存储状态 | 旧代码判定 | 代码执行器组 | 联网搜索组 | 其他组 | 写 `"true"` 的范围（决策 13） |
|---|---|---|---|---|---|
| ① 无记录 | `_abuild_default_daily_config`（`workstation_service.py:917-918`、`:946-947`） | 默认勾选（:175） | 默认勾选 | 用户自选 | 两组都是默认勾选，不写 |
| ② 有记录，`tools` 为 null | `parse_config` 补入联网搜索（:858-889）：`webSearch` 为 None 或 `enabled=true` 时默认勾选，`enabled=false` 时仍在名单里但不预勾 | 用户自选 | `webSearch.enabled=false` 时用户自选，否则默认勾选 | 用户自选 | 联网搜索为用户自选时写 |
| ③ 有记录，`tools=[]` | `parse_config` 只判断 `is None`（:864），输入框没有工具 | 用户自选 | 同 ② | 用户自选 | 空，不写 |
| ④ 有记录，`tools` 非空 | 按组取标志（`api/v1/schemas.py:458-477`）；beta1 平铺结构按 `type_id` 归组，有一个叶子默认勾选整组就算（:819-856） | 在名单里按标志，否则用户自选 | 同左 | 同左 | 名单里各用户自选组的 `children` |

组的定位：内置组按 `children[].tool_key` 在当前租户找叶子，取叶子的 `type` 作本租户组 id，继承根租户配置的子租户因此落到自己的副本上；同组出现多次时优先级为自动启用 > 默认勾选 > 用户自选（同 :520-533）；API 组和 MCP 组要求 `tenant_id == 当前租户`，否则视为根租户共享组，阶段 A 跳过（AC-13）；已删除或找不到的组和叶子跳过并写进报告。根租户共享组的子租户用户记录写在子租户 key 前缀下，`tool_id` 用根租户的叶子 id（与 `set_availability` 一致）。

### 4.2 关键数据结构 / 字段约定

| 字段 / 结构 | 类型 / 格式 | 说明 | 谁会消费 |
|---|---|---|---|
| `t_gpts_tools_type.default_checked` / `auto_enabled` | Integer NOT NULL，server_default 0 | 工具组使用方式；同为 1 按自动启用处理 | 全部投影、`plan_run_tools`、迁移 |
| `usage_mode` | `"optional" \| "default" \| "auto"` | 由两列算出，和管理端 `ToolUsage`（`ToolUsageSelect.tsx:6`）同值。两端各自定义类型 | platform、client、开放 API |
| `usage_mode_editable` | bool | `GET /api/v1/tool` 每行，由路由里的 `ToolServices.with_usage_modes` 加上（`GptsToolsTypeRead` 不带这两个键）；租户管理员（读登录时算好的 `login_user.is_global_super` 等，不再查 FGA）且行属于当前租户。缺失按只读 | platform 工具页 |
| `config.key = user-tool-availability:{tenant}:{user}:{tool_id}` | `"true"` / `"false"` | 语义改为：操作过且为开 / 操作过且为关；没有记录时由使用方式决定 | `is_opened`、迁移 |
| `config.key = user-skill-availability:{tenant}:{user}:{skill_id}` | 同上 | 同上；个人技能没有记录时为开 | 同上 |
| `config.key = capability-usage-modes:{tenant_id}` | JSON `{phase: "modes"\|"cleaned"\|"done", started_at, user_id_ceiling, last_user_id, source_state, stats, prior_skill_default_checked, at}` | 迁移标记；`phase` 只前进（条件更新）；`phase != "done"` 时读取路径按旧语义 | 迁移执行者、`is_opened`、管理接口空窗期保护、新增自检项、复核 SQL |
| `availability_explicit` | bool | `/dsh/capabilities`、`/linsight/skill/center` 每行；有显式个人开关记录为真 | client「默认开启」标签（决策 37） |
| `usage_modes_migrating` | bool | `/dsh/capabilities` 顶层；本租户迁移未完成 | client 提示、platform「工具与技能」页提示 |
| 状态键 `deferred_tools_plan` | `Annotated[dict, PrivateStateAttr]`（LastValue） | 第一次运行时三份清单的 id 快照；接力时与当前状态取交集 | `DeferredToolsMiddleware`、`plan_run_tools` |
| 状态键 `deferred_tools_loaded` | `Annotated[list[int], PrivateStateAttr, _merge_loaded]` | 本 agent 本次运行已加载的工具 id；reducer 必须在 `Annotated` 最后 | `DeferredToolsMiddleware` |
| `search_tools(query: str, top_k: int = 5) -> str` | 文本：`已加载以下工具…` / `未能加载：…` / `没有找到匹配的工具…` | 执行步骤 `step_type="tool"`，`params={"query", "top_k"}` | 模型、`ToolCallDisplay.tsx` |
| localStorage `bs:${uid}:selectedSkills` / `bs:${uid}:skillDefaultsApplied` | 技能 name 数组 | 新增；`bs:${uid}:searchType` 废弃，不主动清理 | client |

**管理端文案**（`src/frontend/platform/public/locales/*/bs.json` 的 `capabilityUsage.*`；英日文实现时用 `/i18n-localizer` 复核）：

| 键 | zh-Hans | en-US | ja |
|---|---|---|---|
| `title` | 使用方式 | Usage | 利用方法 |
| `optional` / `optionalDesc` | 用户自选 / 用户自己打开后才能使用 | User opt-in / Users turn it on themselves | ユーザー選択 / ユーザーがオンにすると使えます |
| `default` / `defaultDesc` | 默认勾选 / 默认为用户打开并勾选，用户可以关闭 | On by default / On and checked for users; they can turn it off | 既定でオン / 既定でオン・選択済み。ユーザーがオフにできます |
| `auto` / `autoDesc` | 自动启用 / 不在用户端展示，每次对话都能使用 | Always on / Hidden from users; available in every chat | 常時有効 / ユーザーには表示せず、毎回の会話で使えます |
| `ariaLabel` | {{name}}的使用方式 | Usage of {{name}} | {{name}}の利用方法 |
| `toolHelp` | 决定用户在工作台对话里怎样用到这个工具。用户自选：用户在「工具与技能」页打开后才能使用。默认勾选：默认为用户打开，用户可以关闭。自动启用：不在用户端展示，每次对话都能使用。只对有使用权限的用户生效，不影响助手和工作流。 | 同义英译 | 同義日訳 |
| `skillHelp` | 同 `toolHelp`，「工具」换成「技能」，并加一句：设为自动启用会取消推荐。 | 同义英译 | 同義日訳 |
| `readOnlyNoPermission` | 只有管理员可以修改使用方式 | Only admins can change the usage | 利用方法を変更できるのは管理者のみです |
| `readOnlyShared` | 这是共享来的工具，使用方式由共享方设置 | This tool is shared with you; its owner sets the usage | 共有されたツールのため、利用方法は共有元が設定します |
| `saved` / `savedRecommendationCleared` | 已改为{{mode}} / 已改为自动启用，并取消了推荐 | Changed to {{mode}} / Changed to Always on and removed from recommendations | {{mode}}に変更しました / 常時有効に変更し、おすすめから外しました |

**用户端文案**（`src/frontend/client/src/locales/*/translation.json`）：

| 键 | zh-Hans | en | ja |
|---|---|---|---|
| `com_capability_center.allow_in_chat` | 允许在对话中选用 | Allow in chat | チャットで選択できるようにする |
| `com_capability_center.default_on` | 默认开启 | On by default | デフォルトでオン |
| `com_capability_center.caption_tool` | 打开后，工具会出现在对话输入框的工具菜单里，可以勾选使用。没有勾选的已打开工具，AI 会在需要时自行查找使用；联网搜索和代码执行器需要勾选才会使用。 | Turned-on tools appear in the tools menu of the chat box, where you can select them. AI can also find and use turned-on tools that you did not select when it needs them. Web search and the code executor are used only when you select them. | オンにしたツールは、チャット入力欄のツールメニューに表示され、選択して使えます。選択していないオンのツールも、AI が必要なときに自分で探して使います。ウェブ検索とコード実行は、選択したときだけ使います。 |
| `com_capability_center.caption_skill` | 打开的技能，AI 会在需要时使用；在对话输入框里勾选的技能会被优先使用。关闭后，AI 不会使用它。 | AI uses turned-on skills when it needs them, and uses the skills you select in the chat box first. AI does not use a skill that is turned off. | オンにしたスキルは、AI が必要なときに使います。チャット入力欄で選択したスキルが優先されます。オフにすると、AI はそのスキルを使いません。 |
| `com_capability_center.caption_all` | 打开的工具和技能可以在对话输入框里勾选。没有勾选的已打开项，AI 也会在需要时使用（联网搜索和代码执行器除外）；关闭后，AI 不会使用。 | You can select turned-on tools and skills in the chat box. AI can also use turned-on items that you did not select when it needs them, except web search and the code executor. AI does not use items that are turned off. | オンにしたツールとスキルは、チャット入力欄で選択できます。選択していないオンの項目も、AI が必要なときに使います（ウェブ検索とコード実行を除く）。オフにした項目は使いません。 |
| `dshChat.toolsEmpty` | 在「工具与技能」页打开工具后，可以在这里勾选 | Turn on tools on the Tools & skills page to select them here | 「ツールとスキル」ページでツールをオンにすると、ここで選択できます |
| `com_skill_recommended_enabled` | 已允许在对话中选用「{{0}}」 | "{{0}}" is now allowed in chat | 「{{0}}」をチャットで選択できるようにしました |
| `com_skill_recommended_enable_failed` | 没能打开这个技能，请重试 | Could not turn on this skill. Try again. | このスキルをオンにできませんでした。もう一度お試しください。 |
| `search_tools` 步骤名 | 查找工具 | Find tools | ツールを検索 |

### 4.3 关键模块职责

| 模块 / 文件 | 职责 | 不做什么 |
|---|---|---|
| `tool/domain/services/user_availability.py` | `UsageMode`、`usage_mode_of`、`is_opened`、`opened_ids`、`ensure_opened(_sync)`、`save` | 不再依赖 `WorkStationService`（删除 :27-37 的两个 `_auto_enabled_ids`） |
| `tool/domain/repositories/user_availability.py` | `explicit_states(_sync)`、`explicit_state_sync`、`save`；迁移用的 `existing_keys`、`ainsert_missing`、`adelete_true_except` | 不做判定 |
| `tool/domain/repositories/tool_usage_mode.py`（新） | 在当前租户上下文里用 `strict_tenant_filter` 行锁更新两列 | 不做权限判断 |
| `linsight/domain/services/user_skills.py` | `records(honor_switch=True)` 按 `is_opened` 判定；`honor_switch=False` 时只看启用和 `visible` | 不处理工具 |
| `tool/domain/services/executor.py` | 初始化和每次调用检查使用权限；`require_personal_switch=True` 时检查个人开关；计费 | 不决定哪些工具该挂载 |
| `linsight/domain/services/tool_assembly.py` | `plan_run_tools` 算三份清单；`assemble_tools` 初始化 `pinned` | 不做检索排序 |
| `linsight/domain/services/tool_search_index.py`（新） | BM25 建索引、查询、截断描述（纯函数） | 不初始化工具 |
| `linsight/domain/services/deferred_tools_middleware.py`（新） | `search_tools`、动态加载、隐式加载、读取 SKILL.md 时加载依赖、状态键、上限 | 不检查权限（交给 `ToolExecutor`）；不转换异常 |
| `linsight/domain/services/tool_error_middleware.py`（新） | `ToolErrorToMessageMiddleware`：除 `task` 外的工具异常转成错误 `ToolMessage`；主 agent 与研究员子 agent 始终挂载 | 不处理 `GraphBubbleUp`、`CancelledError` |
| `dsh/domain/services/capability_catalog.py` | `list()`、`picker_tools()` 投影；`set_availability` | 不保存使用方式 |
| `dsh/domain/services/work_capabilities.py` | 桌面端「工作」模式的工具、技能和依赖；`ensure_tool_key_permitted` | — |
| `workstation/domain/services/capability_usage_mode_backfill.py`（新） | 冻结旧逻辑、`plan_tenant`（只读）、`apply_tenant`（阶段 A/B1/B2）、迁移标记、锁、租户排序、`mark_tenant_usage_modes_fresh`、`FRESH_TOOL_GROUP_MODES` | 不改工作台 JSON |
| `platform:components/LinSight/ToolUsageSelect.tsx` | 三选一控件，支持 `readOnly` / `disabled` / `reason` / `className` | 不调接口 |
| `client:` `useAgentToolPreferences` / `useSkillPreferences`（新，挂在 `MainLayout`） | 裁剪、`applyDefaultsOnce`、读写 localStorage | 不渲染 |

### 4.4 改动落点（按区域）

<details><summary>展开文件级清单（供 tasks.md 拆任务）</summary>

**存储与判定**

| 文件 | 改动 | AC |
|---|---|---|
| `tool/domain/models/gpts_tools.py:92-136` | `GptsToolsTypeBase` 加两列；`GptsToolsTypeRead`（:181）经 `tool_read_view` 的 `model_dump`（`tool/domain/services/read_projection.py:66-76`）自动出现在响应里 | 01 |
| `core/database/alembic/versions/v3_2_0b1_tool_type_usage_mode.py`（新） | `revision="v320b1_tool_type_usage_mode"`，`down_revision` 为实现时的唯一 head（今天是 `f006_merge_main_privacy_heads`）；两个 `add_column`，用 `column_exists` 守护，模板 `v3_2_0b1_skill_recommended.py` | 01 |
| `tool/domain/services/tool.py` | `set_usage_mode()`；`add_tools`（:270）构造前清零两列；`get_tool_list` 填 `usage_mode`、`usage_mode_editable` | 01/03/04 |
| `tool/api/tool.py` | 路由 `PATCH /{tool_type_id}/usage-mode`，写审计（参考 `config.py:122-130` 的 `AuditLogService.record`） | 01/03/04 |
| `common/errcode/tool.py`、`src/frontend/packages/locales/src/api_errors/*.json` | `ToolUsageModeReadOnlyError`（15041）、`ToolUsageModeMigratingError`（15042）及三语文案 | 04/14 |
| `linsight/domain/models/linsight_skill.py:290-353`、`linsight/domain/services/skill_service.py:384-389`、`linsight/api/endpoints/skill.py` | `update_switches` 互斥与校验；`set_usage_mode()`；路由 `PATCH /{name}/usage-mode` | 02/05/06 |
| `tool/domain/repositories/user_availability.py`、`tool/domain/services/user_availability.py`、`linsight/domain/services/user_skills.py:30-66` | 决策 3；迁移未完成时按旧语义（读迁移标记，进程内缓存 done） | 16/17/23/24/26 |
| `tool/domain/services/executor.py:86-175,343-446,606-701` | 决策 4 | 35/41/46 |
| `linsight/domain/services/workbench_impl.py:2514-2578` | 代码执行器的 `require_personal_switch` 由调用方传入：深度研究 False，日常模式沿用 `pinned` 项的值 | 35/41 |
| `dsh/domain/services/capability_catalog.py:34-204` | `list()` 已开启判定、排除自动启用组和知识库检索、加 `usage_mode`、`availability_explicit`、顶层 `usage_modes_migrating`；`picker_tools()` 删除 `configured_tools` 分支；`set_availability` 放宽租户检查 | 16-18/22/25/27 |
| `workstation/api/endpoints/config.py:52` | 调 `picker_tools()` 不再传名单 | 27 |
| `linsight/domain/services/skill_service.py:165-179`、`linsight/domain/schemas/skill_schema.py:55-63` | `get_selectable` 返回 `id`、`enabled`、真实 `default_checked`，并含推荐但未开启的技能 | 28/29/33 |
| `linsight/api/endpoints/personal_skill.py:57-93` | `/skill/center` 加 `usage_mode`、`availability_explicit`，`enabled` 按新规则 | 17/18 |
| `dsh/api/endpoints/skills.py:22-46` | 加 `usage_mode`，排除自动启用技能 | 17/18 |
| `dsh/domain/services/work_capabilities.py:20-24,36-61,223-265` | `_skills()` = 已开启 − 服务端专用技能（`SERVER_ONLY_BUILTIN_SKILLS={"bisheng-pptx"}`，`served_to_desktop`，:20-24，保留）；`_tools()` = 已开启 ∪ 知识库检索（按权限）∪ 下发技能的依赖（按权限，`require_personal_switch=False`；服务端专用技能不下发，它的依赖也不计算）；`read_skill`、`skill_dependencies` 对照有使用权限的集合；`ensure_tool_key_permitted` | 45/49 |
| `knowledge/api/endpoints/knowledge_space.py:76`、`selfcheck/domain/checks/kb/probes.py:116-118` | 改调 `ensure_tool_key_permitted` | 49 |
| `workstation/domain/services/workstation_service.py:608-697` | 删除 `awith_auto_enabled_tools` 和 `(a)auto_enabled_tool_ids` | 34/47 |
| `workstation/api/endpoints/chat.py:119`、`selfcheck/domain/checks/ws/_common.py:124` | 删除注入调用 | 34/47 |
| `workstation_service.py:959-974`、`open_api/domain/services/task_mode_service.py:196-233,562-574`、`linsight/domain/services/skill_provisioning.py:271-293` | 开放 API 白名单与技能复制（决策 6、17） | 46-48 |
| `workstation_service.py:978-987` | 决策 16 | 07 |
| `linsight/application/assistant_skills.py:45` | `honor_switch=False`（§5 坑 #6） | INV-ASST-02 |

**新装与升级**

| 文件 | 改动 | AC |
|---|---|---|
| `database/data/t_gpts_tools_type.json` | id 6 加 `auto_enabled: 1`，id 16 加 `default_checked: 1` | 08 |
| `common/init_data.py:135-152` | `seeded_preset_tool_types` 分支写根租户标记 | 08 |
| `linsight/domain/services/builtin_skill_seeder.py:122-135,179`、`linsight/builtin_skills/html-report/SKILL.md:13` | 决策 14 | 08 |
| `workstation_service.py:1126-1265` | 新建分类套用 `FRESH_TOOL_GROUP_MODES` | 08 |
| `tenant/domain/services/tenant_service.py:182`、`tenant/domain/services/tenant_mount_service.py:267` | 在 `acopy` 之前调 `mark_tenant_usage_modes_fresh` | 08 |
| `workstation/domain/services/capability_usage_mode_backfill.py`（新） | 决策 9-13：全部租户（不看 `status`）、全部用户（不看 `user.delete`）、根租户含无 active 行的用户、`started_at`、锁续期与 token 释放、标记条件更新 | 09-14 |
| `linsight/domain/models/linsight_skill.py`（:335 附近） | `aclear_default_checked_for_tenant(session)` | 12 |
| `main.py`（:223 之后、:227 之前） | 启动后台任务，shutdown 时取消 | 09-14 |
| `src/backend/scripts/backfill_capability_usage_modes.py`（新）、`scripts/README.md` | 预览、`--apply`、`--tenant-id`、`--verify`；退出码 0 / 2（有租户未完成）/ 3（权限运行时未就绪） | 09-14 |
| `docs/deploy-checklist/v3.2.0/e2e.json`、`checks.json`、`src/backend/bisheng/selfcheck/checks.json`、`selfcheck/domain/checks/ws/chat.py` | 见下表 | 15 |

**自检与验收清单**

| 编号 | 要改什么 |
|---|---|
| E2E-047 | 前置条件改为「「构建」→「工具与技能」中联网搜索的使用方式为默认勾选（全新部署默认如此）」 |
| E2E-053 | 全新部署时内置技能都是默认勾选：技能页签预期加「显示「默认开启」」；Word 和 PPT 两步改为「只保留对应技能」；HTML 一步改为「确认「网页报告」已勾选」 |
| WS-025（`selfcheck/domain/checks/ws/chat.py:243-253`） | 自检账号直接发 `tools=[web_search]`。升级环境里联网搜索可能是用户自选，自检账号是迁移后创建的，会被拒绝。先读联网搜索组的使用方式和自检账号的个人开关；用户自选且没打开时，临时写个人开关为 `"true"`，登记清理，结束时还原（原来是 `"false"` 的改回，原来没有记录的删除）。默认开启或自动启用时不写。待 QA 确认 |
| WS-015 / WS-018 / WS-036 | `code_refs` 改指 `plan_run_tools`（决策 5），判定逻辑不变 |
| KB-002 | 改为 `ensure_tool_key_permitted`，`check` 文案去掉「没有启用」 |
| APP-002 | 种子 JSON 多两个字段，逐字段比对时同步 |
| WS-038（新增，WS 域，必备，tier=probe，编号待 QA 复核；关联 E2E-006） | 「工具与技能升级迁移已完成」：`tenant` 表全部租户（含停用、归档）都有迁移标记且 `phase="done"`；`fix_hint` 为执行脚本 `--apply` |

改完后把 `checks.json` 复制到 `src/backend/bisheng/selfcheck/checks.json`，运行 `python3 docs/deploy-checklist/validate.py`（`docs/deploy-checklist/README.md`「每个版本怎么维护」第 4 步）。

**运行时**

| 文件 | 改动 | AC |
|---|---|---|
| `linsight/domain/services/tool_assembly.py` | `plan_run_tools(prior_plan=None)`、`RunToolPlan`、`PinnedTool{tool_id, require_personal_switch}`、`PoolEntry{tool_id, tool_key, name, desc, group_name, group_desc, mode, is_preset}`；技能依赖解析（先 `tool_key` 后 `name`）；`ToolAssemblyRequest.channel`；删除 `assemble_planned_tools` | 34/35/37/38/45/47 |
| `workstation/domain/services/direct_run.py` | `_default_assemble` 调 `plan_run_tools`（`channel` 由 `ctx.unattended` 决定；接力时从 checkpointer 读 `deferred_tools_plan`）；按 `pinned` 设 `file_dir`；池子和 `keep_loaded=ctx.relay` 传给 `_default_build_agent` | 34/36/42/47 |
| `linsight/domain/services/tool_search_index.py`（新）、`deferred_tools_middleware.py`（新）、`tool_error_middleware.py`（新） | 决策 18-23 | 36-45 |
| `linsight/domain/services/agent_factory.py` | 参数 `deferred: DeferredToolPool \| None = None`（默认 None，`create_assistant_agent` 等不受影响）；Deferred 放在 resilience 外层；`ToolErrorToMessageMiddleware` 主 agent 和研究员子 agent 始终挂载（决策 18、22） | 36/38/40/41/43-45 |
| `linsight/domain/services/skills_prompt.py` | 技能简介后列出依赖工具名（决策 18） | 45 |
| `linsight/domain/task_exec.py` | `_generate_tools` 改用 `assemble_tools`；`_push_tool_init_failure`；`_build_task_knowledge_tool`（:2128）失败降级成步骤；`_UnifiedRun.open` 存 `self.relay`（:411-418）；`_create_agent` 传池子和 `keep_loaded=self._unified.relay` | 35/40/42/43 |
| `client:components/Chat/Messages/ToolCallDisplay.tsx` 与三语 locale | `search_tools` 在启发式判断之前归为 `"tool"`；`BUILTIN_TOOL_I18N`（:54-59）加名称 | 39 |

**管理端**（路径相对 `platform:`）

| 文件 | 改动 | AC |
|---|---|---|
| `components/LinSight/ToolUsageSelect.tsx`、三语 `bs.json`、`src/frontend/scripts/i18n-baseline.json` | 决策 24、27、29；删除 `bench.toolUsage.*`、`bench.availableTools`、`bench.toolLimitReached`、`bench.fetchToolsFailed`、`bench.webSearchPrompt`、整个 `toolSelector`、`skillManage.columns.autoEnabled`、`skillManage.autoEnabledTip`、`skillManage.autoEnabledOnToast/OffToast` 和无引用的 `skillManage.columns.defaultChecked`、`skillManage.defaultCheckedTip`、`skillManage.defaultCheckedOnToast/OffToast` | 01/02/04/05 |
| `controllers/API/tools.ts`、`pages/BuildPage/tools/ToolItem.tsx`、`pages/BuildPage/tools/index.tsx` | `setToolUsageModeApi`；`headerAction`；列标题行、`savingUsage`、`handleUsageChange` | 01/03/04 |
| `controllers/API/linsight.ts`、`components/LinSight/skill/SkillManagement.tsx` | `setSkillUsageMode`；删除 `setSkillDefaultChecked`、`setSkillAutoEnabled`（:114-120）；「使用方式」列 | 02/03/05/06 |
| `pages/BuildPage/bench/DailyChatConfig.tsx`、`bench/index.tsx`；删除 `bench/ToolsConfig.tsx`、`components/LinSight/ToolSelectorContainer.tsx`、`components/LinSight/ToolSelector.tsx`、`bench/WebSearchConfig.tsx` | 决策 28 | 07 |
| 测试 | 新增 `pages/BuildPage/tools/toolUsageMode.test.tsx`、`bench/dailyConfigNoTools.test.tsx`；`bench/toolUsage.test.tsx` 移到 `components/LinSight/ToolUsageSelect.test.tsx`；更新 `test/toolLazyPermissions.test.tsx`、`SkillManagement.test.tsx`；删除 `test/listSorting.test.tsx:7,25,47-57` 的工具用例；`bench/pickerErrors.test.tsx:6,19-31` 只留 `knowledge` 分支 | 01-07 |

**用户端**（路径相对 `client:`）

| 文件 | 改动 | AC |
|---|---|---|
| `components/Chat/AiChatInput.tsx`、`Input/ChatResourceMenu.tsx`、`Input/ComposerToolPicker.tsx`、`Input/AgentToolSelector.tsx` | 决策 30-32、34；删除没有引用的 `AgentToolList` 和默认导出 `AgentToolSelector` | 27/30/31 |
| `ChatView.tsx`、`ChatLanding.tsx`、`ChatSurfacePresentation.tsx`、`store/modeltype.ts`、`utils/mobileHostBridge.ts`；删除 `Input/ChatFormTools.tsx` | 决策 31 | 31 |
| `Input/agentToolDefaults.ts`、新增 `Input/useSkillPreferences.ts`、`layouts/MainLayout.tsx:41`、`api/linsight.ts:88-99`、`components/Linsight/Input/SkillSelector.tsx` | 决策 33、34；导出 `pickerSkills()` | 28-30 |
| `Input/ComposerToolPicker.tsx`、`pages/capabilities/CapabilityCenterPage.tsx`（抽出 `CapabilityRow`，保持 600 行以内） | 决策 36 | 32 |
| `components/Chat/RecommendedSkills.tsx`、`api/skillCenter.ts:221-223`、`components/Skills/useSkillCenter.ts:27` | 决策 35 | 21/33 |
| `pages/capabilities/CapabilityCenterPage.tsx`、`CapabilityDetail.tsx:45-48`、`api/capabilities.ts:4-17`、`pages/skills/SkillList.tsx:35-86`、`components/Skills/SkillDetails.tsx:174,221-240`、`api/skillCenter.ts:13-60`、`components/Skills/types.ts:44-62` | 决策 37 | 16/17/19-22/25 |
| `locales/{zh-Hans,en,ja}/translation.json` | 按 §4.2 增删键；删除 `dshChat.searchDescription` | 19/20 |

</details>

---

## 5. 已知坑 / 反直觉事实

**存储与判定**

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 1 | 创建工具组时整行复制请求体：`GptsToolsType(**data.model_dump(exclude={"children"}), …)`（`tool/domain/models/gpts_tools.py:609`），请求体由 `GptsToolsTypeRead(**req)` 构造（`tool/api/tool.py:95`） | 字段加在 Base 上之后，任何有创建配额的用户都能带上 `auto_enabled=1`，绕过决策 2 | `ToolServices.add_tools`（`tool/domain/services/tool.py:270`）构造前清零两列。更新路径逐字段赋值（`tool.py:523-536`），本来不复制 |
| 2 | 今天的 `"false"` 在自动启用期间被忽略，但不删除（`user_skills.py:64-65`） | 修改使用方式时「顺手清理」会破坏 AC-23 | 修改使用方式的接口不碰用户记录 |
| 3 | 深度研究代码执行器的初始化会检查个人开关（`workbench_impl.py:2565` → `executor.py:355`），只有前一步的权限异常被捕获（`workbench_impl.py:2532-2538`） | 默认关以后，大部分用户的深度研究失败，违反 AC-35 | 决策 4 |
| 4 | 开放 API 日常对话的接力在 worker 里执行 `execute_direct_run`（`direct_run.py:1676`），只恢复租户 ContextVar（:1684） | 用 ContextVar 做豁免，接力后的调用被个人开关拦截，只有长任务偶发失败 | 决策 4 |
| 5 | `ToolExecutor` 的 `**kwargs` 一路透传到预置工具构造函数（`executor.py:312-332`） | 新参数放进 kwargs 会传进预置工具构造函数，初始化失败或被静默吞掉 | 显式声明参数；单测断言预置工具构造函数收不到它 |
| 6 | 助手构建器列候选技能时用构建者本人的个人开关过滤（`linsight/application/assistant_skills.py:44-55`） | 默认关以后，构建者只能给助手选自己打开过的技能 | 改为 `honor_switch=False`；差别是构建者自己关掉的技能也会出现（§8.2 Q2） |
| 7 | `get_tenant_admin_user` 在根租户只放行全局超管（`user_deps.py:68-75`） | 单租户部署下以为「租户管理员」角色也能改，测试失败 | 与技能接口一致，写进测试用例 |
| 8 | 子租户今天看不到根租户的工具组（`gpts_tools.py:505-508`）；`set_availability` 要求两个 `tenant_id` 都等于当前租户（`capability_catalog.py:189,192`） | 照 AC-04/25 字面写子租户投影，没有入口可达；或者将来恢复共享时子租户开关返回 404 | 决策 8 |
| 9 | 当前唯一 head `f006_merge_main_privacy_heads`（`core/database/alembic/versions/2026_12_15_1454-f006_merge_main_privacy_heads_f006_merge_main_privacy_heads.py:13-14`）名字里的 `f006` 与本特性重名，但不是一件事；本机 `alembic heads` 因 SOCKS 代理缺 `socksio` 不能运行，这个 head 是 AST 解析 174 个 revision 得到的 | 照抄名字误导后人；并行分支合入后 head 会变 | revision 命名 `v320b1_tool_type_usage_mode`；实现时跑 `uv run alembic heads` |
| 10 | 用户端「工具与技能」页的技能列表来自 `/linsight/skill/center`（`client:api/skillCenter.ts:69-75`），它已去掉自动启用技能（`personal_skill.py:67-74`）；`GET /dsh/skills`（`dsh/api/endpoints/skills.py:22-46`）在仓库前端里没有调用方 | 只改 `/dsh/skills` 不改 `/skill/center`，页面状态不对 | 两处都改（§4.4） |

**新装与升级**

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 11 | 「从未保存过前台配置」时，旧代码里代码执行器是默认勾选（`workstation_service.py:175`），不是自动启用 | 把升级环境当新装处理，代码执行器变成自动启用，违反 AC-10 | 决策 12；§4.1.2 状态 ① |
| 12 | `tools` 为 null 且 `webSearch.enabled=false` 时，联网搜索**仍在**名单里，只是不预勾（`workstation_service.py:870-882`） | 漏写这类用户的 `"true"`，联网搜索从输入框消失 | 状态 ② |
| 13 | 「前台」页的保存从不发送 `webSearch`（`platform:pages/BuildPage/bench/index.tsx:449-471`） | 在这个页面保存过的租户，已存 `webSearch` 都是 `null`；按旧 `parse_config` 视为默认勾选 | 状态 ② 的「为 None」分支，冻结逻辑原样保留 |
| 14 | 旧 UI 用户「关了又开」会留下 `"true"`（`user_availability.py:38`） | 新语义下这些记录让「可用工具」之外的工具变为开，违反 AC-11 第 4 条 | 阶段 B1 |
| 15 | 「可用工具」的 `children` 是管理员挑选的子集，新的使用方式作用于整个组（D8） | 默认勾选或自动启用的组升级后组内全部工具生效，范围比升级前大 | 符合 D8；写进 upgrade.md 用户可见变化，预览报告列出这类组 |
| 16 | 子租户内置工具是独立的行，按 `tool_key` 对应（`workstation_service.py:611-617` 注释） | 按组 id 写会写到根租户的行上或写不到 | §4.1.2「组的定位」 |
| 17 | `acopy` 逐字段构造新分类（`workstation_service.py:1186-1200`），新列不会被复制 | 新建子租户的代码执行器变成用户自选，违反 AC-08 | 决策 15 |
| 18 | `acopy` 也被懒调用（`workstation_service.py:149`、`:511`，`common/init_data.py:623`） | 写标记放进 `acopy`，已有租户被误标为新装而跳过迁移 | 决策 12 |
| 19 | 抢不到 `init_default_data` 锁的节点跳过初始化直接启动（`common/init_data.py:23`） | 多节点首启时迁移比新装标记先运行，根租户被当作升级租户 | 决策 9：先等 `init_default_data` 消失 |
| 20 | `parse_config` 和 `_abuild_default_daily_config` 会被本特性改掉 | 迁移读到新行为，结果错误 | 决策 11 + golden 测试 |
| 21 | 个人开关仓储的 `prefix()` 在没有租户上下文或处于 bypass 时抛 `PermissionError`（`tool/domain/repositories/user_availability.py:13-16`）；脚本默认处于 `bypass_tenant_filter`（`src/backend/scripts/AGENTS.md` §7）。`@contextual_operation` 只是 FGA contextual tuple 的作用域（`core/openfga/contextual.py:26-34`），与租户上下文无关。`config` 表没有 `tenant_id` 列，`apply_strict_tenant_filter` 用不上 | 脚本在 bypass 下写记录直接报错；或者误以为 `config` 的删除有租户过滤保护 | 每个租户 `set_current_tenant_id` 进入上下文，只有跨租户枚举时 bypass；B1 按 key 前缀 `user-tool-availability:{T}:`（含末尾冒号）加 id 批量删 |
| 22 | DM8 里 `key` 可能是保留字（未核实） | 复核 SQL 在达梦上报语法错误 | upgrade.md 给 MySQL（反引号）和 DM8（双引号）两种写法 |
| 23 | 部门挂载为租户的路径不创建内置技能（`tenant_mount_service.py:255-290` 没有调 `seed_builtin_skills`） | 以为新租户马上有默认勾选的内置技能，测试失败 | 既有缺口，本特性不修；测试改为重启后断言 |
| 24 | 迁移后回退到旧代码时，`"true"` 与没有记录等价（`user_availability.py:25-29` 只判 `!= "false"`） | 以为回退要清理个人开关 | 只需恢复技能 `default_checked`（upgrade.md 第六节） |
| 56 | 迁移在新版本开始服务之后才执行；阶段 A 之前管理员就能调新的 PATCH，阶段 B1 之前用户就能在页面写 `"true"` | 阶段 A 覆盖管理员的设置（违反 AC-14）；B1 删掉用户按新规则打开的记录（违反 AC-11、AC-23） | 决策 2 空窗期保护；决策 10 的 `started_at` 与 `update_time` 条件 |
| 57 | 没有 active `user_tenant` 行的用户在运行时按根租户处理（`user_deps.py:43-44`）；`user.delete` 是可恢复的禁用（`user/domain/models/user.py:60`） | 只按 `is_active=1` 或 `delete=0` 枚举会漏掉这些用户，他们升级后全部为关 | 决策 13 的用户枚举 |
| 58 | 子租户没有自己的工作台配置行时继承根租户（`tenant_workstation_config.py:116-144`），保存会新建一行 | 保存时去掉 `tools`，子租户从继承变成状态 ②，迁移结果和回退行为都变 | 决策 16 写入解析后的有效值 |
| 59 | 旧镜像没有新 revision 文件，`entrypoint.sh` 的 `alembic upgrade head` 失败即 `exit 1`（`src/backend/entrypoint.sh:52-56`） | 直接部署旧镜像回退时 API 起不来 | upgrade.md 第六节：先用新镜像 `alembic downgrade` |
| 60 | 阶段 B2 逐用户做 BatchCheck。一个用户只属于已归档部门时，部门上下文检查失败（`Department permission facts are not current`），`relation_api` 再包成 `PermissionServiceUnavailableError` 抛出 | 整个租户停在 `cleaned`，一直按旧规则读个人开关（114 实测：根租户 2 个这样的用户） | 只跳过部门上下文出错的用户，记入标记 `stats.skipped_users`；其他「未就绪」错误仍中断租户。这些用户今天的任何权限检查也失败，跳过不改变他们能用什么（`test_capability_usage_mode_backfill.py` 两条用例） |

**运行时**

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 25 | 工具抛出的非 `ToolInvocationError` 异常会中断整次运行（`tool_node.py:383-391`）；`ToolExecutor._arun` 的权限和个人开关检查在 try 之外（`executor.py:694-701`） | AC-41 的「拒绝原因交给 agent」做不到 | 决策 22 |
| 26 | reducer 必须写在 `Annotated` 元数据的**最后**；写成 `Annotated[list[int], _merge, PrivateStateAttr]` 时被忽略，降级成 LastValue（`probe_state.py` 复现 `InvalidUpdateError`） | 并行两个 `search_tools` 时整次运行崩溃 | 决策 20；单测覆盖并行加载 |
| 27 | `thread_id` 等于会话 id（`direct_run.py:216`、`task_exec.py:1908`） | 上一次运行加载的工具泄漏到下一次发送，违反 AC-42 | `before_agent` 清空 |
| 28 | 接力有新的 `run_id`（`run_dispatch.py:564`）；深度研究的接力标志只是 `_UnifiedRun.open` 的局部变量（`task_exec.py:411-418`） | 用 `run_id` 判断「同一次运行」，接力后已加载工具丢失；深度研究拿不到接力标志 | 决策 20 的入口对照表：日常 `keep_loaded=ctx.relay`，深度研究存成 `_UnifiedRun.relay` |
| 29 | `SkillSelectionMiddleware._missing_reply` 在 `request.tool is None` 时拦截技能声明的工具（`agent_factory.py:1817-1834`） | 中间件放在它内层，或可用集合没有池子名字，依赖工具被回复「当前不可用」，违反 AC-45 | 决策 18 接线 |
| 30 | 主 agent 的中间件不包裹子 agent 的调用（`agent_factory.py:2244-2247`） | 子 agent 看不到 `search_tools`，违反 AC-43 | 子 agent 栈里放独立实例 |
| 31 | 前端 `classifyToolType` 只要名字含 `search` 就归为联网（`client:components/Chat/Messages/ToolCallDisplay.tsx:48`） | `search_tools` 的步骤画成联网搜索卡片，结果解析出错 | 启发式之前加 `search_tools → "tool"` |
| 32 | 每次加载工具都改变 `request.tools`，带工具列表前缀的 prompt cache 从这次调用起失效（命中率未实测） | token 成本比估算高 | 追加在末尾、顺序稳定、上限 20 |
| 33 | `allowed-tools` 常见第三方写法如 `Bash(git:*)`、`Read` 不对应任何 `tool_key`（`linsight/domain/services/skills_prompt.py:65-66` 原样展示） | 误当成缺失的 BiSheng 工具 | 只把能匹配到本租户有权限的 `tool_key` 算作依赖 |
| 34 | `tool_key` 在租户内唯一，由 DB 约束 `uk_gpts_tools_key_tenant(tool_key, tenant_id)` 保证（`tool/domain/models/gpts_tools.py:142`，已核实）；跨租户（根租户共享组）不保证 | 两个 `BaseTool` 重名，provider 返回 400 或调用错误工具 | `plan_run_tools` 仍按名字去重，先保留 `pinned`，池里同名丢弃并记日志 |
| 35 | MCP 初始化是同步构造（`executor.py:299-310`），在 async 中间件里直接调用会占用事件循环 | 一次加载 5 个时短暂阻塞 | 与 `assemble_tools` 现状一致；`asyncio.gather` 并发；实测超过 100 ms 改 `asyncio.to_thread` |
| 36 | 桌面端 `_tools()` 每次 `call_tool` 都重算（`work_capabilities.py:171`），技能依赖要读对象存储的 bundle（`_read_bundle`，:282-317） | 每次调用读全部已开启技能的 bundle，延迟随技能数线性增长 | 按 `(tenant_id, skill_id, content_hash)` 做进程内缓存；bundle 内容不可变，多节点安全（C8 禁止的是本地文件共享状态） |
| 37 | `before_agent` 在图里新增一个节点，升级前停在 HITL 的检查点能否在新图恢复未核实（`skills_prompt.py:44-48` 有为兼容旧检查点保留节点名的先例） | 升级当天正在等回答的任务无法恢复 | 集成测试：旧图停在 ask_user，新图 `Command(resume)` |
| 53 | resilience 的回合预算靠收窄 `request.tools` 收尾（`resilience_middleware.py:257-260`、:698），列表里靠前的中间件在外层 | Deferred 放在 resilience 内层时，收窄之后又加回池内工具，预算超支 | 决策 18：Deferred 放在 resilience 外层；单测断言 stage 2/3 时绑定的工具里没有池内工具和 `search_tools` |
| 54 | MCP 工具的 `tool_key` 是 `{name}_{uuid8}`，API 工具是 `tool_type_{id}_{md5(name)}`（`gpts_tools.py:717-722`） | 技能 `allowed-tools` 按 `tool_key` 匹配时，MCP 和 API 依赖永远匹配不到，AC-45 只对预置工具成立；BM25 被随机后缀污染 | 决策 17 两步匹配；决策 21 非预置工具不索引 `tool_key` |
| 55 | 工具异常转换如果挂在 Deferred 上，Deferred 不挂载的运行（开放 API、池为空、子 agent 无池子）仍会中断 | AC-40 / AC-41 在这些运行里落空 | 决策 22：独立的 `ToolErrorToMessageMiddleware` 始终挂载 |

**管理端**

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 38 | `AccordionTrigger` 把 children 包在 `<button>` 里 | 控件放进行头，点击会展开或收起整行 | 决策 26 |
| 39 | `ToolItem` 同时被助手工具选择抽屉使用 | 使用方式出现在助手的工具选择里，违反 INV-ASST-02 | 决策 26 |
| 40 | 知识库检索在管理端被 `hidePlatformHiddenTools` 隐藏（`platform:controllers/API/tools.ts:25-43`） | 以为前端隐藏就安全 | 后端 `usage-mode` 接口拒绝专用入口工具 |
| 41 | i18n：`tools.availableTools` 与要删的 `bench.availableTools` 叶子名相同但仍在使用（`EditMcp.tsx:382`、`EditTool.tsx:294`）；删除 `toolSelector.*` 会消除记录在 `src/frontend/scripts/i18n-baseline.json:55-57` 的三条漂移，`check-i18n.mjs:208-221` 对已消除的漂移也报错 | 按叶子名删键会删掉在用文案；CI 失败 | 按完整路径删除并用 `find-dead-i18n-keys.mjs` 复查；同一 PR 运行 `node scripts/check-i18n.mjs --update-baseline` |
| 42 | 要删的文件在 `eslint-suppressions.json` 有冻结条目（:15,23,1050,1058，及 :1066,1510,1546） | 留下过期条目（lint 是否因此失败未核实） | 删除后 `pnpm --filter bisheng lint:prune`，只提交缩小部分 |

**用户端**

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 43 | `@tanstack/react-virtual` 在 jsdom 里拿不到元素尺寸，默认渲染 0 行 | 一刀切虚拟化让大量已有测试找不到行 | 阈值；大列表测试传 `initialRect` 并 mock `offsetHeight`（mock 方式未核实） |
| 44 | 技能裁剪 effect 每次渲染删掉不在已开启集合里的勾选；selectable 查询 `staleTime:0` 且 `refetchOnWindowFocus` | 点击未开启的推荐技能后，勾选在下一次渲染或聚焦重取时被裁掉 | 决策 35 的顺序 |
| 45 | 删掉 `NEW_DEFAULT_TOOL_KEYS` 后，v3.1.0-alpha1 之前遗留、从未加载过新客户端的快照，即使租户把代码执行器迁成默认勾选（状态 ①），也不会预勾它；代码执行器是固定接线工具，不进 `search_tools` | 这类用户在日常模式里用不到代码执行器，除非手动勾选 | 接受；两个条件同时成立才发生；写进 upgrade.md 已知限制 |
| 46 | `useLocalize()` 每次渲染返回新函数引用（`client/AGENTS.md`） | 以它为依赖的 `useMemo` 等于不缓存，每敲一个字重算 1000 行 | 缓存只依赖数据 |
| 47 | 技能页只对 `canManageWorkbenchConfig` 为真的用户可见（`platform:pages/BuildPage/tools/index.tsx:190`），`linsight_skill` 没有 `is_shared` | 为技能写一套永远走不到的只读分支 | 技能列只有可编辑和停用即禁用两种状态 |
| 48 | `SkillManagement` 用 `notification.open` 显示成功（:111），平台规则要求轻提示用 `toast.show` | 新代码照抄 | 新提示用 `toast.show`，旧提示不在范围 |
| 49 | 工具菜单搜索框按 Enter 时点击「第一个已挂载的行」（`client:components/Chat/Input/ComposerSubmenu.tsx:24,32-35`） | 虚拟化后列表已滚动时，第一个已挂载行不是第一条结果 | 关键词变化时 `scrollToIndex(0)` |
| 50 | 列表行开关在 `availability_enabled === null` 时也渲染为关（`CapabilityCenterPage.tsx:92`） | 子租户看到根租户共享工具或非托管工具时开关显示为关，拨动后被拒绝 | 只在布尔值时渲染；服务端为共享工具返回布尔值 |
| 51 | `bsConfig` 查询 `refetchOnMount:false`（`client:hooks/queries/endpoints/queries.ts:93`），页面开关后能立即重取只是因为 `MainLayout` 一直持有它 | 把偏好 hook 移出 `MainLayout` 后，回到输入框显示旧目录，AC-21 失效 | 在两个 hook 里写注释；AC-21 测试覆盖 |
| 52 | `labelForGroup` 只本地化图像生成和 Image View（`AgentToolSelector.tsx:58-67`） | 联网搜索从旧入口移到工具组后，en/ja 用户可能看到中文组名（服务端是否本地化未核实） | 不在本特性修复；验收发现则补一条映射 |

---

## 6. 对外契约与依赖

### 6.1 我提供给别人的（Outgoing）

| 契约 | 形式 | 变化 | 谁在用 | AC |
|---|---|---|---|---|
| `PATCH /api/v1/tool/{tool_type_id}/usage-mode` | HTTP，新增 | 请求 `{usage_mode}`，响应 `{tool_type_id, usage_mode, default_checked, auto_enabled}`；租户管理员且行属于当前租户；拒绝专用入口工具；本租户迁移阶段 A 未完成时返回 15042；写审计 | platform 工具页 | 01/03/04/14 |
| `PATCH /api/v1/linsight/skill/{name}/usage-mode` | HTTP，新增 | 请求 `{usage_mode}`，响应 `{ok, usage_mode, default_checked, auto_enabled, recommendation_cleared}`；技能停用或为个人技能时返回 `SkillValidationError`；阶段 A 未完成时返回 15042 | platform 技能表 | 02/03/05/06/14 |
| `PATCH /api/v1/linsight/skill/{name}/default-checked`、`/auto-enabled` | HTTP，保留 | 内部改走 `update_switches`，设一列为真时清另一列；管理端不再调用 | F005 e2e、脚本 | 02 |
| `GET /api/v1/tool` | HTTP | 每行多 `default_checked`、`auto_enabled`、`usage_mode`、`usage_mode_editable` | platform | 01/04 |
| `POST /api/v1/tool`、`PUT /api/v1/tool` | HTTP | 忽略请求体里的使用方式字段 | platform、外部脚本 | 04 |
| `GET /api/v1/workstation/config` 的 `tools` | HTTP | 只含已开启、非自动启用、非专用入口的工具组；`children` 只含已开启工具；`children[].enabled` 恒为 true 以兼容；组上 `default_checked = (usage_mode=="default")`，新增 `usage_mode`；没有已开启工具的组不返回 | client 输入框、桌面端「对话」 | 27/29/30 |
| `GET /api/v1/dsh/capabilities` | HTTP | 工具行 `availability_enabled` 按 `is_opened` 计算（共享工具为布尔值），新增 `usage_mode`、`availability_explicit`，顶层新增 `usage_modes_migrating`；排除自动启用组和 `bisheng_knowledge_search`；技能行 `ready` 只要求依赖工具有使用权限 | client「工具与技能」页、桌面端 | 16-18/22/25/45 |
| `PUT /api/v1/dsh/capabilities/{tool_id}/availability` | HTTP | 允许当前租户或根租户的行，`visible` 检查不变 | client | 25 |
| `GET /api/v1/linsight/skill/center`、`GET /api/v1/dsh/skills` | HTTP | `enabled` 按 `is_opened`；新增 `usage_mode`、`availability_explicit`；都不返回自动启用技能 | client 技能页；`/dsh/skills` 的仓库外消费方（DSH，未核实） | 17/18/26 |
| `GET /api/v1/linsight/skill/selectable` | HTTP | 每行新增 `id`、`enabled`；`default_checked` 为真实值（个人技能恒 False）；含已开启技能和「有使用权限、被推荐、未开启」的企业技能（`enabled:false`）；不含自动启用和停用技能 | client 技能选择器、推荐技能 | 28/29/33 |
| `POST /api/v1/workstation/config/daily` | HTTP | 服务端保留已存 `tools`，忽略请求里的值；其余字段照常保存 | platform「前台」、`AppCenter` | 07 |
| `POST /api/v1/workstation/chat/completions` 的 `tools` | HTTP | 语义改为「本次勾选」：服务端剔除非已开启项、补上自动启用项 | client、桌面端「对话」 | 34 |
| 开放 API `GET /api/v2/workstation/config`（daily 与 task） | HTTP | `tools` 为调用方有使用权限的全部工具组（不含专用入口），每组带 `usage_mode`，`children` 为该组全部未删除工具；task 的 `skills` 按使用权限 | 外部集成 | 48 |
| 开放 API 提交校验（`check_tools` / `check_skills`）与运行 | HTTP | 白名单按使用权限；运行中不检查个人开关；只用传入的工具和技能；没有 `search_tools`；日常对话不使用技能（与今天一致，传入的 `skills` 被丢弃）；工具失败转成错误结果，运行继续 | 外部集成 | 40/41/46/47 |
| Desktop Work MCP（`list_tools` / `call_tool` / `list_skills` / `read_skill`） | MCP | 技能 = 已开启 − 服务端专用技能（PPT 制作，`work_capabilities.py:20-24`）；工具 = 已开启 ∪ 知识库检索（按权限）∪ 下发技能的依赖（按权限） | DSH 桌面端 | 45/49 |
| `/knowledge/space/retrieve` | HTTP | 只查使用权限 | DSH 桌面端 | 49 |
| 执行步骤 `search_tools`；深度研究「工具初始化失败」步骤 | 事件 / `TASK_EXECUTE_STEP` | 新工具名；初始化失败从任务失败改为失败步骤加任务继续，`extra_info` 写法同 `skill_load_failed` | client 时间线 | 39/40 |
| `ToolExecutor.require_personal_switch`；`init_by_tool_id(s)` / `_init_tools` 同名参数 | Python | 新增，默认 True | `tool_assembly`、`workbench_impl`、`work_capabilities` | 35/45/46 |
| `ToolAssemblyRequest.channel`、`plan_run_tools`、`RunToolPlan` | Python | 新增；`assemble_tools` 改收计划；`assemble_planned_tools` 删除 | `direct_run`、`task_exec` | 34-47 |
| `create_linsight_agent(deferred=None)` | Python | 新参数，默认 None；`ToolErrorToMessageMiddleware` 与 `deferred` 无关，始终挂载 | `direct_run`、`task_exec`；`create_assistant_agent` 不受影响 | 36/40/43 |
| `UserSkillsService.records(honor_switch=True)` | Python | 新参数；默认语义变为「已开启」 | `skill_service.py:169,184,205`、`skill_provisioning.py:293`、`dsh/api/endpoints/skills.py:25`、`personal_skill.py:67,107`、`work_capabilities.py:59`、`capability_catalog.py:81`、`personal_skill_service.py:173`；传 False 的是 `task_mode_service.py:210`、`assistant_skills.py:45`、开放 API 运行 | 44/46 |
| 迁移标记 `capability-usage-modes:{tenant_id}`、脚本 `backfill_capability_usage_modes.py`、启动日志前缀 `capability usage modes backfill` | 存储 / 运维 | 新增；读取路径在标记不是 `done` 时按旧语义 | 运维、自检、upgrade.md、`is_opened` | 09-15 |
| 种子 `t_gpts_tools_type.json` | 数据 | id 6 `auto_enabled=1`，id 16 `default_checked=1` | `init_default_data`、APP-002 | 08 |
| 删除：`WorkStationService.awith_auto_enabled_tools`、`(a)auto_enabled_tool_ids`、`ensure_tool_key_enabled` 的知识库用法；platform `setSkillDefaultChecked` / `setSkillAutoEnabled`；client `searchType` 原子、`PreparedMobileHostSend.searchEnabled` | 删除 | 宿主继续传 `searchEnabled` 不会报错，但不起作用 | 手机 App 宿主（仓库外） | 31/34 |

### 6.2 我依赖别人的（Incoming）

| 依赖 | 形式 | 风险点 |
|---|---|---|
| `batch_check_business_actions`（`permission/application/business_authorization.py:219`） | 内部 API（C4） | 每次 BatchCheck 对每个资源执行 `registry.resolve`（:248-258），迁移在大规模下的耗时未核实；权限运行时未就绪时迁移跳过阶段 B |
| `ToolServices.get_tool_list(action="visible")` 对开放 API 服务账号 operator 的结果 | 内部 API | 是否与 `afilter_tools_by_use_permission` 一致未核实；不一致时开放 API 白名单改用 `aget_tenant_tool_type` 加 `afilter_tools_by_use_permission` 两步 |
| langchain `create_agent` 在有 `wrap_tool_call` 时跳过未知工具校验（`factory.py:1373-1385`）；ToolNode 对未注册名 `tool=None`（`tool_node.py:1177-1186`） | 框架行为 | 升级 langchain / langgraph 时必须重跑 `probe_dyn.py` 对应的单测 |
| deepagents `PrivateStateAttr` 不进子 agent 输入（`subagents.py:929`、`:847`） | 框架行为 | 同上，`probe_state2.py` 对应单测 |
| Redis checkpointer 持久化图状态 | 基础设施 | 已加载工具跨 worker 依赖它 |
| `config` 表 `key` 唯一索引（`common/models/config.py:31`） | 数据库 | 迁移幂等插入和前缀查询依赖它 |
| `user_tenant` / `user` 表 | 数据库 | 单租户环境是否每个用户都有 `user_tenant` 行未核实，所以单租户改按 `user` 枚举 |
| jieba（`common/utils/query_terms.py:20,140`） | 库 | 分词结果影响命中率 |
| `@tanstack/react-virtual`（`src/frontend/client/package.json:72`）、Radix menu roving focus 不传 `preventScroll` | 前端库 | Radix 升级后需重测虚拟列表的键盘导航 |
| SKILL.md `allowed-tools` 与 `metadata.bisheng-work.tool_ids` | 隐式数据契约 | 技能作者写的名字不是 `tool_key` 时不算依赖 |
| 手机 App 宿主 `searchEnabled` | 仓库外 | 宿主若依赖它开启联网搜索，需改为在 `tools` 里传工具组 |

---

## 7. 测试与可观测

### 7.1 AC 追溯表

| AC | 实现它的决策 / 章节 | 主要验证 |
|---|---|---|
| AC-01 | 决策 1、2、24、26 | Vitest：三个分类各工具组有 `combobox`；后端 `usage_mode_of` 四种组合 |
| AC-02 | 决策 1、2、24 | `SkillManagement.test.tsx` |
| AC-03 | 决策 2、25 | PATCH 后 GET 读回；前端乐观更新、回滚、toast |
| AC-04 | 决策 2、8、27；§5 坑 #1、#7、#47 | 非管理员 403；非本租户行返回 `ToolUsageModeReadOnlyError`；`POST /tool` 带 `auto_enabled=1` 读回为 0；只读控件 |
| AC-05 | 决策 2、27 | 停用技能 PATCH 被拒；控件 `aria-disabled` |
| AC-06 | 决策 2、25 | `recommended=0` 且 `recommendation_cleared=True`；推荐开关立即关闭 |
| AC-07 | 决策 16、28 | 提交不同 `tools` 后存储不变；继承子租户和状态 ① 租户保存一次后迁移计划不变；保存请求不含 `tools` |
| AC-08 | 决策 12、14、15 | 种子、`_seed_one`、`acopy` 新建分类、`FRESH_TOOL_GROUP_MODES` 与种子一致 |
| AC-09 | 决策 10、11、13；§4.1.2 状态 ④ | 冻结逻辑 golden 测试 |
| AC-10 | 决策 11；§4.1.2 状态 ①-③；§5 坑 #11-#13 | 每种状态一个用例 |
| AC-11 | 决策 3、13；§5 坑 #14、#56、#57 | 写入规则单测（含已停用用户、无 active 行的根租户用户、默认勾选组里不在 `children` 的 `"true"` 保留）；抽样用户迁移前后输入框工具集合相同 |
| AC-12 | 决策 13、14 | 技能清零与写 `"true"`（含停用的企业技能，重新启用后为开） |
| AC-13 | 决策 8、13；§4.1.2「组的定位」 | 两租户加一个共享 MCP 组的迁移（共享组今天为空集，见 §8.2 Q1） |
| AC-14 | 决策 2、9、10、12 | `done` 时零写入；中断续跑；`user_id_ceiling`；并发执行者（锁过期重叠时标记不倒退）；阶段 A 前 PATCH 返回 15042；B1 不删 `started_at` 之后写的记录；新建租户与后台任务的竞态 |
| AC-15 | 决策 9；upgrade.md 第二节 | 审阅 upgrade.md |
| AC-16 | 决策 3、37 | `is_opened` 9 格表驱动；页面开关为关、无 Tag |
| AC-17 | 决策 3、37 | 默认勾选、没有操作过时显示打开和「默认开启」；操作过之后不显示标签 |
| AC-18 | 决策 5；§6.1 `/dsh/capabilities`、`/skill/center` | 服务端投影不含自动启用项 |
| AC-19 | 决策 37 | `getByRole('switch', {name})` 覆盖四处 |
| AC-20 | 决策 37；§4.2 文案 | 三个 tab 各渲染说明（工具说明含「联网搜索和代码执行器需要勾选才会使用」） |
| AC-21 | 决策 30、34、35；§5 坑 #51 | 页面开关后 `invalidateQueries` 含 `bishengConfig` / `linsightSelectableSkills`；手工不刷新验证 |
| AC-22 | 决策 7；§6.1 `/dsh/capabilities` | 服务端投影不含 `bisheng_knowledge_search` |
| AC-23 | 决策 3；§5 坑 #2 | 切换序列：用户自选 → 默认勾选 → 用户自选；自动启用期间的 `"false"` |
| AC-24 | 决策 3、33 | 同上；中途变为默认项在下一次目录变化时预勾 |
| AC-25 | 决策 8；§5 坑 #8、#50 | 子租户对根租户行 `set_availability`；共享工具返回布尔值 |
| AC-26 | 决策 3 | 个人技能没有记录时为开 |
| AC-27 | 决策 3、30、32；§6.1 `/workstation/config` | 组内只开一个工具时只返回它；空目录显示空态 |
| AC-28 | 决策 33、35 | `get_selectable` 默认项为真；`enabled:false` 行不进选择器 |
| AC-29 | 决策 33 | `applyDefaultsOnce` 单测；`useSkillPreferences` 刷新恢复 |
| AC-30 | 决策 34 | 布局 hook：目录 `[]` 清空、`undefined` 不裁剪、子工具收窄 |
| AC-31 | 决策 31 | 不存在 `com_tools_web_search` 菜单行 |
| AC-32 | 决策 36；§5 坑 #43、#46、#49 | Jest 只断言挂载行数；耗时手工测（§7.3） |
| AC-33 | 决策 35；§5 坑 #44 | `RecommendedSkills` 用例；手工落地页点击 |
| AC-34 | 决策 5、17 | `plan_run_tools` 三类进 `pinned`；未开启的勾选被剔除 |
| AC-35 | 决策 4、17；§5 坑 #3 | 用户自选且未打开时深度研究正常执行代码；无权限时跳过 |
| AC-36 | 决策 18、19、21 | 假模型驱动：先 `search_tools` 再调命中工具 |
| AC-37 | 决策 17、21 | 索引排除项；`top_k` 截断到 5 |
| AC-38 | 决策 18 | 池为空时 `tools==[]`、提示词无该行 |
| AC-39 | 决策 19；§5 坑 #31 | 按需加载的工具产生计费记录；步骤显示「查找工具」 |
| AC-40 | 决策 22；§5 坑 #55 | 深度研究一个工具初始化失败，出现失败步骤，任务完成；日常、开放 API、无池子的研究员子 agent 里工具调用抛异常，运行继续 |
| AC-41 | 决策 4、22 | 运行中写入 `"false"` 后下一次调用返回拒绝原因，运行继续；`require_personal_switch=False` 时撤销权限后下一次调用被拒；开放 API 通道撤销权限后同样被拒且运行继续 |
| AC-42 | 决策 17、20；§5 坑 #27、#28、#37 | 两次发送状态清空；接力、HITL 恢复保留；另一进程重建；深度研究三个入口按对照表取 `keep_loaded`；接力时运行中新打开的工具不出现 |
| AC-43 | 决策 18、20；§5 坑 #30 | 子 agent 独立加载，主 agent 看不到 |
| AC-44 | 决策 3、17 | 复制的技能 = 已开启 ∪ 自动启用 |
| AC-45 | 决策 4、17、18、23；§5 坑 #29、#33、#54 | 依赖工具（有权限、未开启）在读取 SKILL.md 后出现在 `request.tools`，也可隐式加载并执行；个人开关为 `"false"` 的联网搜索被技能依赖时可用；MCP / API 依赖按名字匹配；可搜索池为空、技能依赖池非空时挂 Deferred 但没有 `search_tools`；`ready=True` |
| AC-46 | 决策 4、6 | 开放 API 传入一个用户已关闭的工具可以调用；接力后不被拒绝；任务传入有权限但已关闭的技能被挂载，无权限的返回 26067；日常对话传入技能时不挂载技能（与今天一致） |
| AC-47 | 决策 5、17 | `channel=open_api` 时两个池为空、不补自动启用项 |
| AC-48 | 决策 6 | `GET /api/v2/workstation/config` 列出有权限但个人开关为关的组，带 `usage_mode` |
| AC-49 | 决策 4、7；§6.1 Desktop Work | `list_tools` 内容；`/knowledge/space/retrieve` 在用户没打开时可用；`bisheng-pptx` 已开启也不在 `list_skills` 里，它的依赖工具不进 `list_tools` |
| AC-50 | 决策 18、23 | 中间件单测：加载满 20 个后 `search_tools` 返回「已达上限」、不再加载新工具；读取 SKILL.md 加载的依赖工具不计入；主 agent 与子 agent 各自计数 |

### 7.2 分层策略

- **后端单元**（沿用 `src/backend/test/tool/test_user_tool_availability.py`、`test_tool_executor_availability.py`、`test/dsh/test_capability_catalog.py`、`test/linsight/test_skill_auto_enabled.py`；新增 `test/workstation/test_capability_usage_mode_backfill.py`；`test/workstation/test_tool_auto_enabled.py` 按新来源重写；`test/linsight/test_builtin_skill_seeder.py`、`test_pptx_pptd_skill.py`、`test_skill_api.py` 随决策 14 修改）：`is_opened` 表驱动、`plan_run_tools`、BM25 索引、中间件（reducer 并行写、`keep_loaded`、异常转换、上限）、迁移规则与 golden、N+1（10 个工具 `explicit_states_sync` 只调 1 次）。三个探针脚本转成单测。
- **后端集成**（API + MySQL；DM8 交中央回归）：管理员设置 → `/dsh/capabilities` 读回 → 执行器判定；规模测试：每次发送的 BatchCheck 次数为常数，`plan_run_tools` 的 SQL 条数不随工具数增长（100 与 1000 个工具对比）；开放 API 有权限但个人开关为关的完整链路（含接力）；迁移 revision 连跑两次 `alembic upgrade head`；迁移按 `src/backend/scripts/AGENTS.md` §10 在 N 和 2N（分别放大用户数和资源数）下测 SQL 条数、BatchCheck 次数和耗时，第二次运行 SQL 条数为常数；旧图停在 ask_user、新图恢复。
- **e2e**：参照 `src/backend/test/e2e/test_e2e_f005_auto_enabled_capabilities.py` 另建 F006 文件，覆盖 AC-16/17/21/23/24/49。
- **前端**：platform 用 Vitest（`pnpm --filter bisheng test` / `lint` / `typecheck`）；client 用 Jest，在 `src/frontend/client` 下用现有 `node_modules`，不为跑 jest 而 `pnpm install`（canvas 坑）；两端都跑 `pnpm check-i18n`。

### 7.3 手动验证

- **116 迁移演练**：恢复一份升级前备份，按 upgrade.md 取基线，执行预览、`--apply`、`--verify`，抽样用户比对输入框工具和技能选择器。
- **性能（AC-32）**：mock 服务返回 1000 个工具，Chrome Performance 开 4x CPU 降速：打开工具菜单从点击到绘制不超过 300 ms，每输入一字 INP 不超过 100 ms，页面滚动没有超过 50 ms 的长任务。在信创浏览器（Chromium 108）复测一次。
- **按需加载**：不勾选、只打开天眼查，问企业信息，执行过程里看到「查找工具」和天眼查两个步骤。
- **管理端**：en / ja 下控件标签不截断；子租户管理员和普通构建者看到只读；`multi_tenant.enabled=false` 下检查文案。
- **桌面端「对话」**：与网页端对照工具菜单，并重复 AC-21 的不刷新验证。

### 7.4 可观测

- 迁移：日志前缀 `capability usage modes backfill`；迁移标记的 `stats`；新增自检项「工具与技能升级迁移已完成」；脚本 `--verify` 退出码。
- 运行时：`search_tools` 和被加载工具照常产生执行步骤（`linsight/domain/services/stream_event_mapper.py:633`、`:729`，后端不改）。建议在运行指标里记录每次运行的加载数（决策 23 的重新考虑条件）和 `plan_run_tools` 耗时（决策 17）。

---

## 8. 后续改进 / 不打算做的事

### 8.1 已知短板

- 迁移有空窗期（决策 9）。空窗期内读取路径按旧语义，输入框不按旧名单收窄，可能列出较多工具；大规模环境用离线步骤规避；实测超过阈值时改挂 entrypoint。
- 同一循环里的使用权限检查仍是每工具一次（`executor.py:432-433`），是既有问题，不在本特性内。
- `search_tools` 不做向量检索（决策 21）；技能不虚拟化（决策 36）。
- 部门挂载为租户的路径不创建内置技能（§5 坑 #23），沿用既有行为。
- 迁移模块和冻结逻辑在确认全部现场迁移完后的下一个版本删除，同时删除工作台 JSON 的 `tools` 字段（决策 11、16）。

### 8.2 待确认的口径（都不推翻已确认的 AC；标「待用户确认」的需要用户或产品回答）

| # | 问题 | 本设计的处理 |
|---|---|---|
| Q1 | AC-04 / AC-13 / AC-25 里的「根租户共享的工具组」今天是空集（决策 8） | 按防御式实现：管理接口拒绝、个人开关接受、迁移跳过；不建子租户投影 |
| Q2 | 助手构建器改为只按使用权限列出技能后，构建者自己关掉的技能也会出现在候选里（§5 坑 #6） | 视为满足「助手的技能选择不受影响」 |
| Q3 | AC-41 写「与今天一致」，但今天逐次调用被拒绝时整次运行中断（§5 坑 #25，探针验证） | 按 AC-41 正文实现「拒绝原因交给 agent，运行继续」，比今天宽松 |
| Q4 | 开放 API 传入的技能声明了依赖工具、但调用方没传这个工具（AC-45 与 AC-47 的交集） | 按 AC-47 不补入；需产品确认 |
| Q5 | AC-40 的「显示该工具失败」：`search_tools` 命中时初始化失败的工具 | 失败写在 `search_tools` 步骤输出里，不单独生成失败步骤；直接挂载的失败照常单独成步骤 |
| Q6 | AC-10 第 2 条「工具名单为空」是否包括 `tools=[]` | 包括（状态 ③）：联网搜索按 `webSearch` 开关定使用方式；旧输入框此时没有工具，不写 `"true"` |
| Q7 | AC-09 / D8：默认勾选或自动启用的组升级后覆盖整组，而不是管理员原来挑选的子工具 | 按 D8 实现，写进 upgrade.md 用户可见变化 |
| Q8 | AC-04 对技能：技能页只对管理员可见，非管理员看不到技能的使用方式 | 视为满足「不允许修改」，不为非管理员开放技能页 |
| Q9 | AC-17：用户关掉默认项后是否仍显示「默认开启」 | 不显示。只在用户没有操作过时显示（决策 37），按审查意见从「一直显示」改回 |
| Q10 | 技能勾选刷新后保留是新行为：今天技能勾选只在内存（`client:store/linsight.ts:276`） | **已确认**：技能勾选按账号持久化，spec §0 已写明为新行为（决策 33） |
| Q11 | AC-41 括注「与今天一致」与实际不符（同 Q3） | **已确认**：spec 括注已改为「今天会中断整次运行，本特性改为继续」，行为不变 |
| Q12 | 开放 API 日常对话是否接受技能：今天静默丢弃 `skills`（`chat_service.py:1347`） | **已确认**：日常对话保持今天的行为、不使用技能，`chat_service.py:1347` 不改；只有任务按使用权限接受技能（spec AC-46、AC-47，决策 6） |
| Q13 | 决策 23 每个 agent 每次运行最多加载 20 个工具，AC-36 没有这个上限 | **已确认**：保留上限，技能依赖不计入，已写入 spec AC-50 |
| Q14 | 点击推荐技能后的勾选是否只对本轮生效 | **已确认**：加入按账号持久化的勾选，下一次发送仍勾选（决策 35） |
| Q15 | AC-20 的说明要限定固定接线工具：联网搜索、代码执行器不进 `search_tools`，没勾选就用不到 | **已确认**：spec AC-20 已补「联网搜索和代码执行器需要勾选才会使用」，文案见 §4.2 |
| Q16 | 空窗期读取路径按旧语义（决策 3）：迁移完成前「工具与技能」页里没关过的工具显示为开，输入框工具菜单可能列出全部有权限的工具 | 比「全员为关」更接近升级前；迁移完成后自动切到新语义。spec 没有约束空窗期，视为不推翻 AC |

### 8.3 未核实清单

<details><summary>展开</summary>

- 开放 API 服务账号 operator 下 `get_tool_list(action="visible")` 与 BatchCheck 结果是否一致（§6.2）。
- `awrap_tool_call` 返回 `Command(update=...)` 写 `deferred_tools_loaded` 的写法（决策 18 读取 SKILL.md 后加载依赖）；接力时用 `checkpointer.aget_tuple` 读私有键 `deferred_tools_plan`（决策 17）。两者都要先写探针。
- 日常模式知识库工具 `_build_knowledge_search_tool`（`chat_service.py:709`）是否在工具组层面检查知识库检索的 `visible`。
- `linsight_skill` 行上是否另存依赖工具列表（§5 坑 #36，有则改读该列）。
- BatchCheck 在大规模下的耗时；单租户环境是否每个用户都有 `user_tenant` 行；DM8 是否必须给 `key` 加引号；管理端能否保存出 `tools=[]`。
- `f048_system_resource_bootstrap` 的 `context_version` 含 `update_time`（`api/services/f048_system_resource_bootstrap.py:80-88`），阶段 A 会更新 `update_time`，判断风险低。
- 部门挂载租户是否需要顺手补建内置技能。
- 预置工具显示名来自 DB 还是前端 i18n；升级前停在 HITL 的检查点能否在新图恢复；prompt cache 命中率；MCP 同步构造的实测耗时。
- 手机 App 宿主是否依赖 `searchEnabled`；桌面端「对话」能否站内跳转到 `/capabilities`；现网技能规模；jsdom 里虚拟器的 mock 方式与键盘用例稳定性；服务端是否本地化内置工具组名；`@bisheng/ui` 的 `Tooltip` 是否在键盘聚焦时弹出；128px 控件宽度在 en / ja 下是否够用；删除文件后过期的 eslint 冻结条目是否让 lint 失败。

</details>

---

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-12-17 | 初版：合并存储、升级、运行时、管理端、用户端五份分稿。合稿时统一：工具使用方式接口为 `PATCH`，响应同时带两个标记；技能接口响应补 `default_checked` / `auto_enabled`；执行器字段统一为 `require_personal_switch`，`ToolAssemblyRequest` 用 `channel`；自动启用注入从入口移到 `plan_run_tools` 并删除 `awith_auto_enabled_tools`；`selectable` 改为同时返回未开启的推荐技能；去掉无消费方的 `availability_explicit`；确认用户端技能页数据源为 `/linsight/skill/center` | spec ★1 确认后进入 design |
| 2026-12-17 | 第二版：按 coverage / code 两路审查修订。迁移覆盖已停用的用户、租户和企业技能，根租户补无 active 行的用户，游标统一为 `user.id`；B1 只删用户自选组里迁移开始前写的 `"true"`；迁移标记加 `started_at`、条件更新，锁逐批续期并按 token 释放；新建租户在 `acopy` 前写标记；阶段 A 前 PATCH 返回 15042；迁移未完成时读取路径按旧语义（C8）；「前台」保存写入解析后的有效 `tools`；Deferred 移到 resilience 外层；异常转换拆成始终挂载的 `ToolErrorToMessageMiddleware`；`pinned` 逐项带 `require_personal_switch`；读取 SKILL.md 时加载依赖工具，依赖按 `tool_key` 再按 `name` 匹配；接力沿用首次清单快照，补深度研究三个入口的 `keep_loaded` 对照；开放 API 日常对话接受技能；桌面端保留服务端专用技能过滤；恢复 `availability_explicit`，「默认开启」只在没操作过时显示；新增坑 #53-#59，§8.2 新增 Q11-Q16 | `/sdd-review` 两路审查（coverage、code） |
| 2026-12-17 | 第三版：纳入用户对 §8.2 Q10–Q15 的回答。开放 API 日常对话保持不使用技能，决策 6、§4.4、§6.1、§7.1 AC-46 随之改写，删除改 `chat_service.py:1347` 的落点；20 个工具的加载上限写入 spec AC-50，补 §7.1 追溯行和决策 23 的依据；技能勾选持久化和推荐技能加入持久化勾选确认为新行为；Q10–Q15 标为已确认 | 用户回答 design §8.2；spec 同日修订（AC-20、AC-41、AC-46、AC-47、AC-50、§0「勾选」） |
| 2026-12-17 | 第四版：按实现回写。决策 16 继承子租户写根租户名单在本租户的投影；决策 18 工作台渠道总是挂 Deferred、快照取交集的四个入口、`allowed-tools` 别名；决策 22 删除 `init_linsight_config_tools`、错误文字只透出 `PermissionError`；决策 23 上限的计数范围；§4.4 WS-025 的临时开关方案与新增检查项 WS-038；§6 `usage_mode_editable` 由路由加上。`tool/domain/services/user_availability.py` 的迁移标记读取改为委托 S1 的 `read_marker_phase(_sync)` | 五个分片实现完成后的集成 |
| 2026-12-17 | 第五版：按代码审查修正。§3.3 日常模式的工作区代码执行器沿用 `pinned` 项的 `require_personal_switch`（AC-41）；决策 23 同一步并行调用共用一份计数（AC-50） | F006 代码审查 |
| 2026-12-17 | 决策 3 补充：迁移阶段 A 写入新列之前（租户还没有迁移标记），`plan_run_tools` 从升级前的工作台配置（冻结逻辑 `alegacy_auto_tool_refs`）读取自动启用的工具并直接挂载，不检查个人开关；创建中（非 READY）的 API/MCP 工具组不进入运行清单 | 代码审查 nit：升级后到阶段 A 之间丢失 F005 自动启用的工具；创建中的工具占用 `search_tools` 结果位 |
