# Tasks: 助手运行统一、技能交付、模型选择与文件上传

> 2026-12-14 用户最新确认：仅原生工具调用；既有 Calc 与问答效果优化暂缓；本轮免 DM8 实测但遵循双库规范；主 API/工作流 Worker 连接沙箱后继续功能 E2E。该口径覆盖下文历史文字协议及本轮质量/DM8 门槛。
**关联规格**：[spec.md](./spec.md)  
**技术设计**：[design.md](./design.md) D3 实现同步 / 2026-12-11  
**版本**：v3.2.0-beta1 / F004-assistant-runtime-skills  
**工作区**：`/Users/zhangguoqing/.codex/worktrees/assistant-beta1-sdd/bisheng`  
**分支/基线**：`codex/feat-3.2.0-beta1-assistant` / `8d91a3d309097531d9d1c77ee085dd541ef5b74a`

## 状态

| 步骤 | 状态 | 备注 |
| --- | --- | --- |
| spec.md | ✅ 已评审 | 2026-12-11 两项规格问题修复并复评通过；模型协作/运行规则已确认 |
| design.md | ✅ 已评审 | 用户已确认并授权修复三项缺口，复评通过后继续；D2 复评 LGTM |
| QA 参考用例 | ✅ 已生成 | 独立 QA 文档 111 条、全部待执行；不是本任务表或研发 harness 的输入 |
| tasks.md | ✅ 已拆解 | 34 个任务；按 sdd-review 的 21 项任务清单复评 LGTM，见 [tasks-review.md](./tasks-review.md) |
| 本地开发 | ✅ 已完成本地部分 | 32 / 34；各项本地证据及已有基线失败见 [local-progress.md](./validation/local-progress.md) 和 [L1](./validation/task-reviews.md) |
| 真实验收 | 已观察主链通过；整体 PARTIAL | 后端 fa005c3322、前端 3b02efc1c4，四后端角色保留沙箱接线。26 项 pytest 分批观察（真实配置 25、独立假模型批量 1）及 3 个探针通过；五个新增助手代码问题修复并现场复验。137 个工作区全部关闭、pending/error/对象为 0，原配置已恢复。补充页面矩阵及 L2 未完成；质量、既有 Calc、本轮真实 DM8 暂缓，过载忽略。T003/T034 不提前勾选，见 [恢复后验收](./validation/runtime-recovery-20261215.md) |

## 开发模式

从项目 tasks 模板开始，按六类标注：基础设施、后端 Domain、后端 API、前端 Platform、前端 Client、Worker。Wave 表示依赖阶段；同阶段仍遵守每任务的显式依赖。此文件只拆解工作，不启动并行 agent。

- 后端及 Worker Test-First：纯测试任务先于配对实现；T003 是独立基线测试，T034 是实现后的独立集成测试，没有产品实现配对。仅测试任务使用“覆盖 AC”，实现任务的“验收 AC”只说明其交付目标。
- 基础设施 T001/T002 先行，无测试配对；每个后端实现以其前置测试及必要受影响回归为完成标准，不以新测试存在就勾完成。真实图必须使用锁版本，不用假工厂替代。
- T005/T017/T019 分别拥有模型配置、知识工具组装、应用运行部分；T017/T021 分别拥有同一节点文件的知识组装和执行/输出部分。T007 建 Repository，T009/T025 只增量加入绑定/清理方法，不能整文件覆盖。
- 前端按应用分开。共享 `@bisheng/chat` 文件展示/DTO 由 T031 修改，T033 只消费；Platform 的 API assistantRuntime.ts 与 Parameter.tsx 按任务增量接线。复用现有组件、请求层及状态，不新增 Recoil。
- 测试直接依据已确认 spec 的业务结果与 D2 契约，不从 QA 用例表生成任务或脚本。不对本 Feature 内需求作“测试降级”；真实环境不可用只记录未验证。
- 共享工作树禁止 `git stash`、`git reset --hard`、`git clean`、`git checkout .` 或无路径 restore；保留他人改动。实现偏差若推翻已确认目标/决策，按 SDD Guide §3 重新确认，普通接线细节同步 design。
- 已知发布条件以 [本轮记录](./validation/native-runtime-20261214.md) 为准：真实原生模型、执行器、多节点和 MySQL 主链已有证据；质量评分暂缓，本轮免 DM8 实测。T003 保持暂缓，T034 的其他功能/页面专项未全部完成，不提前勾选。

## Tasks

### Wave 0：基础设施（无测试配对）

- [x] **T001** [基础设施 / 基础设施]：声明三张租户表及可恢复升级边界
  **文件**: `src/backend/bisheng/assistant/domain/models/runtime.py（新增）`、`src/backend/bisheng/core/database/tenant_filter.py（新增表注册）`  
  **逻辑**: 声明 assistant_skill_binding、assistant_workspace、assistant_workspace_file，字段、唯一键、路径哈希、role 及 UTC 时间按 design §4.4；使用 JsonType/LargeText 和有界索引。整表通过 model discovery/create_all，禁止在 Alembic 回填业务数据。只声明模型和租户注册，Repository 业务查询留给 T007/T009。  
  **验证/边界**: 确认 API、Celery 角色都能发现模型；检查 MySQL/DM8 DDL 可表达性。回退代码时保留新增表及字节，先停止新运行并用兼容清理流程排空，再决定物理清理；不得自动 DROP 或删除存量助手配置。T006 验证约束及租户读写，DM8 运行证据在发布回归登记。  
  **依赖**: 无  
  **完成产出**: 三表可被发现、租户过滤注册、无存量数据迁移的回退说明。

- [x] **T002** [基础设施 / 基础设施]：冻结运行 DTO、错误码和测试基础
  **文件**: `src/backend/bisheng/assistant/domain/schemas/runtime.py（新增）`、`src/backend/bisheng/common/errcode/assistant.py`、`src/backend/bisheng_langchain/gpts/tools/code_interpreter/workspace_io.py（新增，仅协议）`、`src/frontend/packages/locales/src/api_errors/{zh-Hans,en,ja}.json`、`src/backend/test/assistant/conftest.py（新增或扩展）`  
  **逻辑**: 声明受信 RunContext、文件/绑定摘要、context/上传回执、run_id/epoch 及协议能力快照 DTO；声明 ExecutorWorkspaceIO.prepare/stage_file/release 标准类型接口，不导入 bisheng。复核 10426–10430 未占用再登记三语错误；不新增模块号。提供两租户/自然人/服务账号/公开主体、可控时钟、对象存储故障和 ScriptedModel fixture，不实现产品分支。  
  **验证/边界**: 参照 design §6.1 固定兼容字段 file_name/file_url 及可选 file_id/warning/content_hash；DTO 不接受客户端 tenant/owner/source_channel 作为事实；测试只替换外部 I/O，不替换真实图组装。新增测试文件全部置于模块目录。  
  **依赖**: 无  
  **完成产出**: 后续测试可复用的明确接口、错误及最小 fixture；不创建新 YAML 开关。


### Wave 1：模型、工作区、技能及共享图

- [ ] **T003** [后端 Domain / 测试]：冻结升级前质量及兼容基线
  **当前状态**: 用户于 2026-12-14 明确本轮暂不考虑问答效果优化；历史部分样本保留，不再阻塞本轮原生工具功能验收，也不计为质量通过。
  **文件**: `src/backend/test/assistant/fixtures/runtime_regression/cases.json`、`features/v3.2.0-beta1/004-assistant-runtime-skills/validation/quality-baseline.md`  
  **逻辑**: 在隔离的旧基线 8d91a3d309097531d9d1c77ee085dd541ef5b74a 构建记录 ReAct/function call、知识鉴权/引用、业务工具、长期记忆、SQL、临时检索、批量和开放响应；冻结输入/文件、模型、温度、评分规则及原通过项。只准备和运行测试，不修改业务代码。  
  **断言/准备**: 记录构建/模型版本、评分方法、脱敏请求与结果位置；保留同样本在目标构建重跑的入口。真实模型、依赖或基线数据缺失时登记未验证，不能造评分或先宣布 AC-13 通过；目标复测由 T034 完成。  
  **覆盖 AC**: AC-13  
  **依赖**: T001, T002  
  **完成产出**: 实施前可重复的质量对比基线；不得用新图先生成的结果充当升级前基线。

- [x] **T004** [后端 Domain / 测试]：模型候选、协作与旧配置兼容测试
  **文件**: `src/backend/test/assistant/test_model_selection.py`、`src/backend/test/assistant/test_reference_upgrade.py`、`src/backend/test/llm/test_assistant_candidate_availability.py`、`src/backend/test/llm/test_assistant_llm_executor_default.py`、`src/backend/test/llm/test_assistant_management_scope.py`  
  **逻辑**: 为 T005 写失败测试：A 可选 M1/M2/M3，B 仅 M1/M2，E 无候选；已有 M3 保留、保存和运行有效，主动新增/改选只能候选。使用者 C 无 M3 可见权仍可用，删除/下线及跨租户未授权拒绝。断言候选顺序/显示名/首项和空候选新对象行为。  
  **断言/准备**: 旧 assistant_llm 仅 auto_llm 是有效默认引用；无关设置保存保留原值，旧列表投影兼容处理幂等且不动其他四类默认源。真实引用仍阻止删除；退休列表不形成假依赖。不在测试任务修改 extractor 或服务。  
  **覆盖 AC**: AC-49, AC-50, AC-51, AC-52, AC-53, AC-54, AC-55, AC-68  
  **依赖**: T001, T002  
  **完成产出**: T005 的候选/引用/运行准入回归测试。

