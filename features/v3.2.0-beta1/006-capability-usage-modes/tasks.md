# Tasks: 工具与技能的使用方式与按需加载

**关联规格**: [spec.md](./spec.md)
**版本**: v3.2.0-beta1

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-17 用户确认（★1） |
| design.md | 🔲 草稿 | 2026-12-17 第三版（§8.2 Q10–Q15 已确认）；接手时的第一入口 |
| tasks.md | 🔲 草稿 | 拆解完成，待确认 |
| 实现 | 🔲 未开始 | 0 / 48 完成。偏差处理见 design.md 顶部调整原则 + `docs/SDD-Guide.md` §3-§4 |

---

## 自检影响

> 判断方法见 `docs/SDD-Guide.md` §1.2。检查项的修改和功能代码同一次提交（T216）。

- **受影响的验收用例和检查项**：E2E-047、E2E-053、WS-025、WS-015、WS-018、WS-036、KB-002、APP-002（逐条要改什么见 design §4.4「自检与验收清单」）。
- **新增的检查项**：WS 域「工具与技能升级迁移已完成」（必备，tier=probe，编号由 QA 分配）：`tenant` 表全部租户都有迁移标记且 `phase="done"`。

---

## 开发模式

**分片**：任务分成 5 个文件互不重叠的分片，每片可以在独立 worktree 里由一个 agent 实现。分片之间只通过 design §6.1 的契约和下面标出的跨片依赖衔接。一个文件只属于一个分片；需要别的分片改的文件，写成跨片依赖，不直接改。

| 分片 | 范围 | 任务 |
|---|---|---|
| S1 | 后端存储、迁移、脚本、新装默认值、`workstation_service.py` 全部改动 | T101–T111 |
| S2 | 已开启判定、投影接口、使用方式接口、执行器豁免、开放 API、桌面端「工作」、自检 | T201–T216 |
| S3 | 运行时：`plan_run_tools`、`search_tools`、两个中间件、日常与深度研究接线 | T301–T308 |
| S4 | platform 管理端 | T401–T405 |
| S5 | client 用户端 | T501–T507 |

**Wave**：Wave 1 = T101–T103、T201、T301、T401、T501（无依赖，可并行）；其余按每个任务的 `依赖:` 推进。

**后端 Test-First**：每个实现任务前有测试任务（或同任务内先写测试）。后端测试目录和命令见 `src/backend/AGENTS.md`；`ruff format` 只对改动的文件运行。中间件、DM8 或 E2E 未执行时，在任务里注明未验证项和原因。

**并发注意**：共享工作树里禁止仓库级 git 写（`git stash`、`git checkout .`、`git reset --hard`、`git clean`、无路径的 `git restore`），给每个子 agent 的说明里都写上这一条。

**设计论证**指向 design §X，不在这里复制。

---

## Tasks

### S1 后端存储、迁移与脚本

- [ ] **T101**: 工具组使用方式两列与 Alembic revision
  **文件**: `src/backend/bisheng/tool/domain/models/gpts_tools.py`（`GptsToolsTypeBase`，:92-136），`src/backend/bisheng/core/database/alembic/versions/v3_2_0b1_tool_type_usage_mode.py`（新），`src/backend/bisheng/database/data/t_gpts_tools_type.json`
  **逻辑**: 加 `default_checked`、`auto_enabled`（Integer NOT NULL，server_default 0，不加 CHECK）；revision `v320b1_tool_type_usage_mode`，`down_revision` 用实现时 `uv run alembic heads` 的唯一 head（今天是 `f006_merge_main_privacy_heads`），`column_exists` 守护，模板 `v3_2_0b1_skill_recommended.py`；种子 id 6 加 `auto_enabled: 1`，id 16 加 `default_checked: 1`。先读 `core/database/alembic/AGENTS.md`。design 决策 1、§5 坑 #9。
  **测试**: `test/database/test_alembic_single_head.py` 通过；新增 revision 单测：连跑两次 upgrade 不报错，downgrade 删除两列。
  **覆盖 AC**: AC-01、AC-08
  **依赖**: 无

- [ ] **T102**: 错误码 15041、15042 与三语文案
  **文件**: `src/backend/bisheng/common/errcode/tool.py`，`src/frontend/packages/locales/src/api_errors/*.json`
  **逻辑**: `ToolUsageModeReadOnlyError`（15041）、`ToolUsageModeMigratingError`（15042，「升级迁移进行中，请稍后再试」）。实现前按 C5 的命令复核编号。design §2 C5、决策 2。
  **测试**: 错误码唯一性测试通过；三语文案齐全（`pnpm check-i18n`）。
  **覆盖 AC**: AC-04、AC-14
  **依赖**: 无

- [ ] **T103**: 个人开关仓储与使用方式写入仓储（测试先行）
  **文件**: `src/backend/bisheng/tool/domain/repositories/user_availability.py`，`src/backend/bisheng/tool/domain/repositories/tool_usage_mode.py`（新），`src/backend/test/tool/test_user_tool_availability.py`，`src/backend/test/tool/test_tool_usage_mode_repository.py`（新）
  **逻辑**: `explicit_states(_sync)(user_id) -> dict[int, bool]` 替换 `disabled_ids`，一次查询；迁移用 `existing_keys`、`ainsert_missing`（唯一键冲突忽略）、`adelete_true_where(...)`（按 key 前缀 `user-tool-availability:{T}:` 加 id 批量删，支持 `update_time < started_at`、`user_id ≤ ceiling` 条件）；`tool_usage_mode.py` 在当前租户上下文里用 `apply_strict_tenant_filter` 行锁写两列并保证互斥。design 决策 2、3、10，§5 坑 #21。
  **测试**: 10 个工具时 `explicit_states_sync` 只查 1 次；删除条件逐项生效；bypass 下 `prefix()` 抛 `PermissionError`。
  **覆盖 AC**: AC-11、AC-14、AC-16、AC-17
  **依赖**: 无

