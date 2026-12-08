# Design: 模型按指定子租户共享 + 子租户系统模型配置快照

**关联**: [spec.md](./spec.md) · [tasks.md](./tasks.md)
**版本**: v3.1.0
**最后更新**: 2026-12-03（追加价格副本）

---

## 1. 目标与非目标

- **目标**：Root 提供方的共享范围由 Root 逐个指定子租户。子租户的五个系统模型栏目在创建时复制一份 Root 配置，之后只读自己的配置。这样"继承到的模型不能用"和"开关状态与实际授权不一致"两类状态都不再出现，围绕它们建的诊断界面随之删除。
- **非目标**：不改 F025 的共享执行引擎（预留、冻结计划、失败恢复、互斥）；不改运行时的模型准入（仍只认 FGA `shared_with` 和 DSH 可见规则）；不改工作台配置的继承；不按租户拆分每日调用上限。

## 2. 关键约束

- **C3 多租户**：快照和清理都要写其他租户的 `tenant_system_model_config` 行。写入必须在目标子租户的 tenant context 中进行，不能用 `bypass_tenant_filter` 直接写。现有 `current_model_default_tenant` 在 bypass 状态下会拒绝写入。
- **C4 权限**：共享事实只由 permission owner（`ModelSharingProjectionApplication`）写 FGA。本特性只改 `after` 集合怎么算，不新增直写 tuple 的路径。
- **C2 双库**：系统模型快照不新增表和列。价格副本（§2.5）新增一张表 `llm_model_tenant_pricing`，Alembic revision 只做 DDL，类型用项目已有的 `JsonType` / `BigInteger`，在 MySQL 和 DM8 上都要跑通。存量快照和存量价格复制都是运维脚本，不放进 Alembic revision。
- **C8 多节点**：快照和清理都是同步的 HTTP 请求内写库，不依赖本地文件或进程内状态。
- 共享操作的失败恢复（F025 AC-12、AC-13）继续有效：恢复者可以不是原操作者，恢复按冻结的 `after` 收尾。

## 3. 方案对比与选定

### 决策 1：共享清单存在哪里

- **备选**：
  - A. 在 `llm_model_sharing_intent` 加 `mode` 和 `child_ids` 列，记录"想共享给谁"。
  - B. 共享清单就是 FGA 里的 `tenant:{id} shared_with llm_server:{id}`。intent 表只保留 `enabled = bool(after)` 和 `version / plan_id`。
- **选定**：B。
- **原因**：A 会再造一份"期望"和"实际"两套数据，「共享覆盖」要解决的差值问题会原样回来。B 把清单定义成实际授权本身，读表单时直接 `aread`，不存在差值。intent 表的 `version / plan_id` 仍供 F025 的新增模型可见性初始化做版本比对，所以保留。不需要 DDL。
- **何时重新考虑**：如果以后要支持"以后新建的子租户自动加入"这类规则型共享，再引入 A。

### 决策 2：保存清单时 `after` 怎么算

- **选定**：`after = 选中集合 ∪ (before − 当前活跃子租户)`。选中集合中的每个 id 必须是 Root 当前的活跃子租户，或者是当前已共享的子租户，否则拒绝（AC-06）。这项检查在提供方锁内进行。允许"当前已共享"的 id，是因为配置页打开时读到的清单可能含有之后被停用的子租户，原样提交不应失败。
- **原因**：停用的子租户不在可选列表里。如果直接用选中集合当 `after`，每次保存都会把停用租户的授权撤掉（AC-05）。停用时本来就不撤授权（`aupdate_tenant_status` 只写黑名单和吊销 JWT），所以重新启用后不需要任何补授权动作。
- **被否方案**：直接用选中集合当 `after`，会悄悄撤掉停用租户的授权。
- **随之删除**：重新启用时调用的 `areconcile_child`，以及 `aenabled_server_ids`。
- **何时重新考虑**：如果停用租户时改为撤销授权，这条保留规则要改成"重新启用时恢复停用前的清单"。

### 决策 3：命令摘要和失败恢复怎么适配清单