- [x] **T005** [后端 Domain / 实现]：统一候选和运行模型准入并兼容自动优化配置
  **文件**: `src/backend/bisheng/api/services/assistant.py`、`src/backend/bisheng/llm/domain/services/default_reference_extractor.py`、`src/backend/bisheng/llm/domain/services/llm.py`、`src/backend/bisheng/llm/domain/repositories/model_selection_repository.py`、`src/backend/bisheng/llm/application/model_default.py`、`src/backend/bisheng/llm/application/model_selection.py`、`src/backend/bisheng/llm/application/assistant_reference_upgrade.py`、`src/backend/scripts/refresh_assistant_model_references.py`、`src/backend/scripts/README.md`、`features/v3.2.0-beta1/004-assistant-runtime-skills/model-reference-upgrade.md`  
  **逻辑**: 候选复用 dsh/domain/services/model_catalog.py:visible_workbench_models，未改模型不重新按编辑者候选过滤；运行按现有应用/工作流引用准入获取原 ID，保留温度、身份及 admin_selected=True，内部 streaming=True。退休 assistant_llm.llm_list 作为候选/运行依赖，保留原值仅兼容；auto_llm 存储不搬迁。通过 resource_reference.application 的既有 batch/backfill/source_sync 端口完成仅此配置源的幂等兼容投影重建，明确版本触发、失败恢复和回退，不在 Alembic/助手服务直接写其表。  
  **验证/边界**: T004 全通过。升级说明给出可执行的前置检查/重建命令、版本及脱敏证据保留；未手工重存旧配置也能运行旧助手/自动优化和删除无真实用途的旧列表模型。其他默认源、共享/继承和真实业务引用保护回归不变。  
  **验收 AC**: AC-49, AC-50, AC-51, AC-52, AC-53, AC-54, AC-55, AC-68  
  **依赖**: T004  
  **完成产出**: 候选投影、配置事务和有效模型解析可供运行服务/API 复用。

- [x] **T006** [后端 Domain / 测试]：工作区事务、文件选择与关闭竞争测试
  **文件**: `src/backend/test/assistant/test_workspace_service.py`、`src/backend/test/assistant/test_artifact_service.py`、`src/backend/test/assistant/test_runtime_contracts.py`、`src/backend/test/assistant/test_object_leases.py`  
  **逻辑**: 为 T007 写状态机和数据库集成测试：唯一 scope、主体/节点/批次隔离、正式/调试恢复、一次性作用域、空工作区无对象及不扣配额；真实 private 写入不立即发布，epoch 过期/关闭后不能更新当前指针；删除与发布采用同父锁顺序。  
  **断言/准备**: 测试 output 新增/修改优先、否则其他位置新增，排除 input/skill/temp/tool_result/history/未改旧文件及虚构文件；同路径稳定 file_id 覆盖，跨批不覆盖，格式错误保留 warning；同轮读取暂存、跨节点恢复和旧对象读取租约保护。模拟回传/SQL 发布失败，确认无可访问入口和可重试垃圾记录。  
  **覆盖 AC**: AC-31, AC-32, AC-33, AC-34, AC-37, AC-38, AC-41, AC-42, AC-43, AC-44, AC-45, AC-46, AC-47, AC-66  
  **依赖**: T001, T002  
  **完成产出**: T007 的工作区、Repository 事务及产物业务测试。

- [x] **T007** [后端 Domain / 实现]：实现持久工作区、运行私有层及产物发布
  **文件**: `src/backend/bisheng/assistant/domain/repositories/runtime_repository.py`、`src/backend/bisheng/assistant/domain/services/workspace_service.py`、`src/backend/bisheng/assistant/domain/services/artifact_service.py`、`src/backend/bisheng/assistant/domain/services/workspace_backend.py`、`src/backend/bisheng/assistant/domain/services/object_leases.py`  
  **逻辑**: 实现 WorkspaceService.begin/renew/publish/close；SQL 指针加 MinIO run 私有前缀为真相，本地仅缓存；单工作区一写运行及 epoch 栅栏，批次逐次发布；所有批量写删严格 tenant 条件。AssistantWorkspaceBackend 的列举/文本/二进制读写和运行写集合共用同一视图。ArtifactService 按 T006 规则判定并在事务成功后产生稳定 file_id；不调用会过滤格式错误文件的 get_final_result_file，也不调用日常回答快照复制。  
  **交接契约**: begin(RunContext) 返回 workspace_id/run_id/epoch；renew(token) 只续有效运行；publish(token, 本轮写集合) 原事务检查未关闭/会话未删并发布；close(workspace_id) 幂等撤销，再交清理。  
  **验证/边界**: T006 全通过；查询仅 Repository，close 先拒绝读取/发布再清理，保留墓碑至生产者退出和复扫结束；对象覆盖后等相关读/运行租约结束回收。无未请求的容量、配额或历史版本功能。API 鉴权由 T023 接线。  
  **验收 AC**: AC-31, AC-32, AC-33, AC-34, AC-37, AC-38, AC-41, AC-42, AC-43, AC-44, AC-45, AC-46, AC-47, AC-66  
  **依赖**: T006  
  **完成产出**: runtime_repository 的工作区/文件方法、权威文件视图及稳定文件描述，可供技能/执行器/上传调用。

- [x] **T008** [后端 Domain / 测试]：技能 ID 绑定、当前包和同名路径兼容测试
  **文件**: `src/backend/test/assistant/test_skill_binding_service.py（新增）`、`src/backend/test/linsight/test_assistant_skills.py（新增）`  
  **逻辑**: 为 T009 测试候选仅 enabled 租户及本人个人技能；省略保留/空数组清空，协作者保留或移除原个人 ID，不替换为同名。运行只挂载配置集合、每轮读取当前 hash，任一租户/个人停用或删除在模型调用前终止，并给四种准确名称/归属错误；使用者不需要个人可见权。  
  **断言/准备**: 用真实 SDK 及未改字节的内置 Excel/Word/PPT 元数据验证 ID 目录不按 name 去重；唯一名兼容别名，两个同名包都保留 by-id 路径，歧义无 ID 不随机选择，技能所有路径只读。包读取失败不能伪装为删除或静默忽略；记录加载 ID/hash，前端不返回包正文。  
  **覆盖 AC**: AC-16, AC-17, AC-18, AC-21, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30, AC-66  
  **依赖**: T001, T002  
  **完成产出**: T009 的绑定/技能 Owner 端口和目录中间件契约测试。

- [x] **T009** [后端 Domain / 实现]：实现精确技能绑定及 ID 目录中间件
  **文件**: `src/backend/bisheng/assistant/domain/services/skill_binding_service.py`、`src/backend/bisheng/assistant/domain/repositories/runtime_repository.py`、`src/backend/bisheng/linsight/application/assistant_skills.py`、`src/backend/bisheng/linsight/domain/repositories/assistant_skills.py`、`src/backend/bisheng/linsight/domain/services/assistant_skills.py`  
  **逻辑**: 技能 Owner 端口提供候选、验证新增绑定、解析当前运行快照、精确装载；助手服务不写技能 ORM。保存 name_snapshot/kind/原 owner，发布/复制同样验证，跨租户不复制未授权个人引用。AssistantSkillsMiddleware 按 ID 构建 skills/by-id/<id>/<name> 目录及唯一名只读别名，不走 SDK 的 name 去重，不改包字节。每轮先完整验证再装载，禁止自动挂候选和默认技能。  
  **交接契约**: list_candidates(editor, 已验证目标)；validate_new_bindings(editor, old, new)；resolve_bindings(已验证配置) 返回 ID/owner/hash 当前快照；materialize_bindings(snapshot, backend) 只挂配置集合。  
  **验证/边界**: T008 全通过；与 T007 对接只读虚拟路径和当前包快照，归属读取通过 Owner 对验证目标限定租户，运行后恢复 execution_tenant。按次代码执行 skill_id 视图由 T013 消费相同快照，不引入“最后打开技能”的全局状态。  
  **验收 AC**: AC-16, AC-17, AC-18, AC-21, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30, AC-66  
  **依赖**: T007, T008  
  **完成产出**: 候选/绑定摘要、ID 感知中间件及供 executor bridge 使用的不可变别名快照。