- [ ] **T104**: 技能模型的互斥写入与清零
  **文件**: `src/backend/bisheng/linsight/domain/models/linsight_skill.py`（`update_switches` :290-353），`src/backend/test/linsight/test_skill_auto_enabled.py`
  **逻辑**: `update_switches` 增加 `default_checked` 参数并强制互斥；停用或个人技能抛 `SkillValidationError`；设为自动启用时清除推荐；新增 `aclear_default_checked_for_tenant(session)` 返回清零前为 1 的 id。design 决策 2、13。
  **测试**: 互斥、停用拒绝、推荐清除、清零返回 id。
  **覆盖 AC**: AC-02、AC-05、AC-06、AC-12
  **依赖**: 无

- [ ] **T105**: 迁移模块测试（golden 与规则）
  **文件**: `src/backend/test/workstation/test_capability_usage_mode_backfill.py`（新）
  **逻辑**: 先用 `cb79c2eb0c` 的 `parse_config` / `_abuild_default_daily_config` 生成 golden 输出，再断言冻结副本一致；四种存量状态（①–④）、FX-NULL 两个 `webSearch` 变体、继承子租户、子租户自有配置、共享组跳过；决策 13 全部规则（含停用用户、无 active 行的根租户用户、停用企业技能、默认勾选组里 `"true"` 保留）；`started_at` 之后写的记录不删；`done` 时零写入；中断续跑；锁过期时两个执行者重叠，标记不倒退；新建租户（`create_time ≥` 任务开始）被跳过。design 决策 9–13、§4.1.2 对照表。
  **测试**: 本任务即测试；T106 实现前为红。
  **覆盖 AC**: AC-09–AC-14
  **依赖**: T103、T104

- [ ] **T106**: 迁移模块实现
  **文件**: `src/backend/bisheng/workstation/domain/services/capability_usage_mode_backfill.py`（新）
  **逻辑**: 冻结旧逻辑 `_legacy_effective_tools`；`plan_tenant`（只读预览）；`apply_tenant` 的阶段 A / B1 / B2；迁移标记（含 `started_at`，条件更新只前进）；每租户 Redis 锁（逐批校验 token 后续期，`finally` 按 token 删除）；租户排序（根租户先，全部租户不看 `status`，跳过 `create_time ≥` 任务开始且无标记的租户）；用户枚举（`user.id` 游标，根租户含无 active 行的用户，子租户 `join_time ≤ started_at`，不按 `user.delete` 过滤）；B2 事务外做 BatchCheck，短事务写入；`mark_tenant_usage_modes_fresh`、`FRESH_TOOL_GROUP_MODES`；`read_marker_phase(tenant_id)`（供 S2 的旧语义读取用，进程内缓存 `done`）。design 决策 9–13、15。
  **测试**: T105 全部通过；`src/backend/scripts/AGENTS.md` §10 的规模测试：N 与 2N 用户下 SQL 条数和 BatchCheck 次数，第二次运行 SQL 条数为常数。
  **覆盖 AC**: AC-09–AC-14
  **依赖**: T101、T103、T104、T105

- [ ] **T107**: 启动后台任务、运维脚本与脚本说明
  **文件**: `src/backend/bisheng/main.py`（:223 之后、:227 之前），`src/backend/scripts/backfill_capability_usage_modes.py`（新），`src/backend/scripts/README.md`
  **逻辑**: lifespan 在 `seed_builtin_skills()` 之后启动后台任务，先等 `init_default_data` 消失（上限 10 分钟），shutdown 时取消；日志前缀 `capability usage modes backfill`。脚本默认预览，`--apply`、`--tenant-id`、`--verify`，退出码 0 / 2 / 3；先读 `src/backend/scripts/AGENTS.md`。design 决策 9。
  **测试**: 脚本 dry-run 与 `--verify` 的单测；启动任务被取消时释放锁。
  **覆盖 AC**: AC-09、AC-14
  **依赖**: T106

- [ ] **T108**: 新装默认值与新建租户标记
  **文件**: `src/backend/bisheng/common/init_data.py`（:135-152），`src/backend/bisheng/linsight/domain/services/builtin_skill_seeder.py`（:122-135、:179），`src/backend/bisheng/linsight/builtin_skills/html-report/SKILL.md`（:13），`src/backend/bisheng/tenant/domain/services/tenant_service.py`（:182 之前），`src/backend/bisheng/tenant/domain/services/tenant_mount_service.py`（:267 之前），`src/backend/test/linsight/test_builtin_skill_seeder.py`、`test_pptx_pptd_skill.py`、`test_skill_api.py`
  **逻辑**: `seeded_preset_tool_types` 分支写根租户标记；`_seed_one` 固定 `default_checked=True`，删除 `_default_checked_of`、`DEFAULT_CHECKED_META_KEY` 和 SKILL.md 的 `default-checked`；两处建租户在 `acopy` **之前**调 `mark_tenant_usage_modes_fresh`。design 决策 12、14。
  **测试**: 新装断言默认值；一条测试枚举 `acopy_root_builtin_tools_to_tenant` 的全部调用方（design 决策 12「何时该重新考虑」）。
  **覆盖 AC**: AC-08
  **依赖**: T101、T106