- **现状**：`_recover_previous` 拿 command digest 和 `{"enabled": True/False, "child_id": None}` 的哈希比对，以此反推这次是开还是关，再写 intent。
- **选定**：清单命令的 digest 为 `{"operation", "server_id", "child_ids": sorted}`。恢复时不再反推，直接用冻结计划里的 `prepared.after` 计算 `intent_enabled = bool(prepared.after)`。
- **原因**：清单有无数种取值，没法逐一比对哈希。冻结的 `after` 本身就是这次操作的结果，用它就够了。
- **被否方案**：把清单原文存进计划 metadata 再比对。冻结的 `after` 已经包含同样的信息，再存一份是重复数据。
- **兼容**：旧格式 `enabled=True/False` 的未完成计划同样带冻结的 `after`，恢复走同一条代码，不需要单独的兼容分支。
- **何时重新考虑**：计划不再冻结 `after` 时。

### 决策 4：取消共享后怎么清理子租户配置

- **备选**：
  - A. 在 `_finish_sharing` 的事务里，按 `before − after` 逐个改被移除子租户的配置。
  - B. 新增幂等的整理函数 `prune_unshared_model_defaults(child_id, server_id)`：在子租户 context 下读它的五个栏目，删掉属于该 server、且该 server 当前没有共享给它的模型引用，然后保存。共享操作完成后（事务提交后）调用。每次保存共享时，对所有"活跃且不在 `after` 里"的子租户都调用一遍。
- **选定**：B。
- **原因**：A 把跨租户写配置塞进提供方锁和权限事务，违反 C3 的写入方式，失败后也无法单独重试。B 以实际授权为准，不依赖这次操作的差集，所以：
  - 清理失败时，接口返回错误并提示重新保存；再次保存会重新整理。
  - 恢复者完成别人的半截操作之后，同样会整理一遍。
  - 预览（决策 5）用同一个函数的 dry-run 模式，预览结果和实际执行一致。
- **清理规则**（对应 AC-13）：
  - 单值槽位：直接置空。
  - `assistant_llm.llm_list`：删掉对应项。如果删掉的是 `default` 项，不改其他项的 `default` 标记，空出来让管理员处理，不自动补。
  - `linsight_llm.models`：删掉对应项。`chat_default_model_id`、`linsight_default_model_id` 如果指向被删的模型，置空。
- **写入方式**（实现时修订，2026-12-03）：整理不走 `ModelDefaultApplication.asave`，而是用只删不增的写入 `_write_removal`。它先锁行并核对读到的行没有变，再核对新内容的引用是旧内容引用的子集，然后 `aput` 并调用 `notify_reference_sync`。原因是 `asave` 会校验所有保留下来的模型都可调用：子租户自己的模型如果恰好下线，整理就会失败，被取消共享的模型也就清不掉。只删引用不会引入新的模型，所以不需要这项校验。
- **代价**：每次保存共享都要读 N 个子租户的配置。N 是子租户数，目前在百以内；每个租户只读五行，可以接受。
- **何时重新考虑**：子租户数到上千、保存共享明显变慢时，只对"本次被移除的 + 上次整理失败的"子租户执行整理。

### 决策 5：取消共享影响预览的数据来源

- **选定**：新增 `POST /api/v1/llm/{server_id}/sharing-preview`，请求体 `{shared_child_ids}`，只允许 Root 超管调用，只读。对每个被移除的子租户返回两项：
  1. `cleared_slots`：调用决策 4 函数的 dry-run 模式得到。
  2. `sources`：用 `ReferenceHintRepository().aread(targets)` 取该 server 下所有模型的入站引用，按 `tenant_id` 分组，按 `source_type` 计数。这个仓储本身跨租户读，只返回 source key。名称展开要在目标子租户的 `management_tenant_scope(child)` 下调用 `SourceDisclosureRuntime.adisclose_sources`，因为它只披露 `request_tenant_id` 本租户的 source。