- [x] **T010** [后端 Domain / 测试]：真实助手图与原生工具协议测试
  **文件**: `src/backend/test/assistant/test_agent_factory.py（新增）`、`src/backend/test/assistant/test_model_protocol.py（新增）`、`src/backend/test/linsight/test_deepagents_07_compat.py`  
  **逻辑**: 为 T011 使用锁定 deepagents 0.7.39 和 langchain 1.5.0 的真实 create_agent 加 ScriptedModel，断言搭建者提示词在前、六项文件工具、无默认 ask_user/task/export/todos、日常步数上限、未知 provider 仍压缩。SDK tool_calling=True/False/缺失均使用原生工具；原生调用及配对历史、Action 文本不执行、拒绝请求不回退均覆盖。
  **断言/准备**: 断言全部路径向原模型传原生工具，图内及历史保留成对 AIMessage/ToolMessage；普通文字和 Action JSON 均不作为工具命令执行。不恢复旧执行器，不以协议回退重放工具；仍走同一 BishengLLM。只测行为，不替换图工厂为假实现。
  **覆盖 AC**: AC-01, AC-02, AC-05, AC-06, AC-07, AC-08, AC-12, AC-48, AC-68  
  **依赖**: T002  
  **完成产出**: T011 的真实图、中间件和协议失败测试。

- [x] **T011** [后端 Domain / 实现]：显式组装共享内核助手图及原生工具调用
  **文件**: `src/backend/bisheng/linsight/domain/services/agent_factory.py（增加 create_assistant_agent）`（2026-12-14 删除原文字协议适配器）
  **逻辑**: 接收已准入模型、工具、backend、提示词和预算，显式 create_agent+DeepAgentState，保留压缩、容错、步数、六文件工具、二进制保护、预算、显式技能/记忆、非法调用修复；不调用 Linsight _resolve_model 或角色包装。统一使用原 BishengLLM 的原生工具调用，不按 profile 或存量执行模式切换文字协议。
  **验证/边界**: T010 全通过；不恢复旧 AgentExecutor、不改全局 provider profile，不以旧助手列表或模型名决定能力。明确旧模型真实回归尚需 T034；最终工具/提示词测试必须同时覆盖无技能和有技能，不仅靠提示词禁用能力。  
  **验收 AC**: AC-01, AC-02, AC-05, AC-06, AC-07, AC-08, AC-12, AC-48, AC-68  
  **依赖**: T009, T010  
  **完成产出**: create_assistant_agent 及单图原生工具调用，供 T019/T021 调用。


### Wave 2：执行器、原件及完整知识结果

- [x] **T012** [后端 Domain / 测试]：三类执行器统一回传和技能执行视图测试
  **文件**: `src/backend/test/assistant/test_executor_bridge.py`、`src/backend/test/linsight/test_code_interpreter_workspace_mirror.py`、`src/backend/test/sandbox/test_container_executor_close_race.py`、`src/backend/test/sandbox/test_e2b_deliverables.py`  
  **逻辑**: 为 T013 参数化 Local/Container/E2B 的 prepare/stage_file/release；断言同轮可见、后续轮恢复、批次/readonly role、原件不覆盖、失败工具结果和 finally 释放。助手注入端口时，旧 upload_minio/sync_to_workspace/_publish_product 调用次数必须为零；无端口时保留原日常/研究行为。  
  **断言/准备**: 使用未改字节 Excel/Word/PPT 包测试固定路径；同名两个 ID 均可分别执行，歧义缺 ID 或未知 ID 在执行前失败；并发运行不共享别名。保留代码工具 python_code，skill_id 仅在助手专用实例可选。部分回传/关闭/租约过期无成功 URL 或卡片；缺执行器及脚本异常为非致命可见结果。  
  **覆盖 AC**: AC-21, AC-22, AC-23, AC-24, AC-30, AC-31, AC-39, AC-40, AC-43, AC-64, AC-66  
  **依赖**: T007, T009, T011  
  **完成产出**: T013 的三类 I/O 端口、无独立发布及按次 ID 执行契约测试。

- [x] **T013** [后端 Domain / 实现]：接入执行器私有写入端口并兼容原技能路径
  **文件**: `src/backend/bisheng/assistant/domain/services/executor_bridge.py`、`src/backend/bisheng/tool/application/assistant_executor.py`、`src/backend/bisheng_langchain/gpts/tools/code_interpreter/base_executor.py`、`src/backend/bisheng_langchain/gpts/tools/code_interpreter/e2b_executor.py`  
  **逻辑**: 由助手 bridge 注入 T002 的 ExecutorWorkspaceIO，实现 prepare/stage_file/release 和线程安全运行写集合，捕获当前 run/epoch/batch，不跨线程共享 SQL Session。Base/Local 在根文件自动搬移前走端口，Container 在 workspace_prefix 分支之前走端口，E2B 回传跳过旧 backend.write/独立产品上传。工具结果只给相对路径/指纹，发布后由 T007 生成稳定入口。助手实例可选 skill_id 校验后按次创建只读兼容目录，不更改全局 schema 或包字节。  
  **验证/边界**: T012 全通过；同轮 ls/read_file 能读取暂存字节；失效令牌不发布，只留可清理私有对象。所有分支 finally 释放，缺执行器和脚本失败保留精确提示。未注入端口的既有执行器回归通过，禁止修改其时长、交付策略或引入 bisheng_langchain 对 bisheng 的导入。  
  **验收 AC**: AC-21, AC-22, AC-23, AC-24, AC-30, AC-31, AC-39, AC-40, AC-43, AC-64, AC-66  
  **依赖**: T012  
  **完成产出**: 三类执行器统一进入助手私有层、相同路径/角色检查及每次技能别名视图。

- [x] **T014** [后端 Domain / 测试]：附件入区、预算、图片和局部失败测试
  **文件**: `src/backend/test/assistant/test_attachment_service.py`、`src/backend/test/assistant/test_openai_image_content.py`  
  **逻辑**: 为 T015 测试首条消息前 context 绑定、上游二进制原件、历史附件元数据、完整原件与 4000/15000 解析预算；约定全部类型及当前大小边界；单文件解析失败继续其他文件，原件写失败不冒充成功。  
  **断言/准备**: 按 vision 声明 True/False/缺失分别验证原图或解析；OpenAI text/image_url 顺序及远程 URL/base64 两种形式，执行原有下载/大小/类型政策且不转发平台凭据。解析/复制迟到回调携带版本，关闭后不复活；输入不可冒用其他主体/节点回执，技能另存不覆盖原件。  
  **覆盖 AC**: AC-19, AC-56, AC-57, AC-58, AC-59, AC-60, AC-61, AC-62, AC-63, AC-64, AC-65, AC-66  
  **依赖**: T002, T007  
  **完成产出**: T015 的附件处理和 OpenAI 图片输入单元/集成测试。

- [x] **T015** [后端 Domain / 实现]：实现同区附件处理及 OpenAI 图片输入适配
  **文件**: `src/backend/bisheng/assistant/domain/services/attachment_service.py（新增）`、`src/backend/bisheng/workstation/domain/services/direct_attachments.py（仅必要注入扩展）`、`src/backend/bisheng/assistant/domain/services/published_assistant_service.py（仅消息内容解析部分）`  
  **逻辑**: 复用 AttachmentIntake/WorkspaceAttachmentSource 及现有解析状态，绑定工作区 context 和真实主体；原件/解析视图放 uploads/<file_id>，采用相同类型和默认 50 MB 系统上限但不计租户工作区额度。每文件内联 4000/总计 15000，原件完整；vision 未声明按不支持处理，URL/base64 走既有下载策略。后台回调带版本和关闭检查，图结束前等待必要入区或记录失败。  
  **验证/边界**: T014 全通过；解析失败按文件收集“XX 文件无法读取，已跳过”，不阻断其他文件；新增参数不改变日常/研究原附件流程。published_assistant_service 的一次性运行/响应接线留给 T019，不在此阶段保留第二条助手运行路径。  
  **验收 AC**: AC-19, AC-56, AC-57, AC-58, AC-59, AC-60, AC-61, AC-62, AC-63, AC-64, AC-65, AC-66  
  **依赖**: T014  
  **完成产出**: 供正式/调试/节点/API 共同调用的附件服务及标准图片消息转换。

- [x] **T016** [后端 Domain / 测试]：知识权限、完整检索和分页预算回归测试
  **文件**: `src/backend/test/assistant/test_knowledge_runtime.py（新增）`、`src/backend/test/linsight/test_assistant_knowledge_budget.py（新增）`、`src/backend/test/api/test_assistant_knowledge_auth_gate.py`  
  **逻辑**: 为 T017 测试文档库、QA、知识空间和节点临时检索：knowledge_auth 开/关沿用原运行者/搭建者身份，top-k 与引用不变，完整尾部哨兵不被旧字数截断；一次超长结果先注册引用再完整转存，预览及分页能读完。  
  **断言/准备**: 参数化助手应用、节点、日常和深度研究，验证同一长结果和鉴权边界；SQL/临时文件能力保留。共享检索消费者仍需截断时仅显式选完整结果，不通过测试改全局默认。不扩大日常/研究的工具或交付规则。  
  **覆盖 AC**: AC-04, AC-09, AC-10, AC-11, AC-12  
  **依赖**: T002, T007, T011  
  **完成产出**: T017 的知识业务和真实结果预算测试。