- [ ] **T109**: `workstation_service.py` 的全部改动
  **文件**: `src/backend/bisheng/workstation/domain/services/workstation_service.py`，`src/backend/test/workstation/test_tool_auto_enabled.py`
  **逻辑**:
  - `acopy_root_builtin_tools_to_tenant`（:1126-1265）只对本次新建的分类套用 `FRESH_TOOL_GROUP_MODES`（决策 15）；
  - `update_daily_chat_config`（:978-987）保留已存 `tools`，没有本租户行时写入解析后的有效值（继承子租户写根租户原始 `tools` 和 `webSearch`，状态 ① 写冻结默认名单）（决策 16）；
  - 删除 `awith_auto_enabled_tools`、`(a)auto_enabled_tool_ids`（:608-697）（决策 5）；
  - `get_open_api_daily_config`（:959-974）白名单改为调用方有 `visible` 的全部工具组，去掉专用入口工具，每组带 `usage_mode`，`children` 为全部未删除工具（决策 6）。
  **测试**: `test_tool_auto_enabled.py` 按新来源重写；继承子租户、状态 ① 租户保存一次后 `plan_tenant` 结果不变；开放 API 白名单含个人开关为关的组。
  **覆盖 AC**: AC-07、AC-08、AC-13、AC-48
  **依赖**: T106；跨片：T203（`chat.py:119`、`ws/_common.py:124` 的调用删除）与本任务同一批合入

- [ ] **T110**: S1 集成测试
  **文件**: `src/backend/test/workstation/test_capability_usage_mode_backfill_integration.py`（新）
  **逻辑**: API + MySQL：`alembic upgrade head` 连跑两次；完整迁移一个造好四种状态的库；`--verify` 退出码；DM8 交中央回归，未执行时在任务里注明。
  **测试**: 本任务即测试。
  **覆盖 AC**: AC-09–AC-14
  **依赖**: T107、T108、T109

- [ ] **T111**: 升级说明与部署清单的迁移项
  **文件**: `features/v3.2.0-beta1/006-capability-usage-modes/upgrade.md`（按实现回写）
  **逻辑**: 用 T110 的实测耗时替换「每个租户通常几分钟」；确认退出码、日志前缀、SQL 与实现一致。
  **测试**: 116 迁移演练（design §7.3）：恢复升级前备份，按 upgrade.md 取基线、预览、`--apply`、`--verify`，抽样比对。
  **覆盖 AC**: AC-15
  **依赖**: T110

### S2 已开启判定、接口、开放 API 与桌面端

- [ ] **T201**: 已开启判定（测试先行）
  **文件**: `src/backend/bisheng/tool/domain/services/user_availability.py`，`src/backend/bisheng/linsight/domain/services/user_skills.py`（:30-66），`src/backend/test/tool/test_is_opened.py`（新）
  **逻辑**: `UsageMode`、`usage_mode_of`、`is_opened(mode, explicit)`、`opened_ids`、`ensure_opened(_sync)`；本租户迁移标记不是 `done` 时按旧语义（`explicit is not False`）；删除对 `WorkStationService` 的依赖（:27-37）；`records(honor_switch=True)`，个人技能没有记录时为开。design 决策 3。
  **测试**: `is_opened` 9 格表驱动；标记未完成时旧语义；AC-23 / AC-24 的切换序列。
  **覆盖 AC**: AC-16、AC-17、AC-23、AC-24、AC-26、AC-44
  **依赖**: 无（`read_marker_phase` 先用桩，T106 合入后替换）；跨片：T106

- [ ] **T202**: 执行器的个人开关豁免
  **文件**: `src/backend/bisheng/tool/domain/services/executor.py`（:86-175、:343-446、:606-701），`src/backend/bisheng/linsight/domain/services/workbench_impl.py`（:2565），`src/backend/test/tool/test_tool_executor_availability.py`
  **逻辑**: `require_personal_switch: bool = True` 只控制 `:355`、`:418-423`、`:645`、`:701` 四处个人开关检查，外层 `uses_account_availability` 分支和 `_require_current_use` 不变；参数显式声明，不进 `**kwargs`；`pre_checked`；`_current_image_tool` 一并返回 group；深度研究代码执行器传 False。design 决策 4、§5 坑 #3、#5。
  **测试**: `require_personal_switch=False` 时个人开关为 `"false"` 仍可调用、撤销权限后下一次调用被拒；预置工具构造函数收不到新参数；N+1 消除。
  **覆盖 AC**: AC-35、AC-39、AC-41、AC-45、AC-46
  **依赖**: T201

- [ ] **T203**: 删除入口注入
  **文件**: `src/backend/bisheng/workstation/api/endpoints/chat.py`（:119），`src/backend/bisheng/selfcheck/domain/checks/ws/_common.py`（:124）
  **逻辑**: 删除 `awith_auto_enabled_tools` 调用，自动启用项改由 `plan_run_tools` 补入。design 决策 5。
  **测试**: 自检 `send_message` 仍带上自动启用工具（依赖 T303）。
  **覆盖 AC**: AC-34、AC-47
  **依赖**: 跨片：T109（同批合入）、T303

- [ ] **T204**: 工具组使用方式接口
  **文件**: `src/backend/bisheng/tool/domain/services/tool.py`，`src/backend/bisheng/tool/api/tool.py`，`src/backend/test/tool/test_tool_usage_mode_api.py`（新）
  **逻辑**: `PATCH /api/v1/tool/{tool_type_id}/usage-mode`（租户管理员、行属于当前租户、拒绝专用入口工具、阶段 A 未完成返回 15042、写审计）；`add_tools`（:270）构造前清零两列；`get_tool_list` 每行填 `usage_mode`、`usage_mode_editable`。design 决策 2、§5 坑 #1、#7。
  **测试**: 非管理员 403；非本租户行 15041；`POST /tool` 带 `auto_enabled=1` 读回 0；根租户只放行全局超管；迁移中 15042。
  **覆盖 AC**: AC-01、AC-03、AC-04、AC-14
  **依赖**: T101、T102、T103；跨片：T106（`read_marker_phase`）

