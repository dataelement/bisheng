# F028 与 F029 主仓开发验证记录

2026-12-30 · 分支 `feat/3.2.0-beta2-028-029-tools` · 基线 `origin/feat/3.2.0-beta2` 的 `038058bb16945d5d807faf80c45c337f06eb684b`

已在首版实现 `ea23469d25` 上做第二轮复核与修复。见[两份规格逐条结论](tools-review.md)。主仓开发和本地验证完成，环境验收 **PARTIAL**。F028 的直接证据是受控图像端点实际收到按序原件，F029 的直接证据是受控授权方核对发起人、操作与调用次数。本次没有推送、部署或修改桌面仓库。下列测试组存在交集，不能相加作为独立覆盖数。

> 以下模型能力限制的记录对应 2026-12-30 版本。2026-12-31 修订的 [F028 AC-20](028-image-generation-references/spec.md) 已取消模型名白名单。

## 可复核结果

| 组别 | 通过 | 跳过 | 失败 | 实际范围 |
|---|---:|---:|---:|---|
| 后端改动文件与路由范围 | 273 | 0 | 0 | 17 个新增或修改的测试文件与请求范围注册表。另有 9 个子测试通过 |
| 后端扩展回归 | 903 | 0 | 9 | 包含上述定向组，9 个失败项与原始基线的失败标识逐项一致 |
| 租户边界 | 78 | 0 | 0 | 依照 tenant-context-quality 的 9 个文件 |
| 自检与引导 | 965 | 14 | 0 | test/selfcheck、test/onboarding |
| 工作流 | 745 | 10 | 0 | test/workflow |
| 记忆 | 313 | 0 | 0 | test/memory |
| 开放接口 | 1169 | 0 | 0 | test/open_api 按 CI 文件排序分片，分别通过 675、494 项 |
| 共享聊天组件 | 237 | 0 | 0 | 34 套全量 |
| 管理端 | 82 | 0 | 0 | 20 套，BuildPage/tools 全目录、SelectVar、workflowImage、SharedToolSettings、TestChat.runtimeFiles、ChatPane.mcp、AssistantRuntimeAttachments 及 API/assistantRuntime |
| 应用端 | 384 | 0 | 0 | 40 套，appChat、Chat/attachments、AiChatInput、chatAccept、assistantRuntime、ConnectionsPane、applyToolDefaults、useAiChat、SettingsPage、ChatView.handoff、shareToken 及 chatApi.composerReferences |

按仓库工作流分组在本机执行的后端检查共 3270 次通过、24 次跳过，无失败。未触发远程 CI。前端共 94 套、703 项通过，类型检查、ESLint、三语构建及键一致性通过。已有 React 测试警告未作通过依据。按仓库规范执行 lint:prune 时同步清除了两条对应已删除文件的失效豁免。后端按仓库 Ruff 钩子配置检查 75 个 Python 文件，部署清单校验及副本一致性检查通过。架构守卫无违规，RULE-7 的一条警告命中 `test/workflow/test_assistant_runtime.py` 第 102 行，已与基线比对，系指向 storage.invalid 的既有 MinIO 测试占位值。路由范围清单共 1153 条，本轮新增 16 条。

## 两项关键路径

- [F028 规格与验收](028-image-generation-references/e2e-checklist.md) 覆盖 24 条验收条件的验证路径。本机 ASGI、MCP 和 HTTP 组合测试核对文件字节与顺序、旧名、读取与撤权。同步工作流重放测试用新图登记表读取旧结果，只有一次请求和一次结算。图像能力表当前仅登记 `gpt-image-2.5-flare`。自然语言选图有上下文和关键词判断，歧义、方言及多语言表达仍需实机试用。
- [F029 规格与验收](029-mcp-user-oauth/e2e-checklist.md) 覆盖 30 条验收条件的验证路径。SQLite、模拟 Redis 和受控授权方执行目录预览、凭据隔离及竞争测试。另有真实平台会话 Cookie 回调及登出验证。工作流在另一线程重建图，确认单次写入并保留已完成分支。本轮还验证了前序海报只生成和结算一次。助手内的并行工具结果在新租约中按标识恢复，受控模型继续汇总并交付暂停前的文件。尚未在真实 Celery 集群、生产模型和计费账本上验证。
- 部署前按 [OAuth 配置说明](029-mcp-user-oauth/deployment.md) 验证密钥环、人员来源、受信目标、回调及撤销时限。按 [桌面对接说明](tools-desktop-integration.md) 安排后续本地选图与同一登录会话的联调。
- 实际模型及第三方账号、浏览器操作、MySQL、DM8、真实 Redis 和对象存储、独立 Worker 切换及端到端账本仍待验证。两个 QA 表共 39 个业务用例，保持待执行状态。

