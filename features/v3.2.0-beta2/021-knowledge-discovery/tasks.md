# Tasks: 工作台 agent 自行查找知识库，用户的选择随消息传给 agent

**关联规格**: [spec.md](./spec.md) · [design.md](./design.md)
**版本**: v3.2.0-beta2

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-25 用户确认 |
| design.md | ✅ 已评审 | 2026-12-25 用户确认 |
| test-cases.md | ✅ 已生成 | 供测试参考 |
| tasks.md | ✅ 已拆解 | |
| 实现 | ✅ 完成，待用户验收 | 11 / 11 |

## 自检影响

- **受影响的检查项**：`validate.py --affected` 列出 INF-013、MDL-020、WS-001、WS-011、WS-015、WS-016、WS-018、WS-036。它们检查进程、对话和任务能否完成，步骤和通过标准不涉及知识库选择，无需修改。
- **新增的检查项**：无。知识库检索已有检查项覆盖。

## 开发模式

后端测试先行。所有路径相对 `src/backend/` 或 `src/frontend/client/src/`。测试命令：在 `src/backend` 下执行 `.venv/bin/python -m pytest <文件>`。

---

## Wave 0：复现

- [x] **T001**: 在 114 复现插入消息丢失知识库选择
  **逻辑**: 用 API 发起长回答，运行中发送带 `knowledge_space_ids` 的第二条消息，记录是否出现检索步骤。脚本保留，供 T010 对比。
  **依赖**: 无

## Wave 1：选择说明

- [x] **T002**: 选择说明的单元测试
  **文件**: `test/workstation/test_knowledge_selection.py`
  **测试**: 有知识库、标签、技能时的文本；都没有时为空；排除无权限和已删除的知识库；清除名称里的换行和尖括号；两种 `knowledge` 结构的解析；多条消息的并集
  **覆盖 AC**: AC-06, AC-09, AC-10, AC-12, AC-13, AC-14
  **依赖**: 无

- [x] **T003**: 选择说明的实现
  **文件**: `bisheng/workstation/domain/services/knowledge_selection.py`
  **逻辑**: `build_selection_note(kbs, skills, login_user)`、`selected_ids(knowledge)`、`merge_selections(messages)`。标签复用 `chat_service._knowledge_tags`，权限复用 `KnowledgeRag.afilter_usable_knowledge_ids`
  **覆盖 AC**: AC-06, AC-09, AC-10, AC-12, AC-13, AC-14
  **依赖**: T002

## Wave 2：工具

- [x] **T004**: 两个工具的单元测试
  **文件**: `test/workstation/test_knowledge_discovery_tools.py`，更新 `test_unified_tool_assembly.py`、`test_task_kb_tool_unified.py`
  **测试**: 工作台没有选择时两个工具都挂载；开放 API 不挂载列表工具并保留白名单和强制标签；无权限与不存在的说明相同；未指定 id 时拒绝；列表失败返回错误；空页且有后续时给出提示；工具说明不随选择变化
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-08, AC-18, AC-19
  **依赖**: T003

- [x] **T005**: 工具与挂载的实现
  **文件**: `chat_service.py`、`linsight/domain/services/tool_assembly.py`、`linsight/domain/task_exec.py`
  **逻辑**: `_build_knowledge_search_tool` 增加 `allow_discovery`；新增 `_build_knowledge_list_tool`；工作台渠道始终挂载
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-04, AC-08, AC-18, AC-19
  **依赖**: T004

## Wave 3：消息传递

- [x] **T006**: 消息传递的单元测试
  **文件**: `test/linsight/test_inbox_middleware.py`、`test/workstation/test_direct_run.py`、`test_run_dispatch.py`、`test_unified_run_api.py`、`test/linsight/test_planned_run_unified.py`
  **测试**: 首条消息、插入消息、日常接力、恢复运行附加各自的说明；深度研究接力取并集；缺少 `selection_note` 的旧消息正常处理；界面步骤只有正文
  **覆盖 AC**: AC-11, AC-12, AC-13, AC-14, AC-15
  **依赖**: T003

- [x] **T007**: 消息传递的实现
  **文件**: `run_dispatch.py`、`run_send.py`、`direct_run.py`、`inbox_middleware.py`、`task_exec.py`
  **约束**: worker 在读取库之前已恢复队列项里的 `tenant_id`
  **覆盖 AC**: AC-11, AC-12, AC-13, AC-14, AC-15
  **依赖**: T005, T006

## Wave 4：提示词

- [x] **T008**: 提示词与技能标注（先改测试，再改实现）
  **文件**: `linsight/domain/services/agent_factory.py`；测试 `test_kb_search_strategy_prompt.py`、`test_skill_selection_prompt.py`
  **逻辑**: 何时查找、所选优先、扩展需说明来源、委派时写明知识库和标签；工作台不再在系统提示词标注选中的技能
  **覆盖 AC**: AC-05, AC-07, AC-13, AC-16, AC-19
  **依赖**: T005

## Wave 5：前端 Client

- [x] **T009**: 步骤展示与三语文案
  **文件**: `packages/chat/src/steps/ToolCallDisplay.tsx`、`client/src/components/Linsight/Execution/{ToolRowLite.tsx,activity.ts,narration.ts}`、`packages/locales/src/shared/` 三个语言文件及其生成文件
  **逻辑**: 新工具按普通工具展示，不进入知识库检索分支
  **覆盖 AC**: AC-17
  **手动验证**: 在 114 工作台执行 TC-KBD-001、TC-KBD-014
  **依赖**: T005

## Wave 6：验证

- [x] **T010**: 114 端到端测试与评测
  **文件**: `test/e2e/test_e2e_f021_knowledge_discovery.py`
  **逻辑**: 两种模式的主路径、越权、插入消息、开放 API；评测三组用例
  **覆盖 AC**: AC-01, AC-03, AC-04, AC-05, AC-07, AC-08, AC-09, AC-11, AC-18
  **依赖**: T007, T008, T009

- [x] **T011**: 自检条目复核与特性级审查
  **逻辑**: `validate.py --affected`、`/sdd-code-review --base feat/3.2.0-beta2`
  **依赖**: T010

---

## 实际偏差记录

- **恢复运行的说明**：design 原定附在回答之后。回答会作为 `ask_user` 的结果展示给用户，因此改为单独注入一条消息。
- **`selection_note` 的规则文字**：评测发现只写在系统提示词里不够，改为写在选择说明内。

## 验证结果（2026-12-25，114，deepseek-v4.1-flash）

| 用例组 | 改动前 | 改动后 |
|---|---|---|
| 普通问题误触发知识库工具 | 0 / 20 | 0 / 10（调整提示词前的版本为 0 / 20） |
| 选定标签后漏传标签的检索 | 未测 | 0 / 21 |
| 所选知识库没有答案时扩展并找到 | 不支持 | 9 / 9 |
| 运行中选择知识库 | 已读取，但回答没有检索工具 | 同一次运行内完成检索 |

首次模型响应时间：改动前中位数 1.7 秒；改动后单独测量一次为 2.4 秒，并发测量在 1.7 至 3.0 秒之间。样本少且模型网关波动大，不能据此判断是否变慢。输入 token 未做前后对比。

选定标签一组使用的知识库 90052，向量模型密钥已失效，检索均返回错误，因此该组只检验是否带标签；带标签并命中正确文件由端到端测试检验。

端到端测试期间，一次深度研究因公司模型网关的向量接口长时间没有返回而停顿超过 5 分钟，之后自行完成。该调用不在本次改动范围内，未处理。
