# Tasks: 模型按指定子租户共享 + 子租户系统模型配置快照

**关联规格**: [spec.md](./spec.md) · [design.md](./design.md)
**版本**: v3.1.0

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-03 用户确认 |
| design.md | ✅ 已评审 | 2026-12-03 用户确认 |
| tasks.md | ✅ 已拆解 | |
| 实现 | 🔄 进行中 | 28 / 29（T042 审查 PASS_WITH_WARNINGS，2026-12-04；待 T041 的 DM8 预览） |

---

## 开发约定

- 分支 `feat/3.1.0-005-tenant-model-share-snapshot`，worktree `/Users/lilu/Projects/bisheng-f005`。禁止仓库级 git 写操作（stash、`checkout .`、`reset --hard`、`clean`）。
- 后端命令在 `src/backend/` 下执行，`uv run pytest <file>`。worktree 里需要先复制一份 `bisheng/config.yaml`。判断回归时，和 `origin/feat/3.1.0` 的基线 worktree 用同一组测试做差异对比。
- 本特性没有 Worker 任务：快照、整理、预览都在 HTTP 请求内同步执行（design §2，C8）。
- 每个任务的"为什么"见 design 对应的决策编号，这里不重复。

---

## Wave 0：风险前置

- [x] **T001**: 验证 Root 超管在子租户 management scope 下能否披露 source 名称
  **文件**: `src/backend/test/llm/test_sharing_preview_disclosure_probe.py`（临时探针测试，结论写入 design 决策 5 后删除）
  **逻辑**: 构造子租户中的助手、工作流、知识空间、系统模型设置各一个 source。在 `management_tenant_scope(child)` 下，用 Root 超管身份调用 `SourceDisclosureRuntime.adisclose_sources`，记录每种类型返回的是名称还是 None。
  **覆盖 AC**: AC-11
  **决策门**: 如果有任一类型返回 None，停下来和用户确认（design 决策 5 风险项），不能自行降级。
  **依赖**: 无

## Wave 1：配置读取与快照核心（后端 Domain）

- [x] **T010**: 测试：子租户不再回落到 Root
  **文件**: `src/backend/test/llm/test_model_default_no_inheritance.py`；改写 `test/knowledge_unification/test_llm_default_repository.py`、`test_llm_default_source.py`、`test_defaults_source_disclosure.py`、`test/tenant/test_tenant_system_model_config_dao.py`、`test/llm/test_chat_title_default_model.py`、`test/llm/test_llm_share_fallback.py` 中依赖继承的用例；删除 `test/knowledge_unification/test_llm_inherit.py`
  **测试**:
  - 子租户无本地行时，`aresolve` 返回空来源，且 `inherited_from_root=False`。→ AC-20
  - Root 修改配置后，子租户读到的值不变。→ AC-20
  - 子租户保存的模型不是自有模型、也不是共享给它的模型时，被拒绝（现有 `require_new_models` 的行为）。→ AC-22
  - `set_default_model` 在子租户无本地行时，也会为空槽位自动填值。→ AC-20
  **覆盖 AC**: AC-20, AC-22
  **依赖**: 无

- [x] **T011**: 实现：取消继承
  **文件**: `src/backend/bisheng/llm/domain/repositories/model_default_repository.py`（`_resolve`）、`llm/domain/models/tenant_system_model_config.py`（`aresolve` / `resolve`）、`llm/domain/services/llm.py`（`set_default_model` 删除继承分支）
  **逻辑**: 见 design 决策 6。`inherited_from_root` 和 `fallback_blocked` 固定为 False，字段保留。
  **测试**: T010 全部通过
  **覆盖 AC**: AC-20
  **依赖**: T010