## 基线对照

从上述提交以 git archive 导出独立后端副本，使用相同解释器、依赖和隔离配置复跑失败涉及的文件及计费夹具，共 49 项通过、9 项失败、6 项初始化错误。排序比较 pytest 报告中的 FAILED 行，9 项完全相同。开发分支调整已失效的计费策略与回执测试替身，解决 6 项初始化错误。下列 9 项不作豁免，也未为通过测试放宽断言。

| 测试文件 | 基线与开发分支均失败的用例 | 现场现象 |
|---|---|---|
| test/workstation/test_direct_workspace_and_skills.py | test_code_output_lands_in_conversation_workspace、test_lazy_workspace_creation、test_resume_on_other_node_restores_files | 触发 SQLite 不支持的 max_overflow、pool_timeout，运行状态断言失败 |
| test/linsight/test_agent_factory_profiles.py | test_source_table_is_for_deep_research_only | 期望的深度研究来源表缺失 |
| test/tool/test_managed_tenant_update.py | test_bulk_tool_delete_stays_with_verified_parent_t、test_tool_create_precheck_uses_all_new_functions | SQLite 测试库缺少 dsh_tool_pricing，另一个用例未抛预期的配额错误 |
| test/linsight/test_workbench_attachments.py | test_daily_file_ingest_failure_degrades_gracefully | 期望原始异常，实际返回脱敏引用 |
| test/assistant/test_linked_workflow_boundary.py | test_update_route_denied_flow_precedes_any_mutation、test_flow_post_route_does_not_persist_denied_reference | 夹具仍替换已经不存在的 get_reference_binding_runtime |

另行复跑的 OAuth 扩大组有 237 项通过和 5 项失败。其中 2 项与上表 `test_managed_tenant_update.py` 重合。其余 3 项来自 `test/tool/test_managed_tenant_readiness.py` 的 `test_global_super_cannot_consume_pending_parent`，参数分别为 tool、workflow、knowledge_library。三者均在查旧权限动作 `use` 时抛 InvalidCatalogActionError。独立基线复跑这两个文件为 3 项通过、5 项失败，标识与扩大组完全一致。两轮共 12 个不同的基线失败项。

## 代码复核

以基线为比较对象，覆盖两项功能在主仓的全部差异。以下为本地复核结论，外部环境问题须在上线前核实。

| 维度 | 高 | 中 | 低 | 证据 |
|---|---:|---:|---:|---|
| 边界 | 0 | 0 | 0 | 空绑定、缺图、模型未登记、第三方目录变更、错误回调 |
| 权限与身份 | 0 | 0 | 0 | 原主体取回、登录态、员工映射、发布与调用再校验、旧客户端拒绝 |
| 并发 | 0 | 0 | 0 | 原子占位、重复继续、续期与断开、图状态恢复、助手内多次暂停、发布修订号、投递幂等 |
| 信息泄漏 | 0 | 0 | 0 | 模型与队列字段、密钥和令牌回显、私有文件位置、回调响应 |
| 测试覆盖 | 0 | 2 | 0 | 真实服务与浏览器验收，双库和独立进程验证 |
| 代码风格 | 0 | 0 | 0 | Ruff、类型检查、ESLint、架构守卫 |
| 文档 | 0 | 0 | 0 | 设计、任务、版本契约、部署与自检、桌面协议 |

**PASS_WITH_WARNINGS**。两个中等级验证缺口分别由两份联调清单及部署说明跟踪。

## 复跑范围

后端从 `src/backend` 执行。使用 Python 3.11、仓库测试依赖和可监听本机回环端口的环境。此处共用主仓虚拟环境及锁定版本的本机缓存依赖，测试使用独立配置和临时密钥环。前端使用当前工作树冻结锁文件安装的依赖，客户端跨语言测试指定含 langchain_core 的 Python。Jest 按仓库说明禁用了未构建的可选 canvas 入口。

<details>
<summary>后端 273 项定向测试</summary>

