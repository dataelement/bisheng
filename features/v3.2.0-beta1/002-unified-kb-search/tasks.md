# Tasks: 日常模式与深度研究共用知识库检索，并提升检索效果

**关联规格**: [spec.md](./spec.md)
**版本**: v3.2.0-beta1

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-10 用户确认（含 AC-26） |
| design.md | ✅ 已评审 | 2026-12-10 用户确认 |
| tasks.md | ✅ 已拆解 | 2026-12-10 `/sdd-review tasks` 第 2 轮 LGTM |
| 实现 | ✅ 完成 | 11 / 11 完成；E2E 7/7 通过、三组评测完成（eval-report.md）；只剩 DM8 迁移验证方式待确认 |
| 代码审查 | ✅ PASS_WITH_WARNINGS | 2026-12-11 `/sdd-code-review` 第 2 轮。第 1 轮 2 个 HIGH 已修：标签解析单库失败、design.md 同步。剩余 MEDIUM：DM8 迁移未实测 |

---

## 开发模式

- 按 Wave 组织，同一 Wave 内的任务互不依赖。
- 后端任务的测试和实现放在同一个任务里，但都按先写测试（确认失败）、再写实现的顺序做。测试目录 `src/backend/test/<module>/`，在 116 上用 `~/.claude/scripts/bisheng-remote-pytest.sh` 跑，一次只跑一个 run。以改动前同一组测试作为基线，比较差异。
- 设计理由见 design.md 对应的决策，本文不重复。

---

## Tasks

### Wave 1（互不依赖）

- [x] **T001**: 检索配置项 `knowledges.agent_search`
  **文件**: `src/backend/bisheng/core/config/settings.py`，`src/backend/test/common/test_agent_search_settings.py`
  **逻辑**: 新增 `AgentKnowledgeSearchConf`，字段为 `default_top_k=10`、`max_top_k=50`、`rerank_candidate_size=50`、`tag_list_limit=100`，各字段都必须 ≥1，并校验 `default_top_k ≤ max_top_k`。挂到 `KnowledgeConf.agent_search`。
  **测试**: `test_defaults`、`test_default_above_max_rejected`
  **覆盖 AC**: AC-08、AC-09
  **依赖**: 无

- [x] **T002**: rerank 模型槽位
  **文件**: `src/backend/bisheng/llm/domain/schemas.py`，`src/backend/bisheng/llm/domain/services/default_reference_extractor.py`，`src/backend/test/llm/test_knowledge_rerank_slot.py`
  **逻辑**:
  - `KnowledgeLLMConfig` 增加 `rerank_model_id: int | None`。
  - `KNOWLEDGE_MODEL_SLOTS` 增加 `rerank_model_id`。
  - `model_default_slot_types` 对 `rerank_model_id` 返回 `{"rerank"}`。
  - 不改 `system_model_autofill`（决策 7）。
  **测试**: `test_rerank_slot_extracted`、`test_rerank_slot_projection`、`test_rerank_slot_type`、`test_autofill_does_not_register_rerank`
  **覆盖 AC**: AC-18、AC-26
  **依赖**: 无

- [x] **T003**: 深度研究保存选定标签
  **文件**: `src/backend/bisheng/linsight/domain/models/linsight_session_version.py`，`src/backend/bisheng/linsight/domain/schemas/linsight_schema.py`，`src/backend/bisheng/workstation/domain/services/chat_service.py`（构造提交 schema 的位置），`src/backend/bisheng/linsight/domain/services/workbench_impl.py`，新的 alembic 迁移，`src/backend/test/linsight/test_session_version_tag_filters.py`
  **逻辑**:
  - 会话版本增加 `knowledge_space_tag_filters`（`JsonType`，可空），alembic 只做 add column；downgrade 删除该列（只丢失选定标签，旧版本代码不读这一列）。
  - 提交 schema 增加同名字段。
  - 统一发送入口把 `ukb.knowledge_space_tag_filters` 透传下去，`workbench_impl` 写入会话版本。
  **测试**: `test_submit_carries_tag_filters`、`test_version_persists_tag_filters`
  **覆盖 AC**: AC-04、AC-15
  **依赖**: 无