- **原因**：这套引用索引就是删除模型时影响确认用的数据，覆盖范围一致（应用、工作流、助手、知识空间、系统模型设置）。引用索引读超时、或者覆盖还没就绪时，返回 `check_complete=false`，前端提示"影响信息暂不可用"，仍然允许确认（AC-15）。这和删除模型的处理一样。
- **被否方案**：预览只返回系统模型设置中会被清空的项，不查引用索引。这样实现简单，但 admin 看不到应用和工作流会失败，达不到 AC-11。
- **何时重新考虑**：引用索引被替换，或删除模型时的影响确认改用别的数据源时，两边一起改。
- **风险（已核对，2026-12-03）**：Root 超管切换到子租户的 management scope 后，各 source owner 的 `adisclose_sources` 是否都放行。读代码的结论：在 `management_tenant_scope(child)` 下，各 owner 取到的当前租户就是该子租户，这和 Root 超管今天切到子租户视图查看来源名称走的是同一条路径。所以没有写临时探针测试；最终在 T041 的端到端验收中，用真实数据确认名称能显示。如果某一类不放行，这一类只显示计数，不显示名称。

### 决策 6：取消继承

- **选定**：`ModelDefaultRepository._resolve`（`model_default_repository.py:157-173`）对没有本地行、或本地行 value 为空的子租户，直接返回空来源，不再读 Root 行和 `share_default_to_children`。`ResolvedModelDefault.inherited_from_root` 字段保留，值固定为 False，这样不用改所有消费方的签名。`fallback_blocked` 同样固定为 False。
- **原因**：所有运行时读取（`model_default_read.py`）和管理读取都经过这一个 resolver，改这一处就覆盖了全部消费方。
- **被否方案**：在每个消费方各自判断"是否继承"。消费方有几十处，任何一处漏改都会让子租户读到 Root 的配置。
- **何时重新考虑**：如果将来要求某个栏目恢复与 Root 同步，需要新开 feature，不能在这里加开关。
- **不动**：`Tenant.share_default_to_children` 列还被 `source_read_target_repository`、`model_name_resolution_repository`、`resource_share_service` 使用，不能删。
- **同步修改**：旧 DAO 方法 `TenantSystemModelConfigDao.aresolve / resolve`（唯一调用方是 workbench visibility backfill）；`LLMService.set_default_model` 删掉"继承中的 key 跳过"这个分支。

### 决策 7：快照怎么生成

- **选定**：新增 `llm/application/child_model_snapshot.py`，提供 `asnapshot_child_model_defaults(child_id, *, login_user, only_missing=True) -> list[PendingSlot]`。
  1. 在 Root context 下读 Root 五个栏目的配置。
  2. 切换到 `management_tenant_scope(child_id)`，对每个 key 执行：
     - 如果 `only_missing=True` 且子租户已有非空本地行，跳过这个 key。
     - 用决策 4 同一套过滤规则，去掉子租户用不了的引用：属于没共享给它的 server、模型已下线或删除、类型不对。
     - 对仍为空的槽位，按模型 id 升序遍历子租户可用的模型（本租户自有，加上 `aget_shared_server_ids_for_leaf` 下的在线模型），调用 `system_model_autofill.fill_empty_slots`。
     - 调用 `LLMService._save_model_default(key, config, tenant_id=child, login_user=login_user)`。它内部走 `asave` 做校验，然后 commit，再调用 `notify_reference_sync`，建立这个子租户自己的引用索引。
     - 遍历 `SLOTS`，收集 `is_set` 为假的槽位，记为待补充。
  3. 返回 `[{key, slot_ids}]`。
- **原因**：保存复用现有的完整写路径（权限、`require_new_models`、可调用性校验、引用索引），快照不会写进任何手工保存写不进去的值。自动填复用现有的槽位注册表，不另写规则。
- **顺序**：先保留 Root 原配置，再自动填（AC-17）。按模型 id 升序取第一个，这样结果可复现，测试能写死预期。
- **被否方案**：只复制 Root 配置原文，靠运行时过滤掉不能用的模型。这正是今天"尚未共享"提示的来源。
- **何时重新考虑**：如果自动填的选法被产品要求按别的规则（例如价格、厂商偏好）来选，改 `fill_empty_slots` 的遍历顺序。
- **`image_read_model`**：注册表本来就不自动填它。如果 Root 原配置里的值对子租户可用，则保留；否则留空，并列入待补充。

### 决策 8：挂载流程

- **选定**：`POST /departments/{id}/mount-tenant` 请求体新增 `shared_server_ids: list[int] = []`，响应新增 `model_settings_pending`。`mount_child` 的执行顺序：
  1. 创建租户（不变）。
  2. `_on_child_mounted`：对 `shared_server_ids` 中的每个 server 调用现有的 `ModelMountSharingApplication.ashare`。
  3. 调用快照函数。
  4. 同步用户、写审计（不变）。审计 metadata 增加 `shared_server_ids`。