- [x] **T017** [后端 Domain / 实现]：统一受限知识检索及完整结果预算
  **文件**: `src/backend/bisheng/api/services/assistant_agent.py`、`src/backend/bisheng/workflow/nodes/agent/agent.py`  
  **逻辑**: 复用 SearchKnowledgeBase 和已授权集合，不跳过 knowledge_auth、文档/QA/空间权限与 top-k；助手和节点显式获取完整结果，日常/研究同样移除尾部丢弃。预算中间件将完整内容以 tool_result 角色写当前 backend，引用先注册，再给预览和分页路径；保持 SQL 和临时文件工具。  
  **验证/边界**: T016 全通过；旧截断配置不再决定助手返回内容，其他调用者若需要原默认则明确保留；共享 context_budget 新分支回归日常/研究既有文件策略。T019/T021 只接线这些已就绪工具，不再次实现检索规则。  
  **验收 AC**: AC-04, AC-09, AC-10, AC-11, AC-12  
  **依赖**: T016  
  **完成产出**: 助手/节点/日常/研究共同的完整结果路径及原权限/引用语义。


### Wave 3：应用/节点业务闭环、API 与回收

- [x] **T018** [后端 Domain / 测试]：助手多入口运行、记忆及生命周期集成测试
  **文件**: `src/backend/test/assistant/test_runtime_service.py`、`src/backend/test/chat/test_assistant_history_tool_pairing.py`、`src/backend/test/chat/test_assistant_stop_lifecycle.py`、`src/backend/test/assistant/memory_support.py`、`src/backend/test/assistant/test_memory_turn.py`、`src/backend/test/assistant/test_memory_redaction.py`、`src/backend/test/assistant/test_auto_optimization_billing_loop.py`、`src/backend/test/assistant/test_creation_audit_visibility.py`、`src/backend/test/open_api/test_assistant_completion_errors.py`  
  **逻辑**: 为 T019 通过原 AssistantAgent 门面测试新服务：正式/v3 公开会话持久，调试窗口跨轮，评测/OpenAI 一次性，v2 API WS 每轮独立，即便同 chat_id 也不复用文件；每种成功/失败/取消/断连均 finally，文本历史继续按原规则。  
  **断言/准备**: 验证模型/技能全集准入先于模型调用、原温度和历史限制、记忆 begin/finish/end、引用和 tool-call/result 成对持久化、警告及结束/错误事件；仅发布后发卡片，OpenAI/助手 WS 不交付文件。execution/source/skill_owner 租户及个人/服务账号/public_v3 主体不混用，原模型计费和责任人不变。  
  **覆盖 AC**: AC-01, AC-03, AC-12, AC-21, AC-23, AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30, AC-35, AC-41, AC-42, AC-44, AC-46, AC-53, AC-54, AC-55, AC-65, AC-68  
  **依赖**: T005, T009, T011, T013, T015, T017  
  **完成产出**: T019 的应用运行及原消费者兼容测试，捕获实际序列化 JSON。

- [x] **T019** [后端 Domain / 实现]：统一应用、调试、评测和助手开放入口
  **文件**: `src/backend/bisheng/assistant/domain/services/runtime_service.py`、`src/backend/bisheng/assistant/application/runtime.py`、`src/backend/bisheng/api/services/assistant_agent.py`、`src/backend/bisheng/assistant/domain/services/published_assistant_service.py`、`src/backend/bisheng/chat_session/application/chat/`、`src/backend/bisheng/common/chat/__init__.py`、`src/backend/bisheng/open_endpoints/api/endpoints/assistant.py`、`src/backend/bisheng/public_endpoints/api/endpoints/assistant.py`、`src/backend/bisheng/api/v1/assistant.py`、`src/backend/bisheng/api/v1/chat.py`  
  **逻辑**: AssistantRuntimeService.execute 接受受信上下文，依次调用 T005 模型准入、T009 技能、T007 工作区、T015 附件、T013 工具及 T011 图；保留原记忆/历史/引用、协议和身份。由路由组合点注入 source_channel/主体及执行端口，common/chat 不新增 domain/API 反向 import，不看 chat_id 或客户端 mode 猜场景。评测/OpenAI/助手 API WS 每次运行 finally 关闭，正式/公开会话保留；OpenAI stream/nonstream 由原入口输出，均只交付文字。  
  **交接契约**: arun/astream(RunContext, messages, authorized_tools, attachments) 返回/产出兼容消息、引用、真实文件及 warning；同一实现按受信 source_channel 取持久/窗口/逐次工作区，客户端不能选择模式。  
  **验证/边界**: T018 全通过；原 AssistantAgent 仅兼容门面，无旧执行器分支。卡片/稳定文件引用在发布后持久化。停止、断连、解析/执行失败都撤销本地运行注册；共享 Root 应用读取配置后恢复执行租户。新增上传下载 API 路由归 T023，禁止在 common/core 直接导入本服务。  
  **验收 AC**: AC-01, AC-03, AC-12, AC-21, AC-23, AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30, AC-35, AC-41, AC-42, AC-44, AC-46, AC-53, AC-54, AC-55, AC-65, AC-68  
  **依赖**: T018  
  **完成产出**: 应用所有入口共用运行服务，且原协议/历史/计费边界可验证。

- [x] **T020** [后端 Domain / 测试]：节点原能力、批次交付及开放序列化测试
  **文件**: `src/backend/test/workflow/test_assistant_runtime.py`、`src/backend/test/workflow/test_agent_node_history.py`、`src/backend/test/workflow/test_agent_knowledge_boundary.py`  
  **逻辑**: 为 T021 测试原 SQL/临时检索、上游原件、批量/自定义输出键、output_user 开/关及原文本；每键新增 <key>_deliverables，逐行名+稳定鉴权地址，无产物为空字符串。两批同名不串，其他节点/会话隔离，同批次下一轮覆盖。  
  **断言/准备**: 断言回调实际 JSON 的 files 不因 exclude 丢失；未输出给用户仍有变量，OpenAPI 保留原 files 方式及服务账号主体。工作流开放会话跨轮保留，不能套用助手 API WS 一次性规则；同步桥仅在 worker 入口，不在活跃 API loop 调 asyncio.run。  
  **覆盖 AC**: AC-04, AC-19, AC-30, AC-35, AC-36, AC-37, AC-41, AC-42, AC-44, AC-65, AC-68  
  **依赖**: T019  
  **完成产出**: T021 的节点业务及所有 files 消费链测试。

- [x] **T021** [后端 Domain / 实现]：迁移助手节点并贯通逐批文件输出
  **文件**: `src/backend/bisheng/workflow/nodes/agent/agent.py`、`src/backend/bisheng/workflow/application/assistant_skills.py`、`src/backend/bisheng/workflow/application/execution_admission.py`、`src/backend/bisheng/chat_session/application/assistant_runtime.py`、`src/backend/bisheng/workflow/callback/event.py`、`src/backend/bisheng/workflow/graph/graph_state.py`、`src/backend/bisheng/workflow/graph/graph_engine.py`、`src/backend/bisheng/workflow/graph/workflow.py`、`src/backend/bisheng/worker/workflow/redis_callback.py`、`src/backend/bisheng/worker/workflow/tasks.py`、`src/backend/bisheng/api/services/workflow.py`、`src/backend/bisheng/api/services/flow.py`、`src/backend/bisheng/api/v1/workflow.py`  
  **逻辑**: 复用原节点输入解析、SQL/临时工具、记忆边界和输出键；通过受控同步桥调用 T019 同一实现。配置 skill_bindings/input_files，保留后端验证；一个节点租约下按原顺序逐批执行，每批独立 batch_key/文件视图。每输出键生成文本交付变量，原文本不变；扩展真实回调 DTO/序列化 files 及开放事件，不只动态加属性。  
  **验证/边界**: T020 全通过；节点输出用户开关只控制卡片，不控制变量；同名跨批不覆盖/不重复上轮，工作流 API 有会话归属且保持 SessionSubject。T017 的知识组装部分不被整文件覆盖。  
  **验收 AC**: AC-04, AC-19, AC-30, AC-35, AC-36, AC-37, AC-41, AC-42, AC-44, AC-65, AC-68  
  **依赖**: T020  
  **完成产出**: 助手节点完整业务闭环、原文本及稳定交付变量/files 契约。

- [x] **T022** [后端 API / 测试]：上下文、上传和稳定文件入口鉴权测试
  **文件**: `src/backend/test/assistant/test_runtime_api.py`、`src/backend/test/knowledge_unification/test_as_bindings.py`、`src/backend/test/public_endpoints/test_http_allowlist.py`  
  **逻辑**: 为 T023 对 design §6.1 全部新增接口写 API 集成测试：v1 context/attachments/heartbeat/delete/files 元数据及 Range 内容；首次上传绑定新 chat，公开上传必须原 public_execution 准入及本会话短回执，禁止任意 context/object_path；v2 工作流文件凭据及主体精确匹配。 公开 context 签发新增 v3 contexts 入口；public_v3 本身是应用级兼容主体，测试独立浏览器 guest nonce+短回执，不能只用 operator_user_id 区分访客。  
  **断言/准备**: 匿名、其他会话/租户、仅应用协作者、非调试 owner、关闭/已删除会话全部拒绝，审计/匿名 share-token 不能绕过。历史入口和覆盖后的 hash/warning 正确，流代理不返回存储签名 URL，敏感缓存 private/no-store。合法更新 skill_ids 省略/空值、候选及错误文案三语返回符合契约；无权上传和伪造字段拒绝。  
  **覆盖 AC**: AC-16, AC-18, AC-39, AC-40, AC-43, AC-44, AC-45, AC-56, AC-57, AC-58, AC-59, AC-65, AC-66, AC-67  
  **依赖**: T019, T021  
  **完成产出**: T023 的认证/授权、路由白名单及稳定文件契约测试。