- [x] **T004**: 标签解析和标签清单服务
  **文件**: `src/backend/bisheng/knowledge/domain/services/knowledge_space_tag_filter_service.py` 及其 repository，`src/backend/test/knowledge/test_tag_candidate_resolution.py`
  **逻辑**:
  - `resolve_candidate_file_ids(kb_id, kb_type, tag_names, mode, selected_tag_id) -> list[int] | None`：
    - 返回 None 表示不过滤；返回空列表表示没有文件。
    - 标签按业务对象作用域查：空间用 `KNOWLEDGE_SPACE`，文档知识库用 `KNOWLEDGE`。
    - ANY 取并集，ALL 取交集，再和选定标签的文件取交集。
  - `list_available_tags(kb_ids, limit) -> {kb_id: (names, omitted)}`：只列关联了文件的标签，按文件数从多到少排列。
  - 查询写在 repository 里（C1）。
  **测试**: `test_any_union`、`test_all_intersection`、`test_selected_tag_intersects`、`test_unknown_tag_empty`、`test_tags_scoped_by_business`、`test_tag_list_ordered_and_capped`
  **覆盖 AC**: AC-12、AC-13、AC-15、AC-16、AC-17
  **依赖**: 无

### Wave 2

- [x] **T005**: `queryChunksFromDB` 接收候选文件范围
  **文件**: `src/backend/bisheng/workstation/domain/services/workstation_service.py`，`src/backend/bisheng/workstation/domain/schemas/chat.py`，`src/backend/test/workstation/test_query_chunks_candidate_files.py`
  **逻辑**:
  - 新增入参 `candidate_file_ids: dict[int, list[int]]`，替换 `knowledge_space_tag_filters` 在检索里的用途。
  - 空间路径传给 `build_index_prefilter(candidate_file_ids=...)`；文档知识库路径用同样的 IN 表达式。
  - 某个库的候选集合为空时不检索，返回一条失败说明「该标签下没有可检索的文件」。
  **测试**: `test_space_candidates_pushed_down`、`test_large_candidate_set_still_pushed`、`test_empty_candidates_reported`、`test_permission_post_filter_still_applies`
  **覆盖 AC**: AC-14、AC-16、AC-23
  **依赖**: T004

### Wave 3

- [x] **T006**: 统一检索工具（条数、白名单、标签、rerank、元信息）
  **文件**: `src/backend/bisheng/workstation/domain/services/chat_service.py`（`_build_knowledge_search_tool`、`_resolve_user_kb_selection` 的标签清单），`src/backend/test/workstation/test_unified_kb_search_tool.py`
  **逻辑**:
  - 参数增加 `top_k`。
  - 越权 id 拒绝并说明（决策 3）。
  - 用 T004 解析标签，传给 T005。
  - 有 rerank 模型时，取前 `rerank_candidate_size` 条 rerank；失败时保持原顺序并说明（决策 6）。
  - 截断到 `top_k`。
  - 第一行输出 `retrieval_summary`。
  - 工具描述里的标签清单改用 `list_available_tags`。
  - 删除召回后的标签过滤和 `_resolve_tag_filter_file_ids`。
  **测试**: `test_default_top_k_from_settings`、`test_top_k_capped`、`test_out_of_whitelist_rejected`、`test_tags_passed_as_candidates`、`test_rerank_orders_across_kbs`、`test_rerank_failure_falls_back_with_note`、`test_no_rerank_when_unconfigured`、`test_summary_line_first`、`test_truncation_after_rerank_and_permission`、`test_rerank_reads_current_tenant_only`（子租户未配置时不 rerank）、`test_oversized_result_still_offloaded`（经 `ToolResultBudgetMiddleware` 转存，不截断）
  **覆盖 AC**: AC-03、AC-08、AC-09、AC-10、AC-11、AC-12、AC-13、AC-17、AC-19、AC-20、AC-21、AC-22、AC-26
  **依赖**: T001、T002、T004、T005