- **必须改的守卫**：`_execute_sharing` 对 `child_id` 命令要求 intent 已开启（`model_sharing.py:300-305`），否则拒绝。在新语义下，挂载时可以选一个当前没共享给任何人的提供方，所以挂载命令要去掉这条守卫。
- **重试**：现有的 `aresume` 只续跑已经有计划行的 provider。如果挂载在第 2 步中途失败，还没开始的 provider 不会留下记录。因此重试请求要再带一次 `shared_server_ids`。`aresume` 先续跑未完成的计划，再对"选中但还没共享给它"的 server 调用 `ashare`（`ashare` 对已共享的 server 是幂等的），然后调用快照函数，且只补没有本地行的 key（AC-19）。
- **前端**：挂载弹窗新增提供方多选。前端把整个表单留在弹窗里，重试时原样提交。
- **被否方案**：把所选 server 存进挂载事实（`MountedModelShare`）供 `aresume` 使用。这会改变已有 digest 的结构，旧的未完成挂载就无法续跑。
- **何时重新考虑**：如果挂载改成异步任务，选中的 server 需要持久化，届时再存。

### 决策 9：存量迁移

- **选定**：新增脚本 `src/backend/scripts/snapshot_child_model_defaults.py`。
  - 默认只预览，`--apply` 才写入。必须提供 `--operator-user-id`（一个 Root 超管），因为写路径要校验操作者身份。
  - 遍历未归档的子租户（活跃和停用都处理），对每个租户调用快照函数（`only_missing=True`），输出每个租户的待补充清单。
- **上线顺序**：执行 alembic → 运行脚本 `--apply` → 启动新版服务。这样不会出现"新代码已经不读 Root，而子租户还没有自己的行"的空档。脚本由新版镜像运行，读写都不依赖旧代码。
- **为什么包括停用租户**：停用租户同样不再读 Root，重新启用时也没有任何入口会补快照。只处理活跃租户的话，它启用后五个栏目全部为空。价格步骤（决策 14）用同一个租户范围。
- **为什么不用 Alembic**：这是逐行读后写的数据迁移，按 `src/backend/AGENTS.md` 的规定只能用运维脚本。
- **被否方案**：resolver 保留 Root 回落一个版本作为过渡。这样两种语义会并存，页面提示也得保留，用户明确要去掉。
- **何时重新考虑**：如果客户环境不能在启动服务前运行脚本，改为在 API 启动钩子里单次执行，并加分布式锁防止多节点重复执行（C8）。

### 决策 10：价格副本存在哪里（§2.5）

- **现状**：价格只存在模型行的 `llm_model.config["pricing"]`。Root 共享的模型只有 Root 这一行，所以子租户读到的就是 Root 的价格，`save_model_pricing` 对子租户直接抛 `LLMModelSharedReadonlyError`。
- **备选**：
  - A. 沿用图片能力的做法，在全局 `config` 表按 `llm_price:{tenant}:{model}` 存键值。
  - B. 在 `dsh_model_visibility`（每个租户每个模型一行）加 `pricing` 列。
  - C. 新表 `llm_model_tenant_pricing`：`tenant_id`、`model_id`、`pricing`（JSON，结构同 `ModelPricing`）、`updated_by`、`create_time`、`update_time`，唯一键 `(tenant_id, model_id)`。
- **选定**：C。
- **原因**：A 不需要 DDL，但键值表没有租户列，C3 的自动过滤管不到；按租户列出价格也只能用 `LIKE` 前缀查询。B 让价格依赖 DSH 的可见范围行，而可见范围行可以被管理员删改，价格的生命周期也会跟着变。C 有 `tenant_id` 列，子租户上下文里的读取由 C3 自动过滤；它和价格的现有结构一致，只多了租户维度。
- **适用范围**：只存「Root 的模型 × 子租户」。Root 自己的价格和子租户自有模型的价格仍然存在 `llm_model.config["pricing"]`，写路径不变。
- **代价**：需要一个 DDL revision（C2）；模型删除后副本留成孤儿行（见 §5 坑 8）。