- [ ] **T205**: 技能使用方式接口与 `selectable`
  **文件**: `src/backend/bisheng/linsight/domain/services/skill_service.py`（:165-179、:384-389），`src/backend/bisheng/linsight/api/endpoints/skill.py`，`src/backend/bisheng/linsight/domain/schemas/skill_schema.py`（:55-63），`src/backend/test/linsight/test_skill_usage_mode_api.py`（新）
  **逻辑**: `PATCH /api/v1/linsight/skill/{name}/usage-mode`；旧 `/default-checked`、`/auto-enabled` 改走 `update_switches`；阶段 A 未完成返回 15042；`get_selectable` 返回 `id`、`enabled`、真实 `default_checked`，并含「有使用权限、被推荐、未开启」的企业技能（`enabled:false`）。design 决策 2、35。
  **测试**: 停用拒绝、推荐清除、F005 e2e 的 `/auto-enabled` 仍可用；`selectable` 不含自动启用和停用技能。
  **覆盖 AC**: AC-02、AC-03、AC-05、AC-06、AC-28、AC-29、AC-33
  **依赖**: T104、T201

- [ ] **T206**: 用户端投影接口
  **文件**: `src/backend/bisheng/dsh/domain/services/capability_catalog.py`（:34-204），`src/backend/bisheng/workstation/api/endpoints/config.py`（:52），`src/backend/bisheng/linsight/api/endpoints/personal_skill.py`（:57-93），`src/backend/bisheng/dsh/api/endpoints/skills.py`（:22-46），`src/backend/test/dsh/test_capability_catalog.py`
  **逻辑**: `list()` 按 `is_opened`，排除自动启用组和 `bisheng_knowledge_search`，每行加 `usage_mode`、`availability_explicit`，顶层 `usage_modes_migrating`，共享工具返回布尔值；`picker_tools()` 删除 `configured_tools` 分支，只返回已开启组和已开启子工具；`set_availability` 接受当前租户或根租户的行；`/skill/center`、`/dsh/skills` 加 `usage_mode`、`availability_explicit`。design 决策 8、30、37，§6.1。
  **测试**: 组内只开一个工具时只返回它；自动启用和知识库检索不出现；子租户切换根租户行。
  **覆盖 AC**: AC-16–AC-18、AC-22、AC-25、AC-27
  **依赖**: T201

- [ ] **T207**: 专用入口工具只查使用权限
  **文件**: `src/backend/bisheng/knowledge/api/endpoints/knowledge_space.py`（:76），`src/backend/bisheng/selfcheck/domain/checks/kb/probes.py`（:116-118）
  **逻辑**: 改调 `ensure_tool_key_permitted`（在 T208 的 `work_capabilities.py` 里定义）。design 决策 7。
  **测试**: 用户没打开知识库检索时 `/knowledge/space/retrieve` 可用。
  **覆盖 AC**: AC-49
  **依赖**: T208

- [ ] **T208**: 桌面端「工作」模式
  **文件**: `src/backend/bisheng/dsh/domain/services/work_capabilities.py`（:20-24、:36-61、:223-265），`src/backend/test/dsh/test_work_capabilities.py`
  **逻辑**: `_skills()` = 已开启 − 服务端专用技能（保留 `served_to_desktop`）；`_tools()` = 已开启 ∪ 知识库检索（按权限）∪ 下发技能的依赖（按权限，`require_personal_switch=False`，跳过服务端专用技能）；`skill_dependencies` 对照有使用权限的集合；新增 `ensure_tool_key_permitted`；bundle 按 `(tenant_id, skill_id, content_hash)` 进程内缓存。design §4.4、§5 坑 #36。
  **测试**: `bisheng-pptx` 已开启也不下发，它的依赖不计算；依赖工具有权限未开启时 `ready=True`。
  **覆盖 AC**: AC-45、AC-49
  **依赖**: T201、T202

- [ ] **T209**: 开放 API 白名单与技能
  **文件**: `src/backend/bisheng/open_api/domain/services/task_mode_service.py`（:196-233、:562-574），`src/backend/bisheng/linsight/domain/services/skill_provisioning.py`（:163-200、:271-293），`src/backend/test/open_api/test_open_api_capabilities.py`（新）
  **逻辑**: 任务技能白名单改用 `records(honor_switch=False)`；`_materialize_candidates` 只复制传入的技能。开放 API 日常对话不使用技能，`chat_service.py:1347` 和 `daily_chat_service.py` 的校验不改。design 决策 6、17，§8.2 Q12。
  **测试**: 个人开关为关的工具被接受（日常对话与任务），个人开关为关的技能被任务接受；无权限返回 26067；日常对话传入技能时运行里不挂载技能（回归）。
  **覆盖 AC**: AC-46、AC-47、AC-48
  **依赖**: T201；跨片：T109（白名单数据来源）

- [ ] **T210**: 助手构建器的技能候选
  **文件**: `src/backend/bisheng/linsight/application/assistant_skills.py`（:45）
  **逻辑**: 改为 `honor_switch=False`。design §5 坑 #6、§8.2 Q2。
  **测试**: 构建者自己关掉的技能仍在候选里。
  **覆盖 AC**: 范围边界（INV-ASST-02）
  **依赖**: T201