### Wave 4

- [x] **T007**: 深度研究改用统一工具
  **文件**: `src/backend/bisheng/linsight/domain/task_exec.py`，`src/backend/bisheng/linsight/domain/services/tool_loop_middleware.py`，`src/backend/bisheng/tool/domain/services/tool.py`，删除 `src/backend/bisheng/tool/domain/langchain/linsight_knowledge.py`，`src/backend/test/linsight/test_task_kb_tool_unified.py`；迁移或删除 `test/linsight/test_linsight_knowledge*.py`
  **逻辑**:
  - 新增 `_build_task_knowledge_tool(session_model)`，三条路径（新开、继续、恢复）都调它。传入选定标签、`citation_scope`、`image_registry`、`kb_image_stage`。
  - 删掉 `_build_agent_input` 的知识库块（决策 8）。
  - `tool_loop_middleware` 改用新工具名（坑 8）。
  - `get_linsight_tools` 的 `tool_key` 改成新名字（坑 9）。
  - 删除 `init_linsight_tools` 和旧工具。
  **测试**: `test_three_paths_bind_same_tool`、`test_selected_tag_reaches_tool`、`test_no_kb_no_tool`、`test_resume_from_pre_upgrade_checkpoint`、`test_partial_result_salvages_kb_results`
  **覆盖 AC**: AC-01、AC-02、AC-04、AC-06、AC-07
  **依赖**: T003、T006

- [x] **T008**: 检索策略提示词，工具名收敛为一个
  **文件**: `src/backend/bisheng/linsight/domain/services/agent_factory.py`，`src/backend/test/linsight/test_kb_search_strategy_prompt.py`
  **逻辑**:
  - `_KB_TOOL_NAMES` 收敛为 `search_knowledge_bases`。
  - 新增 `_kb_search_strategy_lines(kb_tool)`，direct、planned 和子代理模板共用（替换模板第 100 行）。
  - 删掉「委派时写 knowledge_id」的规则。
  - 提示词只在工具绑定时出现。
  **测试**: `test_strategy_in_direct_planned_researcher`、`test_no_kb_no_strategy`、`test_no_knowledge_id_delegate_rule`
  **覆盖 AC**: AC-24、AC-25
  **依赖**: T007

- [x] **T009**: 平台知识库模型设置增加 rerank 选项
  **文件**: `src/frontend/platform/src/pages/ModelPage/manage/tabs/KnowledgeModel.tsx`，`SystemModelConfig.tsx`，`knowledgeModelValidation.ts`，platform 的三语 locale
  **逻辑**: 传入现有的 `rerank` 选项列表；新增一个可清空的 `ModelSelect`，提交和回显都用 `rerank_model_id`；下线或已删除的模型按现有的 unavailable 处理方式提示。
  **测试**: 更新 `knowledgeModelValidation.test.ts` 和 `systemModelSaveSource.test.tsx`
  **覆盖 AC**: AC-18
  **手动验证**: 打开平台「模型 → 系统模型设置 → 知识库模型」，下拉框只列出 rerank 模型；保存后刷新，选中的值仍在；清空后保存成功。
  **依赖**: T002

- [x] **T010**: client 检索卡片兼容元信息行
  **文件**: `src/frontend/client/src/components/Chat/Messages/ToolCallDisplay.tsx`（`normaliseKnowledgeResults`），对应测试
  **逻辑**: 跳过不带 `<knowledge_base_id>` 和 `<file_title>` 的 `retrieval_summary` 行，不生成空白卡片。
  **测试**: 新增「带 summary 行时卡片数不变」的单元测试
  **覆盖 AC**: AC-05
  **依赖**: T006

### Wave 5