- [x] **T012**: 测试：整理函数与快照函数
  **文件**: `src/backend/test/llm/test_child_model_snapshot.py`
  **测试**:
  - 整理：五个栏目分别引用被取消共享 server 的模型，整理后单值置空；`llm_list` 删除对应项且不改其他项的 default；`models` 删除对应项，指向它的两个默认 id 置空；其他 server 的引用不变。→ AC-13
  - 整理不会改动应用、工作流的引用（检查引用索引中该租户其他 source 的行数不变）。→ AC-14
  - 整理的 dry-run 与实际执行返回同样的槽位清单，且 dry-run 不写库。→ AC-11
  - 整理可重复执行：第二次不产生写入。→ AC-13
  - 快照：Root 配置中共享给子租户的模型被保留，未共享的被去掉；空槽位按模型 id 升序填入；没有可用模型的槽位留空并出现在返回清单里；`image_read_model` 不自动填。→ AC-17、AC-18
  - `only_missing=True` 时不覆盖已有非空本地行；value 为 NULL 的本地行当作缺失处理。→ AC-19、AC-23
  - 写入后调用了 `notify_reference_sync(child, "model_default", key)`。→ AC-17
  **覆盖 AC**: AC-11, AC-13, AC-14, AC-17, AC-18, AC-19, AC-23
  **依赖**: T011

- [x] **T013**: 实现：`child_model_snapshot.py`
  **文件**: `src/backend/bisheng/llm/application/child_model_snapshot.py`（新）
  **接口**:
  - `async def aprune_unshared_model_defaults(child_id: int, server_id: int, *, login_user, dry_run=False) -> list[ClearedSlot]`
  - `async def asnapshot_child_model_defaults(child_id: int, *, login_user, only_missing=True) -> list[PendingSlot]`
  - `ClearedSlot = (key, slot_key, model_id, model_name)`；`PendingSlot = (key, slot_ids)`
  **逻辑**: 见 design 决策 4 和决策 7。在 `management_tenant_scope(child_id)` 中逐个 key 写入，保存走 `LLMService._save_model_default`。可用模型集合 = 子租户自有模型 + `LLMDao.aget_shared_server_ids_for_leaf(child)` 下的在线模型。自动填复用 `system_model_autofill.fill_empty_slots` 和 `SLOTS`。
  **测试**: T012 全部通过
  **覆盖 AC**: AC-13, AC-17
  **依赖**: T012

## Wave 2：共享、预览、挂载、删除旧接口（后端）

- [x] **T020**: 测试：按清单共享
  **文件**: `src/backend/test/llm/test_model_sharing_selected_children.py`；改写 `test/llm/test_model_sharing*.py` 中只验证 enabled 语义的用例
  **测试**:
  - `aset_sharing(child_ids=[A])` 之后只有 A 拥有 `shared_with`；改为 `[B]` 之后 A 被撤销、B 被授予。→ AC-02
  - 已共享的停用租户 C 不在清单里时，保存后 C 的授权仍在。→ AC-05
  - 清单含非 Root 活跃子租户的 id 时被拒绝，FGA 和 intent 都不变。→ AC-06
  - 保存清单命令中途失败后，下一次写入能按冻结的 `after` 恢复，`intent.enabled == bool(after)`；旧格式 `enabled=True` 的未完成计划也能恢复。→ AC-07
  - 只传 `share_to_children=True` 时，等于当时全部活跃子租户；传 False 时清空。→ AC-09
  - `GET /llm/info` 返回的 `shared_child_ids` 等于 FGA 实际授权；有未完成计划时返回 `sharing_pending_plan`。→ AC-04、AC-07
  - 取消共享后，被移除的子租户配置已整理；整理失败时接口返回错误，再保存一次即可补齐。→ AC-13
  - 走受保护更新路径（同时删除模型）时按同样规则计算 `after` 并整理。→ AC-02、AC-13
  **覆盖 AC**: AC-02, AC-04, AC-05, AC-06, AC-07, AC-09, AC-13
  **依赖**: T013

- [x] **T021**: 实现：按清单共享
  **文件**: `src/backend/bisheng/llm/application/model_sharing.py`（`aset_sharing` 增加 `child_ids`；`_execute_sharing` 中 `after` 的计算；digest；`_recover_previous`；完成后调用整理）、`llm/application/model_deletion.py`（`_prepare_sharing`，收尾后整理）、`llm/domain/schemas.py`（`LLMServerCreateReq.shared_child_ids`、`LLMServerInfo.shared_child_ids / sharing_pending_plan`）、`llm/domain/services/llm.py`（`add_llm_server`、`update_llm_server`、`get_one_llm`）、`llm/domain/models/llm_server.py`（`ainsert_server_with_models`、`aupdate_server_share` 把清单传给 `ModelSharingApplication`）
  **逻辑**: 见 design 决策 2、决策 3、决策 4。审计 `LLM_SERVER_TOGGLE_SHARE` 的 extra 中增加 `shared_child_ids`。
  **测试**: T020 全部通过
  **覆盖 AC**: AC-02, AC-04, AC-05, AC-06, AC-07, AC-09, AC-13
  **依赖**: T020