- [ ] **T211**: S2 端到端用例
  **文件**: `src/backend/test/e2e/test_e2e_f006_capability_usage_modes.py`（新）
  **逻辑**: 参照 F005 e2e：管理员设置 → `/dsh/capabilities` 读回 → 执行器判定；开放 API 有权限但个人开关为关的完整链路（含接力）。
  **测试**: 覆盖 test-cases TC-CAP-036、037、041、043、044、074–078。
  **覆盖 AC**: AC-16、AC-17、AC-21、AC-23、AC-24、AC-46–AC-49
  **依赖**: T204–T209；跨片：T303

- [ ] **T212**: 自检 WS-025 与 KB-002
  **文件**: `src/backend/bisheng/selfcheck/domain/checks/ws/chat.py`（:243-253）
  **逻辑**: WS-025 先读联网搜索组的使用方式，用户自选时临时给自检账号写个人开关并在结束后删除（写进 `writes`），或报「未启用」；由 QA 和研发确认选哪种。KB-002 的代码改动在 T207。
  **测试**: 自检单测：联网搜索为用户自选和默认勾选两种情况。
  **覆盖 AC**: AC-15（升级后自检可用）
  **依赖**: T206、T207

- [ ] **T213**: 新增自检项「工具与技能升级迁移已完成」
  **文件**: `src/backend/bisheng/selfcheck/domain/checks/ws/capability_usage_modes.py`（新），对应注册处
  **逻辑**: 枚举 `tenant` 表全部租户（含停用、归档），检查迁移标记 `phase="done"`；`fix_hint` 为执行脚本 `--apply`。
  **测试**: 标记缺失、未完成、完成三种情况。
  **覆盖 AC**: AC-14、AC-15
  **依赖**: 跨片：T106

- [ ] **T214**: 部署清单条目
  **文件**: `docs/deploy-checklist/v3.2.0/e2e.json`、`docs/deploy-checklist/v3.2.0/checks.json`、`src/backend/bisheng/selfcheck/checks.json`
  **逻辑**: 按 design §4.4「自检与验收清单」改 E2E-047、E2E-053、WS-025、WS-015 / WS-018 / WS-036 的 `code_refs`（改指 `plan_run_tools`）、KB-002、APP-002，新增迁移检查项；`checks.json` 复制到 `selfcheck/checks.json`，运行 `python3 docs/deploy-checklist/validate.py`（`docs/deploy-checklist/README.md`「每个版本怎么维护」第 4 步）。
  **测试**: `validate.py` 通过。
  **覆盖 AC**: AC-15
  **依赖**: T212、T213；跨片：T303

- [ ] **T215**: 开放 API 文档
  **文件**: `src/backend/bisheng/open_api/api/openapi_schema.py` 涉及的说明文本（如有），开放 API 的对外说明文档（实现时定位）
  **逻辑**: 写明白名单改为使用权限、不受个人开关约束、只有任务接受 `skills`（日常对话不使用技能，与今天一致）、配置每组带 `usage_mode`。
  **测试**: 文档审阅。
  **覆盖 AC**: AC-15、AC-46、AC-48
  **依赖**: T209

- [ ] **T216**: S2 自检与验收清单同批提交
  **文件**: 无新文件（检查 T212–T214 与功能代码在同一提交）
  **逻辑**: `docs/SDD-Guide.md` §1.2：检查项修改和功能代码同一次提交。
  **测试**: `git diff --name-only feat/3.2.0-beta1 | python3 docs/deploy-checklist/validate.py --affected` 无遗漏。
  **覆盖 AC**: AC-15
  **依赖**: T214

### S3 运行时：直接挂载与按需加载

- [ ] **T301**: BM25 工具检索索引
  **文件**: `src/backend/bisheng/linsight/domain/services/tool_search_index.py`（新），`src/backend/test/linsight/test_tool_search_index.py`（新）
  **逻辑**: 纯函数；字段与权重见 design 决策 21（`tool_key` 只对预置工具索引）；jieba `cut_for_search` 加 CJK 二元组；完全匹配优先，0 分不返回，同分按 `tool_id`；`top_k` 截断到 1..5。
  **测试**: 排序、截断、非预置工具不按 key 命中、1000 行建索引耗时。
  **覆盖 AC**: AC-36、AC-37
  **依赖**: 无

- [ ] **T302**: `plan_run_tools`（测试先行）
  **文件**: `src/backend/test/linsight/test_plan_run_tools.py`（新）
  **逻辑**: 工作台与开放 API 两个通道的三份清单（design 决策 17 表）；`PinnedTool.require_personal_switch` 逐项取值；技能依赖两步匹配（`tool_key` 后 `name`，多义跳过）；去重；`prior_plan` 交集；固定接线工具和专用入口工具不进池。
  **测试**: 本任务即测试。
  **覆盖 AC**: AC-34、AC-35、AC-37、AC-38、AC-42、AC-45、AC-47
  **依赖**: 无

- [ ] **T303**: `plan_run_tools` 实现
  **文件**: `src/backend/bisheng/linsight/domain/services/tool_assembly.py`
  **逻辑**: `RunToolPlan`、`PinnedTool`、`PoolEntry`、`ToolAssemblyRequest.channel`；`assemble_tools` 改收计划；删除 `assemble_planned_tools`（:268）。design 决策 4、17。
  **测试**: T302 全部通过；规模测试：100 与 1000 个工具下 SQL 条数和 BatchCheck 次数相同。
  **覆盖 AC**: AC-34、AC-35、AC-37、AC-45、AC-47
  **依赖**: T302；跨片：T201、T202