- [x] **T011**: E2E 和评测
  **文件**: `src/backend/test/e2e/test_e2e_f002_unified_kb_search.py`，`features/v3.2.0-beta1/002-unified-kb-search/eval-report.md`
  **逻辑**:
  - 按 `/e2e-test` 覆盖 TC-UKS-001/002/003/008/010/013/014。
  - 116 上跑 `tools/taskmode_eval` core 三组（基线、统一工具、统一工具加 rerank），每组 `--repeat 3`。
  - 根据结果定 `default_top_k` 和 `rerank_candidate_size` 的最终值，回写 design 决策 4、6。
  - 新增的 alembic 迁移在 105（DM8）上跑一次。
  **覆盖 AC**: 全部
  **依赖**: T007、T008、T009、T010

---

## 实际偏差记录

（实现时填写，只写一行指针，论证写进 design.md）

- T005：`KnowledgeSpaceTagFilterService.build_index_prefilter` 已无调用方，删除；空范围的失败说明常量为 `workstation_service.NO_SCOPED_FILES_ERROR`。
- T006：标签清单改用 `_knowledge_tags`，在构建工具时读取；`_resolve_user_kb_selection` 不再聚合标签，知识库字典由 `_knowledge_bases_info` 生成，两种模式共用。
- T007：深度研究的引用句柄走 `daily_citation.handles_for_chunks`，该函数同时接受 `LinsightCitationScope`（异步 `record_seen`，句柄关闭或分配失败时保留原始标识，见 design §5）；citation scope 的创建移到 `_run_citation_scope`，工具和 agent 共用一个实例。
- T007：`assemble_partial_result` 同时认新旧工具名，兼容升级前暂停的任务（`test_resume_from_pre_upgrade_checkpoint`）；`LinsightWorkbenchImpl.prepare_knowledge_list` 已无调用方，删除。
- T007：旧测试 `test_linsight_knowledge.py` 只保留选库用例，改名为 `test_task_kb_selection.py`；`test_linsight_knowledge_citations.py`、`test_linsight_knowledge_hybrid.py` 删除，断言迁到统一工具测试。
- T010：client `narration.ts` 的内部工具正则同时匹配 `search_knowledge_base(s)`。
- 回归验证（2026-12-10，116）：全量 run 两次都因 116 内存不足有 worker 被 OOM 杀掉（基线停在 41%），改为只对比含失败用例的 134 个文件，基线与分支同批运行。分支独有的失败只有两条（`test_unified_citation_image_memory` 仍用旧工具名、`test_unified_tool_assembly` 的假 `queryChunksFromDB` 不收新参数），已修；复跑后两边失败集合一致。`test_personal_skill_store.py` 的参数化 ID 含 zip 时间戳，xdist 收集不一致，排除在对比外。
- T011（2026-12-11）：改动从 8d91a3d309 移到 feat/3.2.0-beta1 @ 5516f1d57d（worktree `bisheng-wt-kbsearch2`），迁移 `down_revision` 改挂 `v320b1_f001_onboarding_selfcheck`，否则会和 F001 的迁移分成两个 head。
- T011：评测和 E2E 改在 114 上跑，没用 116。116 是共享的 release 测试环境，不能部署未提交的分支。评测只跑选了知识空间的 5 条用例（C01、C02、C03、E03、E01），其余 core 用例不调用检索工具。转存次数无法从日志里单独识别，没有统计。见 eval-report.md。
- T011：beta1 的登录不再接受不带浏览器 Origin 头的 `/user/login`（返回 426 / 10662），平台 token 只认 Bearer。为此改了两处：`test/e2e/helpers/auth.py` 的 `login` 遇到 426 时改走 `/auth/login`（client_id=bisheng-desktop），`auth_headers` 同时带 Bearer 和旧 Cookie；`tools/taskmode_eval/setup_env.py` 做了同样的登录回退，并补上 `X-Management-Tenant` 请求头，上传改用 `uploads` 加 `upload_context` 的新接口。
- T011：DM8 迁移没有在 105 上实际跑，因为 105 现在跑的是客户 cofco 线。本迁移只给已有表加一个可空 JSON 列，带注释，同样写法的 `op.add_column` 以前在 105 上跑通过（v2_5_0_f001_multi_tenant、v2_5_0_f003_user_group、f114 的 JsonType 列），以此作为依据。这个替代做法待用户确认。