### 决策 11：什么时候复制价格

- **选定**：在 F025 已有的「新接收方初始化」位置同时复制价格。现在凡是子租户新拿到 Root 的 LLM 模型，都会在提供方锁住的同一个事务里调用 `initialize_shared_model_visibility(child_ids, model_ids)`，它只给缺失的行补默认可见范围。新增 `initialize_shared_model_pricing(session, child_ids, model_ids, actor_user_id)`，规则相同：
  1. 在同一个 session 里读 Root 模型行的 `config["pricing"]`。
  2. 对每个 `(child, model)`，已有副本就跳过（AC-24、AC-28）。
  3. Root 价格缺失或损坏时不写副本，交给 AC-29 处理。
  4. 否则把 Root 价格原样写成副本，`revision` 沿用 Root 当时的值。revision 只在同一行内比较，所以沿用不会和 Root 的后续修改混淆。
- 把这两个调用合成 `model_sharing_lifecycle.initialize_shared_models(...)`，替换现有的全部调用点，保证以后新增的初始化路径不会只做一半：
  - `ModelSharingApplication._finish_sharing`（清单新增子租户，包括挂载时勾选，AC-24）；
  - `initialize_sharing_update`（Root 带共享清单保存提供方，且同时新增模型，AC-25）；
  - `initialize_added_provider_models`（Root 在已共享的提供方下新增模型，AC-25）；
  - `model_deletion` 受保护更新路径，它冻结的初始化收据也在 `_finish_sharing` 里消费。
- **为什么不在读价格时懒复制**：懒复制等于「没有副本就读 Root」，这正是 AC-27 要去掉的同步语义。
- **取消共享**：不删副本（AC-28），F005 的整理函数 `aprune_unshared_model_defaults` 不碰价格。
- **代价**：写副本是跨租户写（Root 请求写子租户行）。做法和 `SharedModelVisibilityRepository` 一样：在 Root 的提供方事务里用 `bypass_tenant_filter`，并显式写入 `tenant_id`。

### 决策 12：读价格统一走一个函数

- **选定**：新增 `llm/domain/pricing/tenant_pricing.py`，提供 `aread_effective_pricing(model, tenant_id) -> dict | None`：
  - `model.tenant_id == tenant_id`（自有模型，或 Root 读 Root）时，返回 `model.config["pricing"]`；
  - 否则（子租户读 Root 共享的模型）返回副本表中 `(tenant_id, model.id)` 的 `pricing`，没有就返回 `None`。不回退到 Root（AC-27、AC-29）。
- `tenant_id` 取当前请求的 `get_current_tenant_id()`，也就是发起调用的用户所在租户。下面这些读取 `config["pricing"]` 的地方全部改用它：

| 位置 | 用途 |
|---|---|
| `LLMService.read_model_pricing`（`ModelPricingRepository.read`） | 日常模式和深度研究开始时冻结价格 |
| `dsh/domain/services/model.py` 的 `billing_snapshot` | DSH 对话调用冻结价格 |
| `dsh/domain/services/model.py` 的 `pricing_hint` | 工作台模型列表的积分倍率 |
| `pricing.read_hint_context`、`save_credit_settings` | 基准模型价格 |
| `pricing.admin_model_pricing` | 管理端价格表 |

- `ModelPricingRepository.read` 现在只按模型 id 读，改为接收租户参数，并按上面的规则分流。计费仍然每次直读数据库，不经过 60 秒的 `LLM_CACHE`（F016 决策 15 不变）。

### 决策 13：子租户编辑价格

- **选定**：`PUT /api/v1/llm/models/{id}/pricing` 不改路径，也不改请求体。`save_model_pricing` 按模型的归属分流：
  - Root 的模型、当前不是 Root：确认该模型的提供方在 `aget_shared_server_ids_for_leaf(tenant)` 里，否则抛 `LLMModelNotAccessibleError`。然后读副本行：有行时再用 `SELECT … FOR UPDATE` 加锁；没有行时直接插入，不加锁（见 §5 坑 9）。用现有的 `resolve_model_pricing(server_type, model_name, incoming, existing=副本)` 计算新价格，`revision` 比对和来源判定（CATALOG / MANUAL / DEFAULT）都沿用原逻辑。
  - 其他情况走原来的 `asave_model_pricing`。