- [ ] **T304**: `ToolErrorToMessageMiddleware`
  **文件**: `src/backend/bisheng/linsight/domain/services/tool_error_middleware.py`（新），`src/backend/test/linsight/test_tool_error_middleware.py`（新）
  **逻辑**: 除 `task` 外的工具异常转成错误 `ToolMessage`；`GraphBubbleUp`、`CancelledError` 原样抛出。design 决策 22、§5 坑 #55。
  **测试**: 普通异常转换；HITL 中断不被吞；`task` 的 `ContextOverflowError` 仍由外层处理。
  **覆盖 AC**: AC-40、AC-41
  **依赖**: 无

- [ ] **T305**: `DeferredToolsMiddleware`
  **文件**: `src/backend/bisheng/linsight/domain/services/deferred_tools_middleware.py`（新），`src/backend/test/linsight/test_deferred_tools_middleware.py`（新）
  **逻辑**: `search_tools`（命中即初始化，最多 5 个）；动态 `request.tools` 追加；隐式加载；读取 `skills/<name>/SKILL.md` 后加载依赖（`Command(update=...)`，先写探针）；状态键 `deferred_tools_loaded`（reducer 写在 `Annotated` 最后）和 `deferred_tools_plan`；`before_agent` 按 `keep_loaded` 清空；上限 20（技能依赖不计入，spec AC-50）。把 design 的三个探针（`probe_dyn.py`、`probe_state.py`、`probe_state2.py`）转成单测。design 决策 18–20、23，§5 坑 #26、#32。
  **测试**: 并行两个 `search_tools`；`keep_loaded` 真假；另一进程重建后重新初始化；失败 id 不重试；加载满 20 个后 `search_tools` 返回「已达上限」且不再加载，读取 SKILL.md 加载的依赖不计入，主 agent 与子 agent 各自计数。
  **覆盖 AC**: AC-36–AC-39、AC-42、AC-43、AC-45、AC-50
  **依赖**: T301、T303

- [ ] **T306**: agent 工厂接线与技能提示
  **文件**: `src/backend/bisheng/linsight/domain/services/agent_factory.py`，`src/backend/bisheng/linsight/domain/services/skills_prompt.py`，`src/backend/test/linsight/test_agent_factory_deferred.py`（新）
  **逻辑**: `deferred: DeferredToolPool | None = None`；Deferred 放在 `_summarization` 之后、resilience 之前（主 agent 与研究员子 agent）；`ToolErrorToMessageMiddleware` 始终挂载（主 agent 列表末尾，子 agent 在 invalid-call 修复之前）；挂载条件与 `search_tools` 条件分开；`SkillSelectionMiddleware` 的 `tool_names` 并入池名；提示词 `has_search_tools`；技能简介后列出依赖工具名。design 决策 18、22，§5 坑 #29、#30、#53。
  **测试**: 回合预算 stage 2 / 3 时绑定的工具里没有池内工具和 `search_tools`；池为空时没有 `search_tools`；技能依赖池非空、可搜索池为空时挂 Deferred 但没有 `search_tools`；`create_assistant_agent` 不变。
  **覆盖 AC**: AC-36、AC-38、AC-40、AC-43、AC-45
  **依赖**: T304、T305

- [ ] **T307**: 日常模式接线
  **文件**: `src/backend/bisheng/workstation/domain/services/direct_run.py`
  **逻辑**: `_default_assemble` 调 `plan_run_tools`（`channel` 由 `ctx.unattended` 决定；`ctx.relay` 时从 checkpointer 读 `deferred_tools_plan`）；按 `pinned` 设 `file_dir`（替换 :1455）；池子和 `keep_loaded=ctx.relay` 传给 `_default_build_agent`。design 决策 17、20。
  **测试**: 两次发送清空；接力保留且不新增；HITL 恢复保留；开放 API 通道两个池为空。
  **覆盖 AC**: AC-34、AC-36、AC-42、AC-47
  **依赖**: T303、T306

- [ ] **T308**: 深度研究接线与架构文档
  **文件**: `src/backend/bisheng/linsight/domain/task_exec.py`，`docs/architecture/05-linsight-agent.md`
  **逻辑**: `_generate_tools`（:1893）改用 `assemble_tools`；`_push_tool_init_failure`；`_build_task_knowledge_tool`（:2128）失败降级成步骤；`_UnifiedRun.open` 存 `self.relay`（:411-418）；`_create_agent`（:2156）传池子和 `keep_loaded=self._unified.relay`。架构文档补「工具的三份清单、`search_tools`、两个中间件的位置、接力规则」。design 决策 20 入口对照表、22。
  **测试**: 一个工具初始化失败时出现失败步骤、任务完成；三个入口的 `keep_loaded`；旧图停在 ask_user、新图 `Command(resume)` 能恢复（§5 坑 #37）。
  **覆盖 AC**: AC-35、AC-40、AC-42、AC-43
  **依赖**: T303、T306

### S4 platform 管理端

- [ ] **T401**: `ToolUsageSelect` 与文案
  **文件**: `src/frontend/platform/src/components/LinSight/ToolUsageSelect.tsx`，`src/frontend/platform/src/components/LinSight/ToolUsageSelect.test.tsx`（由 `bench/toolUsage.test.tsx` 移来），`src/frontend/platform/public/locales/{zh-Hans,en-US,ja}/bs.json`，`src/frontend/scripts/i18n-baseline.json`
  **逻辑**: 支持 `readOnly` / `disabled` / `reason` / `className`；新建 `capabilityUsage.*`（design §4.2 管理端文案），删除 design §4.4 列出的旧键（按完整路径删）；`skillManage.recommendationNeedsManual` 改值。用 `/i18n-localizer` 复核英日文。design 决策 24、27、29，§5 坑 #41。
  **测试**: Vitest；`node scripts/check-i18n.mjs --update-baseline`；`find-dead-i18n-keys.mjs` 复查。
  **覆盖 AC**: AC-01、AC-02、AC-04
  **依赖**: 无