- [x] **T022**: 测试：取消共享影响预览接口
  **文件**: `src/backend/test/llm/test_model_sharing_preview.py`
  **测试**:
  - `POST /api/v1/llm/{id}/sharing-preview` 只对被移除的子租户返回条目，每条包含 `cleared_slots` 和按 `source_type` 的计数及名称；只新增子租户时返回空列表。→ AC-10、AC-11
  - 引用索引读取超时或覆盖未就绪时，返回 `check_complete=false`，`cleared_slots` 照常返回。→ AC-15
  - 非 Root 超管调用返回无权限；预览不写入任何数据。→ AC-12
  **覆盖 AC**: AC-10, AC-11, AC-12, AC-15
  **依赖**: T001, T013

- [x] **T023**: 实现：预览接口
  **文件**: `src/backend/bisheng/llm/application/model_sharing_preview.py`（新）、`llm/api/router.py`（注册 `POST /llm/{server_id}/sharing-preview`，路径不含 `config`）
  **逻辑**: 见 design 决策 5。引用计数用 `ReferenceHintRepository().aread`；名称在 `management_tenant_scope(child)` 下用 `adisclose_sources` 获取；清空项用 `aprune_unshared_model_defaults(dry_run=True)`。
  **测试**: T022 全部通过
  **覆盖 AC**: AC-10, AC-11, AC-12, AC-15
  **依赖**: T022

- [x] **T024**: 测试：挂载时共享与快照
  **文件**: `src/backend/test/tenant/test_mount_shared_servers_snapshot.py`；改写 `test/tenant/test_model_mount_fanout.py`
  **测试**:
  - 挂载时 `shared_server_ids=[A]`：新子租户只拥有 A 的授权；B 虽然已共享给其他子租户，新子租户也拿不到。→ AC-03、AC-16
  - 选中一个当前没共享给任何人的提供方，挂载也能成功（守卫已去掉）。→ AC-16
  - 挂载响应包含 `model_settings_pending`；无可用模型时五个栏目都列出且挂载成功。→ AC-17、AC-18
  - 第 2 步中途失败后带同样参数重试：未完成的共享补齐，已生成的配置不被覆盖。→ AC-19
  - 重新启用停用租户时不再触发共享动作，原授权不变。→ AC-05
  **覆盖 AC**: AC-03, AC-05, AC-16, AC-17, AC-18, AC-19
  **依赖**: T013, T021

- [x] **T025**: 实现：挂载流程
  **文件**: `src/backend/bisheng/tenant/domain/services/tenant_mount_service.py`（`mount_child`、`_on_child_mounted`）、`tenant/api/endpoints/tenant_mount.py`（请求体加 `shared_server_ids`，响应加 `model_settings_pending`）、`llm/application/model_mount_sharing.py`（删除 `aenabled_server_ids`、`areconcile_child`，`aresume` 增加对所选 server 的补共享）、`llm/application/model_sharing.py`（mount 命令去掉"intent 必须已开启"的守卫）、`tenant/domain/services/tenant_service.py`（删除重新启用时的 reconcile 调用）
  **逻辑**: 见 design 决策 8。审计 metadata 增加 `shared_server_ids` 和 `model_settings_pending`。
  **测试**: T024 全部通过
  **覆盖 AC**: AC-03, AC-05, AC-16, AC-17, AC-18, AC-19
  **依赖**: T024

- [x] **T026**: 测试：删除继承与覆盖相关接口
  **文件**: 改写 `src/backend/test/llm/test_system_model_settings.py`、`test_llm_system_config_router.py`、`test_llm_system_config_service.py`；删除 `sharing-status` 的测试
  **测试**:
  - `GET /llm/{id}/sharing-status` 和 `POST /llm/settings/defaults/{key}/inheritance` 返回 404。→ AC-08、AC-21
  - `GET /llm/system-settings` 不再接受 `include_impact`，也不返回 `inheritance_impact`；子租户的 references 中不出现 `not_shared`。→ AC-21
  - 五个 GET envelope 中 `inherited_from_root` 恒为 false。→ AC-21
  **覆盖 AC**: AC-08, AC-21
  **依赖**: T011