- 去掉子租户对 Root 模型的 `LLMModelSharedReadonlyError` 分支。`admin_model_pricing` 对能看到的行一律返回 `can_edit=true`。前端的 `PriceSummaryCell` 已经按 `can_edit` 显示「编辑价格」，不需要改；「Root 共享价格 · 只读」只在 `can_edit=false` 时出现，以后实际不会出现。
- 两个管理员同时首次编辑同一个缺失副本时，后插入的一方撞唯一键，返回 `ModelPricingConflictError`，前端已有「价格已被修改，请刷新」的处理。

### 决策 14：存量价格复制

- **选定**：在 `scripts/snapshot_child_model_defaults.py` 里增加价格这一步。不新开脚本，上线步骤仍然只有一条命令。
  - 对每个子租户（包括停用的），读取它当前被共享的 Root 提供方下的 LLM 模型，给没有副本的模型复制 Root 价格。
  - Root 价格缺失的模型单独列出（AC-30）。
  - 预览和 `--apply` 的语义、幂等性和脚本原有部分一致。
- 已经跑过旧版脚本的环境（如 test 116），部署新版后再跑一次 `--apply`：设置项部分会复制 0 项，价格部分做首次复制。

## 4. 系统现状（改动后）

### 4.1 数据流

- **保存共享**：`PUT /api/v1/llm`（带 `shared_child_ids`）→ `LLMService.update_llm_server` 先保存提供方字段和模型，再调用 `LLMDao.aupdate_server_share` → `_ashare_with_children` → `ModelSharingApplication.aset_shared_children`。先保存字段的原因：整理失败时接口返回错误，但其余修改已经保存，重新保存只需补做共享和整理。后续步骤：
  1. 预留计划，读取 `before`。
  2. 计算 `after`（决策 2），然后 `aprepare`、`aexecute`、`_finish_sharing`（intent 写 `enabled = bool(after)`）。
  3. 计划完成后，对活跃且不在 `after` 里的子租户调用 `prune_unshared_model_defaults`。

  走受保护更新路径时（同时删了模型），`model_deletion._prepare_sharing` 用同一个函数计算 `after`，收尾后同样调用整理。
- **预览**：`POST /api/v1/llm/{id}/sharing-preview` → 计算被移除的子租户 → 对每个子租户执行 dry-run 整理 + 引用计数 + 名称披露。
- **挂载**：见决策 8。
- **价格**：新接收方初始化（决策 11）写入副本；计费、倍率和价格表经 `aread_effective_pricing` 读取（决策 12）；子租户编辑写副本（决策 13）。
- **运行时读默认模型**：`ModelDefaultReadRuntime` → `ModelDefaultRepository.aresolve`。只读本租户自己的行。

### 4.2 对外契约变化

| 契约 | 变化 |
|---|---|
| `POST/PUT /api/v1/llm` 请求 | 新增 `shared_child_ids: list[int] \| null`；`share_to_children` 保留：只传 bool 时，`true` 等于当时全部活跃子租户，`false` 等于空清单（AC-09） |
| `GET /api/v1/llm/info` 响应 | 新增 `shared_child_ids`、`sharing_pending_plan`（原 `sharing-status` 里的 `active_plan`）；`share_to_children = bool(shared_child_ids)` |
| `POST /api/v1/llm/{id}/sharing-preview` | 新增，见决策 5 |
| `GET /api/v1/llm/{id}/sharing-status` | 删除接口。`ModelSharingStatusService` 保留，只给 `scripts/repair_model_sharing.py`（v3.1.0-beta1 升级步骤）使用；脚本说明里写明只能在管理员保存共享清单之前运行 |
| `POST /api/v1/llm/settings/defaults/{key}/inheritance` | 删除 |
| `GET /api/v1/llm/system-settings` | 删除 `include_impact` 参数和 `inheritance_impact` 字段；`inherited_from_root`、`fallback_blocked` 固定为 false |
| 五个系统模型 GET 的 envelope | 字段不变，`inherited_from_root` 恒为 false |
| `GET /api/v1/llm?root_only=true` | 新增，仅全局超管：列出全部 Root 提供方（挂载弹窗的提供方选择）。`only_shared` 不变 |
| `POST /api/v1/departments/{id}/mount-tenant` | 请求新增 `shared_server_ids`，响应新增 `model_settings_pending: [{key, slots}]` |
| `PUT /api/v1/llm/models/{id}/pricing` | 路径和请求体不变；子租户对 Root 共享模型不再返回「只读」错误，而是写本租户的价格副本 |
| `GET /api/v1/dsh/admin/model-pricing`（DSH 价格表，`admin_model_pricing`） | 字段不变；子租户中 Root 共享模型的 `pricing` 取副本，`can_edit` 为 true |