```sh
python -m pytest -q --tb=short \
  test/dsh/test_work_capabilities.py \
  test/dsh/test_work_image.py \
  test/e2e/test_e2e_image_references.py \
  test/e2e/test_e2e_mcp_user_oauth.py \
  test/linsight/test_plan_run_tools.py \
  test/open_api/test_task_image_tool.py \
  test/selfcheck/checks/test_app.py \
  test/tool/test_image_generation.py \
  test/tool/test_mcp_oauth.py \
  test/tool/test_mcp_pending.py \
  test/tool/test_safe_http_async.py \
  test/tool/test_tool_executor_availability.py \
  test/tool/test_tool_executor_billing.py \
  test/workflow/test_image_tool.py \
  test/workflow/test_mcp_resume.py \
  test/workstation/test_image_tool_files.py \
  test/admin/test_request_scope_registry.py \
  test/workflow/test_assistant_runtime.py
```

</details>

<details>
<summary>后端 912 项扩展回归</summary>

```sh
python -m pytest -q --tb=short \
  test/tool/test_image_generation.py \
  test/tool/test_mcp_refresh_errors.py \
  test/tool/test_parse_mcp_schema_errors.py \
  test/mcp_manage \
  test/tool/test_tool_executor_permissions.py \
  test/tool/test_tool_executor_billing.py \
  test/workstation/test_unified_tool_assembly.py \
  test/workstation/test_image_attachment_workspace.py \
  test/workflow/test_assistant_runtime.py \
  test/open_api/test_task_mode_submit.py \
  test/open_api/test_task_mode_view.py \
  test/open_api/test_task_mode_endpoints.py \
  test/dsh/test_work_capabilities.py \
  test/dsh/test_capability_catalog.py \
  test/selfcheck/checks/test_app.py \
  test/workflow/test_mcp_resume.py \
  test/tool/test_mcp_pending.py \
  test/e2e/test_e2e_mcp_user_oauth.py \
  test/workflow/test_agent_node_history.py \
  test/workflow/test_execution_boundary.py \
  test/workflow/test_workflow_tasks.py \
  test/workflow/test_workflow_auto_rerun_status.py \
  test/workflow/test_public_workflow_continuation.py \
  test/celery/test_workflow_task_authorization.py \
  test/linsight/test_planned_run_unified.py \
  test/workflow/test_memory_session.py \
  test/workflow/test_memory_switch.py \
  test/workstation/test_direct_run.py \
  test/workstation/test_direct_run_open_api.py \
  test/workstation/test_direct_run_guards.py \
  test/workstation/test_direct_run_deferred.py \
  test/knowledge_unification/test_wf_client_admission.py \
  test/admin/test_request_scope_registry.py \
  test/tool/test_tool_executor_availability.py \
  test/tool/test_mcp_oauth.py \
  test/linsight/test_plan_run_tools.py \
  test/linsight/test_image_original.py \
  test/dsh/test_work_image.py \
  test/e2e/test_e2e_image_references.py \
  test/open_api/test_task_image_tool.py \
  test/workflow/test_image_tool.py \
  test/workstation/test_image_tool_files.py \
  test/assistant/test_runtime_service.py \
  test/assistant/test_workspace_service.py \
  test/assistant/test_runtime_api.py \
  test/assistant/test_runtime_contracts.py \
  test/workstation/test_daily_history_attachments.py \
  test/workstation/test_attachment_on_demand.py \
  test/workstation/test_direct_workspace_and_skills.py \
  test/workflow/test_input_node_media.py \
  test/workflow/test_input_file_pipeline.py \
  test/workflow/test_runtime_warning_delivery.py \
  test/workflow/test_security_merge_regressions.py \
  test/workflow/test_run_once_off_event_loop.py \
  test/workflow/test_browser_scope.py \
  test/workflow/test_workflow_offline_input.py \
  test/linsight/test_agent_factory_deferred.py \
  test/linsight/test_agent_factory_unattended.py \
  test/linsight/test_agent_factory_profiles.py \
  test/linsight/test_agent_factory_context_window.py \
  test/dsh/test_idle_workflow_activity.py \
  test/tool/test_managed_tenant_update.py \
  test/linsight/test_workbench_attachments.py \
  test/tool/test_safe_http_async.py \
  test/assistant/test_assistant_boundary.py \
  test/assistant/test_published_runtime_warnings.py \
  test/assistant/test_auto_tool_candidates.py \
  test/assistant/test_linked_workflow_boundary.py \
  test/workflow/test_input_form_blank_value.py \
  test/workflow/test_variable_tenant_boundary.py
```

</details>