- [x] **T027**: 实现：删除旧接口和旧逻辑
  **文件**: `src/backend/bisheng/llm/api/router.py`、`llm/application/model_sharing_status.py`（删除）、`llm/application/system_model_settings.py`（删除 impact 部分）、`llm/domain/repositories/system_model_settings_repository.py`（删除 `inheriting_children`）、`llm/application/model_default.py`（删除 `arestore_inheritance`）
  **逻辑**: 删除前 grep 确认没有其他调用方；arch-guard 必须通过。
  **测试**: T026 全部通过
  **覆盖 AC**: AC-08, AC-21
  **依赖**: T026

- [x] **T028**: 测试：存量快照脚本
  **文件**: `src/backend/test/scripts/test_snapshot_child_model_defaults.py`
  **测试**:
  - 默认预览只输出清单，不写库；`--apply` 为每个活跃子租户补齐缺失的栏目。→ AC-23
  - 已有非空本地行的栏目不变；重复执行 `--apply` 不产生新写入。→ AC-23
  - 缺少 `--operator-user-id`、或该用户不是 Root 超管时，脚本拒绝执行。→ AC-23
  **覆盖 AC**: AC-23
  **依赖**: T013

- [x] **T029**: 实现：存量快照脚本和升级说明
  **文件**: `src/backend/scripts/snapshot_child_model_defaults.py`、`features/v3.1.0/005-tenant-model-share-snapshot/upgrade.md`
  **逻辑**: 见 design 决策 9。升级说明写清顺序：alembic → 运行脚本 `--apply` → 启动服务，并说明如何把待补充清单交给各租户管理员。
  **测试**: T028 全部通过
  **覆盖 AC**: AC-23
  **依赖**: T028

## Wave 3：前端 Platform（`src/frontend/platform/`）

- [x] **T030**: 共享清单字段
  **文件**: `src/pages/ModelPage/manage/SharedTenantsField.tsx`（新，150 行以内）及 `.test.tsx`、`ModelConfig.tsx`（替换 Switch，保存时提交 `shared_child_ids`，显示 `sharing_pending_plan` 的 Alert）、`src/controllers/API/llm.ts`（类型）
  **逻辑**: `@bisheng/ui` Checkbox 列表加搜索、全选、清空和"已选 X / 共 Y"计数，结构参照 `dsh/PolicyScopePicker.tsx`；租户用 `getTenantsApi` 分页拉全，参照 `HeaderTenantScope.tsx:40-66`；下方加每日上限共用的提示。多租户关闭时不渲染。
  **vitest**: 全选、清空、搜索过滤、计数、保存时提交的 payload。
  **覆盖 AC**: AC-01, AC-04, AC-07
  **依赖**: T021

- [x] **T031**: 取消共享影响确认框
  **文件**: `src/pages/ModelPage/manage/SharingImpactDialog.tsx`（新）及 `.test.tsx`、`ModelConfig.tsx`（保存前比较新旧清单）、`src/controllers/API/llm.ts`（`previewSharing`）
  **逻辑**: 清单有子租户被移除时，先调用预览，再打开确认框；只新增子租户时直接保存。确认框结构参照 `ModelRemovalDialog.tsx`：汇总表、按租户展开的明细、`LoadingState`、`check_complete=false` 时显示 Alert。点"取消"什么都不保存。
  **vitest**: 移除时弹框、只新增时不弹框、取消不调用保存、`check_complete=false` 时仍可确认。
  **覆盖 AC**: AC-10, AC-11, AC-12, AC-15
  **依赖**: T023, T030

- [x] **T032**: 挂载弹窗：选择提供方与待补充提醒
  **文件**: `src/pages/DepartmentPage/components/MountTenantDialog.tsx` 及测试、`src/controllers/API/department.ts`
  **逻辑**: 新增 Root 提供方的 Checkbox 多选，默认不选。提交时带上 `shared_server_ids`；请求失败后弹窗保留已选项，用户重试时原样提交。响应中 `model_settings_pending` 非空时，弹出 `notification.open({type:'warning'})`，列出缺配置的栏目，并给一个按钮切换到该租户的系统模型设置页。
  **vitest**: payload 中包含所选提供方；pending 非空时出现提醒；失败后已选项保留。
  **覆盖 AC**: AC-16, AC-18, AC-19
  **依赖**: T025