- [x] **T023** [后端 API / 实现]：接线上下文、候选、上传和授权下载接口
  **文件**: `src/backend/bisheng/assistant/api/runtime.py`、`src/backend/bisheng/assistant/application/runtime.py`、`src/backend/bisheng/api/router.py`、`src/backend/bisheng/api/v1/schemas.py`、`src/backend/bisheng/public_endpoints/api/endpoints/assistant.py`、`src/backend/bisheng/open_endpoints/api/endpoints/workflow.py`、`src/backend/bisheng/chat_session/domain/chat.py`  
  **逻辑**: 实现 design §6.1 contexts/attachments/files 路径并在相应认证入口注册，路由不含 config。Endpoint 只调用应用服务，使用 v1 原 resp 包装；返回绑定摘要及同工作台模型候选。公开回执在既有会话准入组合点签发并绑定真实 public_v3 主体/应用/上下文/有效期，通过请求头使用，不授下载权。下载先验证登录或开放凭据，再验证上下文存活和精确会话读取，代理当前对象并支持 Range/当前 hash；关闭幂等。会话、公开/开放删除拥有者经应用端口触发 WorkspaceService.close。 公开 context 初始化同时下发服务器签发的 HttpOnly/SameSite 访客 nonce，回执绑定其摘要；context、票据和 nonce 必须一致，不改变原公开对话/计费身份或授予下载。  
  **交接契约**: POST /api/v1/assistant/contexts：assistant_id/workflow_id、可选 chat_id/调试意图，返回 context_id/有效期。<br>POST /api/v1/assistant/contexts/{context_id}/attachments：multipart，返回 file_id/filename/size/解析状态；回执限该上下文。<br>POST /api/v1/assistant/contexts/{context_id}/heartbeat；DELETE 同一 context：仅窗口发起者续租/关闭，关闭幂等。<br>POST /api/v3/assistant/{assistant_id}/contexts：public_execution 下创建上下文及短上传回执，设置并绑定访客 nonce；POST 同前缀 /attachments 使用请求头回执和该 nonce。<br>GET /api/v1/assistant/files/{file_id} 和 /content：相同授权，前者返回当前 hash/warning/size，后者流式/Range；无对象密钥。<br>GET /api/v2/workflow/files/{file_id}/content：workflow:invoke 凭据及 SessionSubject 精确匹配，接口错误走原开放错误映射。<br>既有详情/更新增加绑定摘要；skill_ids 省略保留、[] 清空，新增引用校验；模型 API 返回 candidates/current，均不信任客户端 owner/tenant。  
  **验证/边界**: T022 全通过；短回执不得进入 URL/日志，file_url 无 API key；服务账号不降级到 compatibility_user_id。无匿名下载、无签名 URL 重定向；旧卡片读取当前元数据。API、公开白名单和 OpenAPI 注册完整，无跨 API import；T019 已有运行分发接线不重写。  
  **验收 AC**: AC-16, AC-18, AC-39, AC-40, AC-43, AC-44, AC-45, AC-56, AC-57, AC-58, AC-59, AC-65, AC-66, AC-67  
  **依赖**: T022  
  **完成产出**: Platform/Client 可消费的完整新增 API 和文件授权/关闭入口。

- [x] **T024** [Worker / 测试]：租约回收、清理重试及租户消息测试
  **文件**: `src/backend/test/assistant/test_workspace_cleanup.py`、`src/backend/test/assistant/test_cleanup_worker.py`  
  **逻辑**: 为 T025 用可控时钟测试调试 30 秒心跳/120 秒失联租约/60 秒扫描、暂存 30 分钟、一次性 90 秒租约/30 秒续租；健康依赖下分别最迟约 180/150 秒关闭并开始回收。运行心跳不得给失联调试窗口续命。  
  **断言/准备**: Beat 派发子任务 headers.tenant_id，worker 信号恢复 ContextVar，payload/header 不一致或缺失必须拒绝且线程池执行后恢复上下文。覆盖对象删除失败重试、进程崩溃墓碑、迟到生产者复扫、停用租户遗留、共享原件仍被活动上下文引用不误删；逻辑撤销不依赖物理删除成功。  
  **覆盖 AC**: AC-43, AC-45, AC-46, AC-47, AC-66  
  **依赖**: T007, T023  
  **完成产出**: T025 的时限、跨租户拒绝及幂等回收测试。

- [x] **T025** [Worker / 实现]：注册按租户的工作区回收任务
  **文件**: `src/backend/bisheng/worker/assistant/workspace_cleanup.py`、`src/backend/bisheng/worker/__init__.py`、`src/backend/bisheng/worker/config.py`、`src/backend/bisheng/assistant/application/runtime.py`、`src/backend/bisheng/assistant/domain/services/workspace_service.py`、`src/backend/bisheng/assistant/domain/repositories/runtime_repository.py`、`src/backend/bisheng/assistant/domain/repositories/runtime_maintenance_repository.py`  
  **逻辑**: 每分钟调度，经受限系统维护只读端口只枚举有工作区/清理待办的 tenant_id（含停用租户遗留），为每租户派发带 headers.tenant_id 的子任务；复用 worker/tenant_context.py 的 before_task_publish→task_prerun→task_postrun 机制，并在任务入口校验 payload/header。严格租户上下文调用同一 close/cleanup 服务，持续清除暂存、产物及预览，保留待办/错误/墓碑和重试。  
  **验证/边界**: T024 全通过；系统枚举不向普通 API 暴露，不读业务文件正文，不跨租户批量写删。先阻断访问，等生产者终止复扫为空才完成墓碑；共享输入只有无活动引用才删。记录清理最老待办年龄/失败，不靠丢元数据假装成功；无需新增容量或超时设置。  
  **验收 AC**: AC-43, AC-45, AC-46, AC-47, AC-66  
  **依赖**: T024  
  **完成产出**: 所有生命周期的可重试自动回收及显式租户传播。


### Wave 4：Platform 与 Client 交互

- [x] **T026** [前端 Platform / 测试]：模型配置入口与协作选择组件测试
  **文件**: `src/frontend/platform/src/pages/ModelPage/manage/SystemModelConfig.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.commit.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.memory.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/AssistantOptimizationModel.test.tsx`、`src/frontend/platform/src/components/bs-comp/formFields/AssistantRuntimeSelect.test.tsx`  
  **逻辑**: 为 T027 测试退休助手模型页/字段、其他模型区原名自动优化 slot、无关保存不丢值；助手/节点新建候选与工作台同名同序/首项；空候选创建、合法历史值在 B/E 视角保留且不被误标下线，主动改选不越范围。  
  **断言/准备**: mock API 返回真实 DTO 区分 current 与 candidates，不复制候选过滤算法；覆盖三语提示、保存 payload 和原默认模型设置副作用。这里只写组件/请求契约测试，不修改组件实现。  
  **覆盖 AC**: AC-48, AC-49, AC-50, AC-51, AC-52, AC-55, AC-67  
  **依赖**: T005, T023  
  **完成产出**: T027 的模型设置和选择交互测试。