### 4.3 模块职责

| 模块 | 职责 | 不做什么 |
|---|---|---|
| `llm/application/model_sharing.py` | 计算清单命令的 `after`、digest，恢复，完成后触发整理 | 不直接写其他租户的配置 |
| `llm/application/child_model_snapshot.py`（新） | 快照、整理（含 dry-run）、子租户可用模型集合 | 不写 FGA |
| `llm/application/model_sharing_preview.py`（新） | 预览：整理 dry-run + 引用计数 + 名称披露 | 不写任何数据 |
| `llm/domain/pricing/tenant_pricing.py`（新） | 价格副本的初始化、读取分流、子租户写入 | 不改 Root 和自有模型的价格存储 |
| `tenant/domain/services/tenant_mount_service.py` | 挂载时按所选 server 共享，然后快照 | 不再查询"全部开启的提供方" |

## 5. 已知坑 / 反直觉事实

| # | 事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 1 | `_execute_sharing` 的 `child_id` 分支要求 intent 已开启，否则抛 `KnowledgeOperationPlanChangedError` | 挂载时选中一个当前未共享的提供方，挂载直接失败 | 决策 8：挂载命令去掉该守卫 |
| 2 | `ReferenceHintRepository.aread` 跨租户读取，但 `adisclose_sources` 只披露 `request_tenant_id` 本租户的 source | 预览拿得到计数，名称全部是 None | 决策 5：按子租户切换 management scope 后再披露 |
| 3 | `current_model_default_tenant` 在 `bypass_tenant_filter` 下拒绝写入 | 用 bypass 批量写子租户配置会直接报错 | 快照和整理都在 `management_tenant_scope(child)` 中逐租户写 |
| 4 | 停用租户时不撤销 `shared_with` | 以为要在重新启用时补授权，结果重复授权或误撤 | 决策 2：保存时保留停用租户的授权；删除 `areconcile_child` |
| 5 | `aresume` 只认已有计划行的 provider | 挂载重试会漏掉还没开始共享的 provider | 决策 8：重试时重新提交 `shared_server_ids` |
| 6 | 已有本地行但 `value` 为 NULL 的子租户，过去会继承 Root | 升级后这类租户突然变成空配置 | 迁移脚本把"value 为空"也当作没有本地行，同样做快照 |
| 7 | 计费读价格有多处入口，有的读 `model.config` 字典，有的经 `read_model_pricing` 直读数据库 | 只改一处，子租户的对话按 Root 价格扣积分，价格表却显示副本价格 | 决策 12 的表列出全部入口；测试用 grep 守住 `config["pricing"]` 的读取点 |
| 8 | 删除模型不清理价格副本 | 以为孤儿行会被新模型复用 | 模型 id 自增不复用，孤儿行不会被读到；不额外清理 |
| 9 | MySQL 对不存在的唯一键执行 `SELECT … FOR UPDATE` 会加间隙锁，两个事务随后都插入时互相等待，结果是死锁（1213），不是唯一键冲突 | 两个管理员同时首次编辑同一个副本，一方收到 500，而不是"价格已被修改" | `asave_tenant_model_pricing` 只对已有的行加锁；没有行时直接插入，由唯一键决出先后 |
| 10 | 共享先写 FGA，再在另一个事务里初始化可见范围和价格副本（沿用 F025 的顺序） | 收尾事务失败后，子租户已经能调用模型，但没有价格副本，这段时间按免费计费 | 下一次写这个提供方时恢复者补齐；升级脚本的价格步骤也会补缺失的副本。没有定时补偿 |
| 11 | 提供方详情接口返回模型的 `config`，其中带 Root 的价格 | 子租户在详情页看到 Root 价格，和价格表的副本不一致 | `get_one_llm` 对子租户把 `config.pricing` 换成它的副本，没有副本时去掉 |