- [ ] **T402**: 工具页使用方式
  **文件**: `src/frontend/platform/src/controllers/API/tools.ts`，`src/frontend/platform/src/pages/BuildPage/tools/ToolItem.tsx`，`src/frontend/platform/src/pages/BuildPage/tools/index.tsx`，`src/frontend/platform/src/pages/BuildPage/tools/toolUsageMode.test.tsx`（新），`src/frontend/platform/src/test/toolLazyPermissions.test.tsx`
  **逻辑**: `setToolUsageModeApi`；`ToolItem` 新增 `headerAction` 插槽（只由 `TabTools` 在 `select === null` 时传入）；立即保存、失败回滚、`toast.show`；只读按 `usage_mode_editable`；15042 时提示「升级迁移进行中」；`usage_modes_migrating` 时页面顶部提示「升级迁移未完成」。design 决策 25–27。
  **测试**: 三个分类各工具组有 `combobox`；点击控件不展开行；只读两种提示；助手工具抽屉里没有控件。
  **手动验证**: en / ja 下控件不截断；子租户管理员和普通构建者看到只读；`multi_tenant.enabled=false` 下检查文案。
  **覆盖 AC**: AC-01、AC-03、AC-04、AC-14
  **依赖**: T401；跨片：T204

- [ ] **T403**: 技能表使用方式列
  **文件**: `src/frontend/platform/src/controllers/API/linsight.ts`，`src/frontend/platform/src/components/LinSight/skill/SkillManagement.tsx`，`SkillManagement.test.tsx`
  **逻辑**: `setSkillUsageMode`；删除 `setSkillDefaultChecked`、`setSkillAutoEnabled`；「使用方式」列替换「自动启用」列；改为自动启用时推荐开关立即关闭并禁用；停用技能 `disabled` 并说明原因。design 决策 24、25、27。
  **测试**: Vitest 覆盖互斥、回滚、推荐清除提示。
  **覆盖 AC**: AC-02、AC-03、AC-05、AC-06
  **依赖**: T401；跨片：T205

- [ ] **T404**: 删除「可用工具」组件链
  **文件**: `src/frontend/platform/src/pages/BuildPage/bench/DailyChatConfig.tsx`，`bench/index.tsx`，删除 `bench/ToolsConfig.tsx`、`components/LinSight/ToolSelectorContainer.tsx`、`components/LinSight/ToolSelector.tsx`、`bench/WebSearchConfig.tsx`；`bench/dailyConfigNoTools.test.tsx`（新）；`test/listSorting.test.tsx`、`bench/pickerErrors.test.tsx`；`src/frontend/platform/eslint-suppressions.json`
  **逻辑**: 不再请求 `getToolsApi("default")`，删除 `buildDefaultTools`、`toolsFromCfg`、`dataToSave.tools`；`linsightConfig.tools` 原样回传不动。删除后 `pnpm --filter bisheng lint:prune`，只提交缩小部分。design 决策 28、§5 坑 #42。
  **测试**: 保存请求不含 `tools`；页面没有「可用工具」。
  **覆盖 AC**: AC-07
  **依赖**: T401

- [ ] **T405**: platform 质量门
  **文件**: 无新文件
  **逻辑**: `pnpm --filter bisheng test`、`lint`、`typecheck`、`pnpm check-i18n` 全部通过；如果 S5 改动了 i18n 漂移，在本任务统一更新 `src/frontend/scripts/i18n-baseline.json`（该文件属于 S4）。
  **测试**: 命令全部通过。
  **覆盖 AC**: AC-01–AC-07
  **依赖**: T402、T403、T404；跨片：T507

### S5 client 用户端

- [ ] **T501**: 默认预勾与裁剪的布局层 hook（测试先行）
  **文件**: `src/frontend/client/src/components/Chat/Input/agentToolDefaults.ts`，`src/frontend/client/src/components/Chat/Input/useSkillPreferences.ts`（新），`src/frontend/client/src/layouts/MainLayout.tsx`（:41），`src/frontend/client/src/api/linsight.ts`（:88-99），对应 Jest 测试
  **逻辑**: 抽出 `applyDefaultsOnce`；工具保留原 localStorage 键，技能新增 `bs:${userId}:selectedSkills`、`bs:${userId}:skillDefaultsApplied`；目录 `[]` 清空、`undefined` 不裁剪、子工具收窄；删除 `NEW_DEFAULT_TOOL_KEYS`；导出 `pickerSkills()`；两个 hook 里注释 `MainLayout` 持有查询的原因。Recoil 冻结，不新增原子。design 决策 33、34，§5 坑 #45、#51。
  **测试**: `applyDefaultsOnce` 单测；刷新恢复技能勾选；会话中途变为默认项在下一次目录变化时预勾。
  **覆盖 AC**: AC-24、AC-28、AC-29、AC-30
  **依赖**: 无；跨片：T205（`selectable` 新字段）

- [ ] **T502**: 输入框工具菜单
  **文件**: `src/frontend/client/src/components/Chat/AiChatInput.tsx`，`Input/ChatResourceMenu.tsx`，`Input/ComposerToolPicker.tsx`，`Input/AgentToolSelector.tsx`，`Input/ComposerSubmenu.tsx`（如需），`src/frontend/client/src/components/Linsight/Input/SkillSelector.tsx`
  **逻辑**: 删除 `agentMode` 和两段旧互斥；空态说明行；超过 100 行时用 `@tanstack/react-virtual` 虚拟化，已勾选集合用 `Set`，关键词变化时 `scrollToIndex(0)`；删除没有引用的 `AgentToolList` 和默认导出；技能选择器用 `pickerSkills`，删除两处重复裁剪。design 决策 30、32、34、36，§5 坑 #43、#46、#49。
  **测试**: Jest 断言挂载行数和空态。
  **手动验证**: TC-CAP-047、048、053（含信创浏览器）。
  **覆盖 AC**: AC-27、AC-28、AC-30、AC-32
  **依赖**: T501；跨片：T206