- [x] **T033**: 删除继承、覆盖相关界面
  **文件**: 删除 `ModelSharingCoverage.tsx`、`SystemModelDiagnostics.tsx` 及其测试；修改 `ModelProviderRow.tsx`、`index.tsx`、`SystemModelConfig.tsx`、`SystemConfigBanners.tsx`（删除 `InheritedBadge`、`FallbackBlockedBanner`，改横幅文案）、`tabs/{Knowledge,Workbench,Workflow,Assis,Evaluation}Model.tsx`、`useSystemConfigEnvelope.ts` 及其测试、`src/controllers/API/systemModelSettings.ts`
  **逻辑**: 见 design §4.2。子租户横幅改为说明可选范围（本租户模型 + Root 共享给本租户的模型）；Root 横幅改为"仅用于 Root，新建子租户时复制一份作为初始配置"。
  **vitest**: 子租户页面不出现"恢复继承""继承自 Root""尚未共享给本租户"；Root 页面不出现"检查子租户继承影响"；提供方行不出现"共享覆盖"。
  **覆盖 AC**: AC-08, AC-21, AC-22
  **依赖**: T027

- [x] **T034**: i18n 三语同步
  **文件**: `public/locales/{zh-Hans,en-US,ja}/model.json`、`bs.json`
  **逻辑**: 新增 T030–T033 使用的 key，删除不再使用的 key（`sharingCoverage*`、`restoreInheritance*`、`checkInheritanceImpact`、`inheritanceImpactCount`、`settingsInherited`、`settingsInvalidHelp`、`referenceStatus.not_shared` 等）。删除前 grep 确认无引用。`pnpm check-i18n` 必须通过。
  **覆盖 AC**: AC-01, AC-21
  **依赖**: T030, T031, T032, T033

## Wave 4：文档与验收

- [x] **T040**: 更新文档
  **文件**: `docs/architecture/12-multi-tenant.md`（共享与继承两节）、`docs/customer-guides/多租户产品使用说明.md`（「共享给子租户」说明）、`features/v3.1.0-beta1/025-tenant-system-models/spec.md`（修订历史，写明被 F005 取代的 AC）
  **依赖**: T029, T034

- [ ] **T041**: 端到端验收（AC-01–AC-23 部分已于 2026-12-03 在 test 116 通过 16/16，脚本 `scratchpad/f005_e2e.py`，测试租户 74、75；DM8 预览未执行）
  **逻辑**: 执行 `/e2e-test features/v3.1.0/005-tenant-model-share-snapshot`。在 114 部署本分支，用非 admin 的子租户管理员账号按 plan 中的端到端 1–5 步验证；在 DM8 环境（105）上跑一次迁移脚本的预览。环境不可用时，在本节注明未验证项。
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-10, AC-13, AC-17, AC-18, AC-21, AC-23
  **依赖**: T040

- [x] **T042**: 特性级代码审查
  **逻辑**: `/sdd-code-review --base feat/3.1.0`，按报告修复 NEEDS_FIX 项。
  **依赖**: T041
  **结果**: 2026-12-04 PASS_WITH_WARNINGS，无 HIGH。已修的项见偏差记录 T042。未修的项：共享收尾失败期间按免费计费（design 坑 10）；受保护更新路径缺测试；快照测试替换了保存函数；以及若干 LOW（无用代码、重复索引、DSH 逐个查价、勾选组可访问性）。

## Wave 5：共享模型的价格副本（追加需求，spec §2.5，design 决策 10–14）

- [x] **T050**: 测试：价格副本的初始化、读取分流、子租户编辑、存量复制
  **文件**: `test/llm/test_tenant_model_pricing.py`（新）、`test/llm/test_snapshot_child_model_defaults_script.py`、`test/llm/test_model_pricing_edit.py`、`test/dsh/test_pricing_hints.py`
  **覆盖 AC**: AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30

- [x] **T051**: 实现：表和迁移
  **文件**: `bisheng/llm/domain/models/model_tenant_pricing.py`（新）、`alembic/versions/v3_1_0_f005_model_tenant_pricing.py`（新）、`core/database/tenant_filter.py`（登记租户表）
  **依赖**: T050