## 6. 对外契约与依赖

### 6.1 Outgoing

见 §4.2。平台前端是唯一调用方。所有改动接口都不在 `/api/v2` 开放 API 范围内。

### 6.2 Incoming

| 依赖 | 风险 |
|---|---|
| F025 共享执行引擎（预留、冻结计划、恢复） | 改 digest 时，旧格式的未完成计划也要能恢复（决策 3 兼容段） |
| F118 引用索引与 `notify_reference_sync` | 快照写完不调用它，子租户的配置就没有索引；之后删除模型时，影响确认会漏掉这些引用 |
| `system_model_autofill.SLOTS` | 新增系统模型槽位时，快照和待补充清单会自动覆盖到；忘了登记的槽位不会被自动填 |
| `management_tenant_scope`（F004） | 预览的名称披露、快照和整理都依赖它把 Root 超管的请求切到子租户 |

## 7. 测试与可观测

- **后端**：使用 native SQLite 和隔离 HTTP 的现有测试模式（`test/llm/`、`test/tenant/`、`test/knowledge_unification/`）。
  - 改写 F025 中与继承相关的测试，清单见 plan 第 5 节，删除恢复继承相关用例。
  - 新增：清单的增减、停用租户保留授权、非法 id 被拒、清单 digest 的恢复、旧 bool 计划的恢复、整理覆盖五个栏目的各种形态、dry-run 与实际执行结果一致、快照三步规则与待补充清单、重试不覆盖已写入的栏目、迁移脚本预览不写入与 `--apply` 幂等。
- **价格（§2.5）**：初始化只补缺失、Root 缺价不写副本；读取分流（自有模型、Root 读 Root、子租户读副本、无副本返回 None 且不回退）；子租户编辑的 revision 冲突、未共享模型被拒、首次插入的并发冲突；取消共享保留副本、重新共享不覆盖；计费冻结价格和积分倍率在子租户中用副本；脚本的价格步骤在预览时不写入、`--apply` 幂等。
- **前端**：vitest 覆盖 `SharedTenantsField`、`SharingImpactDialog`、`MountTenantDialog`。
- **真实环境**：114 部署分支后，用非 admin 的子租户管理员账号按 plan 中的端到端 1–5 步验证。另外在 DM8 环境上跑一次迁移脚本（C2）。
- **日志**：整理失败时 `logger.exception`，记录 `server_id / child_id`；快照的待补充清单写进挂载审计的 metadata。

## 8. 后续改进 / 不打算做的事

- Root 新共享一个提供方给已有子租户时，不自动补该子租户的空槽位（用户 2026-12-03 选择"只清空不补位"，补位只发生在创建时）。如果以后要补，复用快照函数，传 `only_missing=False` 并限定槽位。
- 工作台配置继承：另起 feature。

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-12-03 | 初版 | spec 确认 |
| 2026-12-03 | 决策 2 允许选中集合包含当前已共享的停用子租户；`GET /api/v1/llm` 新增 `root_only`，供挂载弹窗列出全部 Root 提供方 | 前端回显清单时会带回停用租户的 id；挂载弹窗原来用的 `only_shared` 只列已共享的提供方 |
| 2026-12-03 | 追加决策 10–14（共享模型的价格副本）；C2 允许新增 `llm_model_tenant_pricing` 表 | 追加需求 spec §2.5（AC-24–AC-30） |
| 2026-12-04 | 决策 9 的存量快照改为覆盖停用租户；决策 11 的 revision 写法改为沿用 Root 的值；§4.1 写明保存顺序和真实调用链；坑 9–11 | `/sdd-code-review` 发现：停用租户升级后配置为空、首次编辑并发会死锁、整理失败会丢失提供方的其他修改、详情页显示 Root 价格 |
| 2026-12-03 | 决策 4 改为只删不增的写入；决策 5 的披露风险改为读代码核对；§4.2 补充 `ModelSharingStatusService` 的保留范围 | 实现中发现 `asave` 会被下线模型拦住；`ModelSharingStatusService` 仍被 beta1 升级修复脚本使用 |