- [ ] **T503**: 删除 `searchType` 链路
  **文件**: `src/frontend/client/src/components/Chat/ChatView.tsx`，`ChatLanding.tsx`，`ChatSurfacePresentation.tsx`，`src/frontend/client/src/store/modeltype.ts`，`src/frontend/client/src/utils/mobileHostBridge.ts`，删除 `components/Chat/Input/ChatFormTools.tsx`
  **逻辑**: design 决策 31 列出的透传、回填、原子和 `searchEnabled`。
  **测试**: 不存在 `com_tools_web_search` 菜单行；现有测试 mock 同步删除。
  **覆盖 AC**: AC-31
  **依赖**: T502

- [ ] **T504**: 推荐技能点击即打开
  **文件**: `src/frontend/client/src/components/Chat/RecommendedSkills.tsx`，`src/frontend/client/src/api/skillCenter.ts`（:221-223），`src/frontend/client/src/components/Skills/useSkillCenter.ts`（:27）
  **逻辑**: 按 design 决策 35 的六步顺序（先写缓存再勾选，失败回滚）；`setSkillAvailability` 改为收 id。
  **测试**: `RecommendedSkills` 用例：成功、失败回滚。
  **手动验证**: TC-CAP-055。
  **覆盖 AC**: AC-21、AC-33
  **依赖**: T501；跨片：T205

- [ ] **T505**: 「工具与技能」页
  **文件**: `src/frontend/client/src/pages/capabilities/CapabilityCenterPage.tsx`（抽出 `CapabilityRow`，保持 600 行以内），`CapabilityDetail.tsx`，`src/frontend/client/src/api/capabilities.ts`，`src/frontend/client/src/pages/skills/SkillList.tsx`，`src/frontend/client/src/components/Skills/SkillDetails.tsx`，`src/frontend/client/src/components/Skills/types.ts`
  **逻辑**: 开关文案统一为 `allow_in_chat`；「默认开启」只在 `usage_mode === 'default' && !availability_explicit` 时显示；开关只在布尔值时渲染、乐观写缓存；每个 tab 一句说明；关闭行标题 `text-text-3`；删除「已停用」Tag；页面工具列表超过 200 行时虚拟化；`usage_modes_migrating` 时提示。design 决策 36、37，§5 坑 #50。
  **测试**: `getByRole('switch', {name})` 覆盖四处；标签显示条件；说明文案。
  **手动验证**: TC-CAP-037、039、040、041、054。
  **覆盖 AC**: AC-16–AC-22、AC-25、AC-32
  **依赖**: T501；跨片：T206

- [ ] **T506**: 执行步骤与三语文案
  **文件**: `src/frontend/client/src/components/Chat/Messages/ToolCallDisplay.tsx`，`src/frontend/client/src/locales/{zh-Hans,en,ja}/translation.json`
  **逻辑**: `search_tools` 在启发式判断之前归为 `"tool"`，`BUILTIN_TOOL_I18N` 加「查找工具」；按 design §4.2 增删键，删除 `dshChat.searchDescription`；用 `/i18n-localizer` 复核。design §5 坑 #31。
  **测试**: `search_tools` 步骤不显示成联网搜索卡片。
  **覆盖 AC**: AC-19、AC-20、AC-39
  **依赖**: 无

- [ ] **T507**: client 质量门与桌面端核对
  **文件**: 无新文件
  **逻辑**: 在 `src/frontend/client` 下用现有 `node_modules` 跑 Jest（不为跑测试而 `pnpm install`），`pnpm check-i18n`；i18n 漂移变化交给 T405 更新 baseline。
  **测试**: 命令全部通过。
  **手动验证**: DESK「对话」与网页端对照工具菜单，重复 AC-21 的不刷新验证。
  **覆盖 AC**: AC-21、AC-27、AC-28
  **依赖**: T502–T506

### 收尾（跨分片）

- [ ] **T901**: 合并后自检与清单校验
  **文件**: 无新文件
  **逻辑**: 5 个分片合入 `feat/3.2.0-beta1-006-capability-usage-modes` 后，在该 worktree 下执行：
  1. 运行 `git diff --name-only feat/3.2.0-beta1 | python3 docs/deploy-checklist/validate.py --affected`，按输出补齐受影响的检查项。
  2. 运行后端相关测试、platform 和 client 质量门。
  3. 按 [test-cases.md](./test-cases.md) 在 114 / 116 执行 P0 用例并回填结果。
  4. 回写 design.md「最后更新」、本文「实现」进度和「实际偏差记录」。
  **测试**: 上述命令和用例。
  **覆盖 AC**: AC-01–AC-49
  **依赖**: T111、T216、T308、T405、T507

---

## 实际偏差记录

> **只留一行指针**，论证在 design.md（决策 / 坑），这里不重复（见 `docs/SDD-Guide.md` §4）。
> 推翻已 ★ 确认的决策时，先停下与用户重新确认（§3 第四个 ★），再记录。

- （暂无）

## 修订历史

| 日期 | 改动 |
| --- | --- |
| 2026-12-17 | 按 design 第三版同步：T209 去掉开放 API 日常对话接受技能的改动（`daily_chat_service.py`、`chat_service.py:1347` 不改），T215 文档口径同步；T305 补 AC-50（20 个工具的加载上限）的覆盖与测试 |