- [x] **T027** [前端 Platform / 实现]：移动自动优化入口并接入统一模型候选
  **文件**: `src/frontend/platform/src/pages/ModelPage/manage/SystemModelConfig.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/AssistantOptimizationModel.tsx`、`src/frontend/platform/src/components/bs-comp/formFields/AssistantModelSelect.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/ModelSelect.tsx`、`src/frontend/platform/src/controllers/API/assistantRuntime.ts`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/component/AssistantRuntimeItems.tsx`  
  **逻辑**: 隐藏旧助手页签和独立推理/执行/检索开关，自动优化组件移入 WorkbenchModel 其他模型区，继续用原 auto_llm slot 读写，不清空未改项。模型选择消费 T023 candidates/current，默认仅首可选项；历史合法不可见值独立保留，空候选仍能编辑/调试已有配置，主动改选仅可选集合。HTTP 只在 API 层，复用现有 Zustand/react-query 和共享组件。  
  **验证/边界**: T026 通过；在 Platform :3001 打开模型设置和同一应用，依次以 A/B/E 验证候选、保存及调试，自动优化原值在保存其他设置后仍生效。运行相关 vitest、平台 lint/typecheck；变更不混入 Client。  
  **验收 AC**: AC-48, AC-49, AC-50, AC-51, AC-52, AC-55, AC-67  
  **依赖**: T026  
  **完成产出**: 用户可见的模型设置及多人协作模型选择完整交互。

- [x] **T028** [前端 Platform / 测试]：助手和节点技能配置、上游文件与帮助测试
  **文件**: `src/frontend/platform/src/components/bs-comp/formFields/AssistantRuntimeSelect.test.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/__tests__/memorySwitch.test.tsx`、`src/frontend/platform/src/util/workflowAssistant.test.ts`  
  **逻辑**: 为 T029 测试节点分组位于知识库/工具之后、应用折叠区在右侧工具之后，搜索多选和默认空；仅获准启用候选，已选他人个人技能保留/可删且不作为可新增项。省略保留与空数组清空、同名 ID 区别，上游文件变量与原件/另存/自动执行器帮助可见。  
  **断言/准备**: 组件使用服务端摘要，不根据当前候选丢弃历史绑定或伪造 owner/kind；验证三语、新建默认和保存 payload。节点文件选择不改其他节点的参数结构；测试任务不写产品分支。  
  **覆盖 AC**: AC-14, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-67  
  **依赖**: T009, T021, T023  
  **完成产出**: T029 的技能选择及节点输入配置组件测试。

- [x] **T029** [前端 Platform / 实现]：交付助手及节点技能配置闭环
  **文件**: `src/frontend/platform/src/components/bs-comp/formFields/AssistantSkillSelect.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/Setting.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/index.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/Parameter.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/component/AssistantRuntimeItems.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/component/VarSelectItem.tsx`、`src/frontend/platform/src/controllers/API/assistantRuntime.ts`、`src/frontend/platform/src/types/assistant/index.tsx`、`src/frontend/platform/src/types/flow/index.ts`、`src/frontend/platform/src/util/workflowAssistant.ts`、`src/frontend/platform/src/util/flowCompatible.ts`、`src/frontend/platform/src/util/flowUtils.ts`、`src/frontend/platform/public/locales/{zh-Hans,en-US,ja}/{bs,flow,model}.json`  
  **逻辑**: 复用一个 @bisheng/ui 搜索多选组件，按 T028 位置与 DTO 显示；react-query 取候选，他人个人已选摘要可移除但不可新增，显示同名归属且保留原 ID。节点保存 skill_bindings/input_files，助手保存 skill_ids，默认不预选；帮助说明原件、另存、代码执行及卡片。仅更新必要业务类型和三语，不新增技能管理、视觉体系或 HTTP store。  
  **验证/边界**: T028 通过；在 Platform :3001 对 A/B 分别新增、搜索、移除、保存及重开，检查上游原件变量和帮助；同名技能不互换，未修改模型不触发改选。运行相关 vitest 和平台 lint/typecheck，Parameter.tsx 与 T027 为增量编辑，不整文件覆盖。  
  **验收 AC**: AC-14, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-67  
  **依赖**: T028  
  **完成产出**: 两类搭建入口共享规则的技能配置与上游原件输入。

- [x] **T030** [前端 Platform / 测试]：调试上下文、附件、产物卡片及共享 DTO 测试
  **文件**: `src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/TestChat.runtimeFiles.test.tsx`、`src/frontend/platform/src/test/assistantRunLogClosing.test.ts`、`src/frontend/platform/src/pages/BuildPage/flow/hooks/useAssistantDebugContexts.test.tsx`、`src/frontend/packages/chat/src/hooks/useRuntimeContext.test.tsx`、`src/frontend/packages/chat/src/components/MessageBubble.files.test.tsx`、`src/frontend/packages/chat/src/components/WorkflowFileField.test.tsx`  
  **逻辑**: 为 T031 测试每窗口 context、首次上传、30 秒心跳、pagehide/关闭/刷新撤销，消息用户附件/助手卡片和节点 output_user；合法结果发布后才出卡片，无文件不造卡，warning 保留真实文件，旧卡片先取当前 hash/warning。  
  **断言/准备**: 共享文件 DTO 的可选字段不破坏旧消息和工作流文件；失败/缺执行器/技能失效记录可见，Range/格式预览交现有预览器，不发第二份 Toast。调试协作者访问拒绝和三语提示采用 T023 错误，不在前端自认获得权限。  
  **覆盖 AC**: AC-12, AC-23, AC-25, AC-26, AC-27, AC-28, AC-30, AC-33, AC-34, AC-35, AC-38, AC-40, AC-44, AC-45, AC-56, AC-59, AC-63, AC-67  
  **依赖**: T023, T025  
  **完成产出**: T031 的 Platform 运行界面和共享文件展示兼容测试。

- [x] **T031** [前端 Platform / 实现]：接入调试上传、生命周期和统一文件展示
  **文件**: `src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/TestChat.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/RunTest.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/RunLog.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowChat/ChatPane.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/hooks/useAssistantDebugContexts.ts`、`src/frontend/platform/src/controllers/API/workflow.ts`、`src/frontend/platform/src/components/bs-comp/chatComponent/`、`src/frontend/platform/src/components/bs-comp/appChat/AssistantRuntimeAttachments.tsx`、`src/frontend/platform/src/components/bs-comp/appChat/PlatformConversationMessages.tsx`、`src/frontend/packages/chat/src/core/`、`src/frontend/packages/chat/src/components/{MessageBubble,ConversationAttachments,ConversationMessages}.tsx`、`src/frontend/packages/chat/src/hooks/useRuntimeContext.ts`、`src/frontend/packages/chat/src/index.ts`、`src/frontend/packages/api-client/src/referenceErrors.ts`、`src/frontend/packages/api-client/src/referenceErrors.test.ts`、`src/frontend/packages/locales/src/`  
  **逻辑**: 按窗口创建 context，上传与首条消息关联，关闭/刷新调用删除、异常靠租约回收；不在共享 store 复用另一窗口文件。调试及节点运行日志显示附件、技能/代码调用和产物；共享文件 DTO 加 file_id/warning/content_hash，复用现有卡片及 FilePreview，旧卡片按元数据刷新；未发布不能展示可下载成功卡。  
  **验证/边界**: T030 通过；在 Platform :3001 双窗口上传/多轮覆盖/关闭刷新/协作者复用链接逐项验证。共享 @bisheng/chat 文件只由本任务改兼容字段和展示，T033 只接 Client 业务；运行包内测试及两端受影响类型检查，不新增 Recoil 或自行写预览器。  
  **验收 AC**: AC-12, AC-23, AC-25, AC-26, AC-27, AC-28, AC-30, AC-33, AC-34, AC-35, AC-38, AC-40, AC-44, AC-45, AC-56, AC-59, AC-63, AC-67  
  **依赖**: T030  
  **完成产出**: 可真实调试上传/技能/文件交付的窗口及两端可消费的兼容展示。

- [x] **T032** [前端 Client / 测试]：正式/公开对话附件与历史文件交互测试
  **文件**: `src/frontend/client/src/pages/appChat/assistantRuntimeFiles.test.tsx`、`src/frontend/client/src/api/assistantRuntime.test.ts`、`src/frontend/client/src/pages/appChat/components/ClientMessageAttachments.runtime.test.tsx`、`src/frontend/client/src/pages/appChat/workflowMediaAttachment.test.ts`、`src/frontend/client/src/pages/appChat/appStreamStop.test.tsx`、`src/frontend/client/src/pages/appChat/appMessageStop.test.ts`  
  **逻辑**: 为 T033 测试首条消息前上传、类型/大小拒绝、公开会话本主体回执、解析部分失败及图片状态；发送/历史用户卡片、产物/格式 warning、同名覆盖刷新及关闭后不可用。已有登录、公开文字对话和旧工作流文件消息仍可显示。  
  **断言/准备**: Server state 用 react-query、窗口局部状态 useState/props，不新增 Recoil；mock 新 API 不绕过真实请求包装错误责任。匿名文件预览必须走后端拒绝，不拼永久对象 URL，不将公开上传回执变成下载权。  
  **覆盖 AC**: AC-12, AC-34, AC-35, AC-38, AC-39, AC-40, AC-56, AC-57, AC-58, AC-59, AC-62, AC-63, AC-67  
  **依赖**: T023, T031  
  **完成产出**: T033 的 Client 上传/消息/历史及授权访问组件和请求测试。

- [x] **T033** [前端 Client / 实现]：交付正式及公开助手对话附件体验
  **文件**: `src/frontend/client/src/pages/appChat/ChatInput.tsx`、`src/frontend/client/src/pages/appChat/ChatMessages.tsx`、`src/frontend/client/src/pages/appChat/useAreaText.ts`、`src/frontend/client/src/pages/appChat/useWebsocket.ts`、`src/frontend/client/src/pages/appChat/useChatHelpers.ts`、`src/frontend/client/src/pages/appChat/appChatFileUtils.ts`、`src/frontend/client/src/pages/appChat/index.tsx`、`src/frontend/client/src/pages/appChat/components/{ClientMessageAttachments,InputFiles}.tsx`、`src/frontend/client/src/api/assistantRuntime.ts`、`src/frontend/client/src/locales/{zh-Hans,en,ja}/{shared.gen,api_errors.gen}.json`  
  **逻辑**: 通过 api/request 接 T023 context/attachments/files，正式首条消息创建上下文，公开上传使用本会话短回执；保留原消息/重连/停止语义。用户消息上方附件卡片、助手逐文件卡片、警告与历史预览使用 T031 共享 DTO/组件及现有 FilePreview，当前 hash 变化使预览失效。复用现有状态，不建 Recoil，不复制 Platform 页面。  
  **验证/边界**: T032 通过；在 Client :4001 /workspace 应用列表对登录和公开入口完成上传/部分失败/多轮/历史/同名覆盖，再用无权身份请求链接验证拒绝。运行新增 jest（pnpm test:ci --runInBand 指定测试）、Client lint/typecheck；公共新增文案三语完整。  
  **验收 AC**: AC-12, AC-34, AC-35, AC-38, AC-39, AC-40, AC-56, AC-57, AC-58, AC-59, AC-62, AC-63, AC-67  
  **依赖**: T032  
  **完成产出**: 最终用户正式/公开会话的上传、历史附件和稳定交付文件消费链。


### Wave 5：真实主链和质量对比

- [ ] **T034** [后端 API / 测试]：真实业务主链、升级及质量验收
  **当前状态**: 26 项 pytest 分批观察（真实配置 25、独立假模型批量 1）及 3 个探针通过，保留各自实际 SHA 和历史失败。临时知识/原件、双节点独立调试、停止/失联、公开上传、正式多轮上传已补验；本轮五个代码缺陷修复并现场复验。后端 fa005c3322、前端 3b02efc1c4，137 个工作区全部关闭、pending/error/对象为 0，环境故障与上轮清理不再阻塞。完整 Feature 因补充页面矩阵及 L2 尚未完成保持 PARTIAL；见 [恢复后验收](./validation/runtime-recovery-20261215.md) 和 [功能索引](./validation/evidence/109-native-functional-index-20261214.json)。质量评分、既有 Calc、真实 DM8 暂缓，模型过载忽略。
  **文件**: `src/backend/test/e2e/test_e2e_assistant_runtime.py`、`src/backend/test/e2e/test_e2e_assistant_channels.py`、`src/backend/test/workflow/test_openapi_assistant_file_events.py`、`features/v3.2.0-beta1/004-assistant-runtime-skills/validation/scripts/{public_guest_probe,workflow_openapi_probe}.py`、`features/v3.2.0-beta1/004-assistant-runtime-skills/validation/main-flow.md`、`features/v3.2.0-beta1/004-assistant-runtime-skills/validation/quality-baseline.md`、`features/v3.2.0-beta1/004-assistant-runtime-skills/e2e-checklist.md`\
  **逻辑**: 直接以 spec/design 调用项目 /e2e-test，覆盖协作者保留 M3/使用者无模型技能可见权、原包脚本生成并跨轮覆盖、节点逐批变量/开放 files、正式/调试/评测/助手两类 API 生命周期和拒绝路径。用真实模型、执行器、MinIO 和两个不共本地卷的服务节点跑主链，回放 T003 冻结质量集并同规则评分。此任务只写/运行测试和记录证据，无产品实现配对。  
  **断言/准备**: 记录构建 SHA/服务角色、请求、文件 hash、旧卡片当前内容、立即撤销和最终回收的不同证据；MySQL 集成与 DM8 Linux 中央回归分别记录。前端采用本任务的独立手动主链检查及前序组件测试，不把 QA 参考文档当 harness 输入。真实条件缺失时保留未验证，不能勾选完成或把静态评审当 E2E。  
  **覆盖 AC**: AC-01, AC-03, AC-04, AC-12, AC-13, AC-22, AC-34, AC-37, AC-39, AC-40, AC-42, AC-43, AC-44, AC-45, AC-46, AC-49, AC-52, AC-53, AC-55, AC-56, AC-59, AC-62, AC-64, AC-65, AC-66, AC-67, AC-68  
  **依赖**: T003, T019, T021, T023, T025, T027, T029, T031, T033  
  **完成产出**: 真实主链及质量对比证据；缺少的发布环境检查单独交接，不混称生产验收完成。


## AC 测试任务追溯

仅索引纯测试任务，逐项列举；QA 书面参考用例没有作为输入。

| AC | 测试任务 |
| --- | --- |
| AC-01 | T010、T018、T034 |
| AC-02 | T010 |
| AC-03 | T018、T034 |
| AC-04 | T016、T020、T034 |
| AC-05 | T010 |
| AC-06 | T010 |
| AC-07 | T010 |
| AC-08 | T010 |
| AC-09 | T016 |
| AC-10 | T016 |
| AC-11 | T016 |
| AC-12 | T010、T016、T018、T030、T032、T034 |
| AC-13 | T003、T034 |
| AC-14 | T028 |
| AC-15 | T028 |
| AC-16 | T008、T022、T028 |
| AC-17 | T008、T028 |
| AC-18 | T008、T022、T028 |
| AC-19 | T014、T020、T028 |
| AC-20 | T028 |
| AC-21 | T008、T012、T018 |
| AC-22 | T012、T034 |
| AC-23 | T012、T018、T030 |
| AC-24 | T012、T018 |
| AC-25 | T008、T018、T030 |
| AC-26 | T008、T018、T030 |
| AC-27 | T008、T018、T030 |
| AC-28 | T008、T018、T030 |
| AC-29 | T008、T018 |
| AC-30 | T008、T012、T018、T020、T030 |
| AC-31 | T006、T012 |
| AC-32 | T006 |
| AC-33 | T006、T030 |
| AC-34 | T006、T030、T032、T034 |
| AC-35 | T018、T020、T030、T032 |
| AC-36 | T020 |
| AC-37 | T006、T020、T034 |
| AC-38 | T006、T030、T032 |
| AC-39 | T012、T022、T032、T034 |
| AC-40 | T012、T022、T030、T032、T034 |
| AC-41 | T006、T018、T020 |
| AC-42 | T006、T018、T020、T034 |
| AC-43 | T006、T012、T022、T024、T034 |
| AC-44 | T006、T018、T020、T022、T030、T034 |
| AC-45 | T006、T022、T024、T030、T034 |
| AC-46 | T006、T018、T024、T034 |
| AC-47 | T006、T024 |
| AC-48 | T010、T026 |
| AC-49 | T004、T026、T034 |
| AC-50 | T004、T026 |
| AC-51 | T004、T026 |
| AC-52 | T004、T026、T034 |
| AC-53 | T004、T018、T034 |
| AC-54 | T004、T018 |
| AC-55 | T004、T018、T026、T034 |
| AC-56 | T014、T022、T030、T032、T034 |
| AC-57 | T014、T022、T032 |
| AC-58 | T014、T022、T032 |
| AC-59 | T014、T022、T030、T032、T034 |
| AC-60 | T014 |
| AC-61 | T014 |
| AC-62 | T014、T032、T034 |
| AC-63 | T014、T030、T032 |
| AC-64 | T012、T014、T034 |
| AC-65 | T014、T018、T020、T022、T034 |
| AC-66 | T006、T008、T012、T014、T022、T024、T034 |
| AC-67 | T022、T026、T028、T030、T032、T034 |
| AC-68 | T004、T010、T018、T020、T034 |

## 验证与收尾要求

当前处于实施与验收阶段；按下述范围逐项验证。本地证据见 validation/local-progress.md，109 当前部署及部分真实业务证据见 validation/deployment-109.md 和 validation/model-live-20261214.md，完整验收仍未完成。

1. 后端在此工作区 `src/backend` 使用 Python 3.11、`uv sync --frozen`；每对任务先运行对应 `uv run pytest test/<模块>/test_<文件>.py`，失败后实现直到通过，再运行有实际影响的已有回归。T010/T011 必须验证真实锁版本图，不能复用主工作区旧 deepagents 0.6.12 环境。
2. 每个变更代码文件运行 `bash scripts/arch-guard.sh <绝对路径>` 并检查 VIOLATION/WARNING，不能只看退出码。Python 用项目 Ruff；前端在 workspace 运行 locale 构建/检查，分别运行 Platform `pnpm test <相关测试路径>`、Client `pnpm test:ci --runInBand <相关测试路径>` 及对应 lint/typecheck；共享 chat 包另跑其受影响测试。
3. T003 先冻结真实基线；T034 用相同模型/输入/温度/评分重测，按 spec 要求达到总体不降和原通过功能不退化。记录文件内容指纹、权限拒绝和事件 JSON，不能只看模型回复声称“成功”。
4. MySQL 事务及关闭竞态在后端集成检查验证；DM8 用方言辅助类型并在 Linux 中央发布回归提供运行记录。多节点不用共享本地卷。未具备的环境、责任归属和补验路径在 validation/main-flow.md 明确，不写成已验证。
5. 全部任务完成后按 `/sdd-code-review --base origin/feat/3.2.0-beta1` 做特性级审查，记录当时目标分支 SHA；同步 spec/design/版本契约及实际偏差。合入前的新目标差异需要复核，不以当前文档基线代替未来合入基线。
6. 本任务表的完成是约定开发/主链证据完成；全量 QA、发布部署及生产证明分别记录。当前已本地提交并集成目标线，未推送；109 的 12-11 尝试曾恢复原库/服务，12-14 已完成 SQL 修复及授权清理并部署新构建。历史转换按实际业务数据判定适用性，正常业务不依赖辅助 Coverage；原失败证据保留。

## 实际偏差记录

- 用户明确真实环境稍后提供：T010 的本地测试编码不依赖 T003 的真实模型运行；T003 保持未完成，仍是 T034 实际验收前置。质量目标不变。
- T006 的 Repository 事务检查合并到 test_workspace_service.py，避免再建镜像测试文件。
- T007 的私有写入使用 run 前缀加内容哈希，防止同一运行的迟到生产者修改已经发布的对象；见 design §4.4。

- 节点 JSON 的个人技能摘要需有服务端绑定记录，使用既有第三张绑定表的 workflow 名空间，不新增表；旧版本绑定保留，详见 design 决策 3。

- 本地完成标记表示代码、关联自动化及 L1 复核完成，不包括各任务描述中的真实页面/服务验证；这些集中由 T034 接续。用户已明确延后环境，保留原依赖与验收目标。
- T019 将所触及 ChatClient/WorkflowClient/BaseClient/ChatManager 移至 chat_session/application/chat；common 仅保留 types/utils，所有内部路由、导入与 AST 测试同步。原因及边界见 design §4.7/§8；对外 WS 路径与事件不变。
- T020/T022/T024/T026/T028 的测试按业务合并到表内实际文件；未另建同义镜像测试。T013 的 Local/Container 接线由共享 BaseExecutor 覆盖，不复制同一分支。
- 真实验收入口为 test/e2e/test_e2e_assistant_runtime.py；原无 profile 快照为 3 skipped，现扩展为 8 项。新模型首次使原七项通过；新增正式 consumer 后发现并修复首条附件绑定缺陷。新构建早期复跑遇上游过载，最新完整八项 8 passed（60.36s）；历史失败全部保留。Q01–Q04 部分对比及页面检查单列，用户确认待当前模型稳定后整批复验，T003/T034 仍待办。


### 兼容导入与夹具范围

T019 的协调器迁移同时更新以下现有测试的导入/AST 文件路径；T018 的运行夹具适配 configure_runtime/files。未借迁移重写原断言或修复无关基线业务。

`src/backend/test/admin/test_migrated_resource_boundaries.py`、`src/backend/test/assistant/memory_support.py`、`src/backend/test/assistant/test_assistant_boundary.py`、`src/backend/test/assistant/test_memory_session.py`、`src/backend/test/chat/test_assistant_history_tool_pairing.py`、`src/backend/test/chat/test_assistant_stop_lifecycle.py`、`src/backend/test/chat_session/test_moderation_continuation.py`、`src/backend/test/dsh/test_idle_workflow_activity.py`、`src/backend/test/knowledge_unification/test_as_chat_admission.py`、`src/backend/test/knowledge_unification/test_edge_chat.py`、`src/backend/test/knowledge_unification/test_wf_client_admission.py`、`src/backend/test/llm/test_optional_chat_title.py`、`src/backend/test/message/test_f017_message_session_service.py`、`src/backend/test/open_api/test_websocket_tenant_revalidation.py`、`src/backend/test/workflow/test_execution_boundary.py`、`src/backend/test/workflow/test_memory_session.py`、`src/backend/test/workflow/test_public_workflow_continuation.py`、`src/backend/test/workflow/test_security_merge_regressions.py`、`src/backend/test/workflow/test_workflow_auto_rerun_status.py`、`src/backend/test/workflow/test_workflow_offline_input.py`。

## 修订历史

| 日期 | 改动 | 依据 |
| --- | --- | --- |
| 2026-12-11 | 首次拆解 34 项，17 个纯测试任务，完整覆盖 68 条 AC；实现 0 / 34 | 用户授权修订三项设计问题、复评通过后继续测试用例与任务拆解 |
| 2026-12-11 | 任务复评 LGTM；依赖、测试先行、六类分区、租户传播及回退检查完成 | sdd-review tasks 21 项清单；没有执行开发任务 |
| 2026-12-11 | 本地部分 32 / 34 完成，D3、逐项 L1、验收/回退及证据同步；T003/T034 待环境 | 用户明确先完成本地开发；基线已有失败单列，未提交/推送/部署 |
| 2026-12-11 | 集成最新目标 41f352c098、本地复验及镜像构建完成；109 历史迁移预检受阻，原库/服务恢复 | 用户授权部署 109；T003/T034 未完成，未推送、未切换新版业务服务 |
| 2026-12-14 | 修复同迁移链三处排序规则适配遗漏，68 项回归及 MySQL 只读执行通过；按授权清理构建残留与 39 份旧附件副本，保留历史 DM 数据 | MinIO 写/读/删通过；5ee34f4362 已部署，两独立目录节点健康；T003/T034 保持未完成 |
| 2026-12-14 | 接入用户指定 gpt-6.2-sol，修复并部署首条附件过早绑定；补正式 consumer、文件覆盖、删除及持久化证据；执行旧 Q01/Q02 各三次 | 46 项回归通过；八项现场有逐项通过证据，过载失败保留；ES 已恢复且合成知识文件入库；完整质量集、Calc/页面/DM8 缺口仍待补，T003/T034 未勾选 |
| 2026-12-14 | 按授权完整校验迁移历史 DM 数据并保留原路径，恢复 ES/页面代理；补 Q01–Q04 旧新部分对比和页面检查 | 最新八项 8 passed；24 次质量调用 16 次过载，稳定后完整批次复验；55 个工作区关闭且对象清零，T003/T034 继续待办 |

## 2026-12-14 本轮执行范围修订

用户已明确授权：T010/T011 删除文字 Action 兼容，存量 ReAct 字段仅保留配置；T003 的回答质量评分暂缓，不再作为本轮 T034 功能执行的前置；既有 Calc 崩溃暂忽略，仍验证脚本失败回传与文件交付；本轮免真实 DM8 测试，但 C2 可移植开发要求不变。主 API/工作流 Worker 已接沙箱，11 个 API/Worker 用例分批通过；本地核心 203 passed。完整页面和其他专项仍待补，不将本轮结果外推为完整 T034 或整体 L2 PASS。本次修订直接来自用户本轮确认，不重复请求确认或缩减权限/生命周期断言。

后续按用户授权独立部署假模型，只替换批量模型决策。现有批量用例 1 passed，真实 Worker/沙箱/MinIO/逐键交付和拒绝断言保持，模型与容器已清理；与此前 18 项真实配置观察分列，不记作单次 19 项真实模型全绿。另修复并部署 Client 文件 envelope/multipart 问题（43f34a06a4），12 项定向回归及普通用户首条真实附件复制、刷新历史预览通过。单条真实评测两次过载，未计通过；个人/同名技能、SQL/临时知识及完整页面等仍待补，T034 保持未完成。最终 110 个工作区关闭且对象清零，详见 [最新验收](./validation/e2e-batch-and-client-20261214.md)。


## 2026-12-15 助手继续验收

按用户要求仅验证助手技能引用/加载，不扩展为技能中心回归；第三方模型过载忽略，不再作为本轮阻塞。新增同名/个人技能与四类失效五项、真实 Worker SQL 一项全部通过；SQL 数据库/只读用户和技能夹具已清理。当前 25 项 opt-in 用例有分批通过观察（真实配置 24、假模型批量 1），不记单次全绿。内置工具名称和上游文件占位翻译修复已部署到前端 8391664fa3；共享定向回归 24 passed。

109 根盘耗尽造成 MinIO/Redis 故障，临时知识、部分页面步骤及本轮正式会话/工作流/应用状态恢复尚未确认。保留清理 journal；此前 110 个关闭工作区不外推为当前清理完成。T034 仍未勾选，详见 [本轮验收](./validation/assistant-continuation-20261215.md)。


### 2026-12-15 合并检查

用户授权合并并推送最新 `feat/3.2.0-beta1`；保留 T003/T034 的现有待办状态。最新交集、参数校验和脚本时限接线及本地验证见 [合并检查](validation/merge-review-20261215.md)。本次不新增 109 部署/E2E 通过声明。


## 2026-12-16 界面、权限与分页修复

用户已确认 AC-69…AC-75 对应的七项修复方案；问题 6、7 排除。沿用 F004 现有规格的缺陷修复与已确认变更，合入前按 sdd-code-review 的七个维度检查。未把本轮定向结果计作原 T003/T034 完整验收。

自检影响：`validate.py --affected` 匹配 APP-004、APP-015、APP-016、APP-017，原因是共同引用 workflow.py。已核对它们的报告编辑、创建/上线、普通工作流对话及 LLM 单节点服务入口和配置均未改变；新增预检版本字段可选，现有自检脚本无需修改。新增缺陷回归保留在功能测试，不增加客户环境写入检查。

实现、定向测试、界面验收清单和合入审查见 validation/usability-review-20261216.md。

2026-12-17 自检影响：技能候选在打开时刷新，助手运行日志增加执行器自动绑定状态，产物卡片处理 PPT/PPTX 预览和格式告警。变更文件未匹配部署自检引用，执行器配置、鉴权下载和部署探测入口沿用现有实现。