- [x] **T052**: 实现：初始化、读取、写入
  **文件**: `bisheng/llm/domain/pricing/tenant_pricing.py`（新）、`model_sharing_lifecycle.initialize_shared_models`（替换全部新接收方初始化调用点）、`model_pricing_repository.py`、`LLMService.read_model_pricing`、`dsh/domain/services/model.py`、`dsh/domain/services/pricing.py`、`llm/domain/pricing/service.py`
  **依赖**: T051

- [x] **T053**: 实现：升级脚本的价格步骤和升级说明
  **文件**: `scripts/snapshot_child_model_defaults.py`、`upgrade.md`
  **依赖**: T052

- [x] **T054**: 回归（2026-12-03：相关 38 个文件，分支与主检出失败集合相同，均为已有失败）：`test/llm`、`test/dsh`、`test/knowledge_unification`（模型与共享相关）与基线对比
  **依赖**: T053

- [x] **T055**: 端到端（2026-12-03 test 116，PR #2885 部署后：脚本复制 312 份价格、重复执行 0 份；非 admin 子租户管理员验收 6/6，测试租户 76。Root 改价不影响子租户只由单测覆盖，未在 116 改 Root 价格）：116 部署后重跑升级脚本；用非 admin 子租户管理员编辑共享模型价格，确认 Root 价格不变、子租户价格表与工作台倍率用副本
  **覆盖 AC**: AC-24, AC-26, AC-27, AC-30
  **依赖**: T054

---

## 实际偏差记录

（实现中出现的偏差只在这里写一行指针，论证写在 design。）

- T001：没有写临时探针测试，改为读代码核对，真实数据在 T041 验证 → design 决策 5「风险」。
- T013：整理用只删不增的 `_write_removal`，不走 `asave` → design 决策 4「写入方式」。
- T025：挂载响应里的 `model_settings_pending` 从子租户已保存的配置读出（`apending_model_slots`），不用快照函数的返回值，这样重试请求的响应也正确。
- T027：`ModelSharingStatusService` 和 `scripts/repair_model_sharing.py` 保留，只删 HTTP 接口 → design §4.2。
- T027：`test/knowledge_unification/test_model_provider_sharing_writers.py::install_sharing` 默认把设置整理换成空函数；整理本身由 `test/llm/test_child_model_snapshot.py` 覆盖。
- T028：测试放在 `test/llm/test_snapshot_child_model_defaults_script.py`，以复用快照测试的 SQLite 夹具；`test/scripts/` 目录不存在。
- T029：脚本在两种模式下都输出当前为空的槽位（未复制的设置项从已保存的行读出），重复执行时管理员仍能拿到完整清单。
- T027 补充：`GET /api/v1/llm` 新增 `root_only`，挂载弹窗用它列出全部 Root 提供方；保存清单允许包含当前已共享的停用子租户 → design 决策 2、修订记录。
- T031：确认逻辑做成 `useSharingConfirm` hook，和确认框放在同一个文件里，`ModelConfig.tsx` 保持在 600 行以内。
- T032：「去补充」按钮先切换管理视图到新租户，再打开 `?systemModel=<tab>`，定位到第一个有空项的设置。
- T052：DSH 测试替身里的模型没有 `tenant_id` 属性，读取分流按"自有模型"处理（`getattr`），不改测试替身。
- T052：`initialize_shared_models` 通过模块属性调用可见范围初始化，保留现有测试对 `shared_model_visibility.initialize_shared_model_visibility` 的替换点。
- T033：五个设置页保存后不再刷新 `system-model-settings*` 查询（诊断组件已删除，没有读取方）。
- T042（2026-12-04 `/sdd-code-review`）：存量快照改为覆盖停用租户；副本首次编辑不再对不存在的行加锁；`update_llm_server` 先保存提供方字段再保存共享；`get_one_llm` 对子租户返回价格副本；挂载重试没有勾选提供方时不查共享；F118 e2e 清理改用空的 workbench 配置 → design 修订历史 2026-12-04。
- T041（2026-12-03 test 116）：升级脚本原先复用 `repair_model_sharing.operator_identity` 自签 web token，在 `reject_legacy_web_tokens` 打开的环境被拒（`legacy_web_token_rejected`），改为 `UserPayload.init_login_user` 直接加载；脚本复制了部分设置项时漏报租户原有设置项里的空槽位，改为两部分合并报告。
