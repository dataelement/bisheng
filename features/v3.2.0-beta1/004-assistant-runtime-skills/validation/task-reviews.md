# L1 任务级本地审查

2026-12-11，依据 task-review skill 七项清单及任务元数据复核当时未提交实现。下文任务评审为历史快照；后续真实条件和部分检查已补齐，最新见 [恢复后验收](./runtime-recovery-20261215.md)。T003 质量按用户确认暂缓，真实 DM8 本轮豁免；T034 补充页面矩阵及整体 L2 仍未完成。全局既有 Ruff/Platform lint/旧测试基线失败见 local-progress.md，未计为本次新增通过。

共同检查：架构守卫对全部变更代码无 VIOLATION；新代码 Ruff 通过，改动旧文件与 HEAD 比较无新增 Ruff 问题。Repository 持有新 ORM 查询，服务经 Owner/application 端口调用；WS 协调器已迁出 common。设计已同步 D3。

## Task Review: T001

**任务**: [基础设施 / 基础设施]：声明三张租户表及可恢复升级边界
**类型**: 基础设施
**文件**: `src/backend/bisheng/assistant/domain/models/runtime.py（新增）`、`src/backend/bisheng/core/database/tenant_filter.py（新增表注册）`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | N/A | 此任务不适用 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: runtime_contracts + workspace SQLite；模型发现包含新模块；真实 DB 留 T034。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T002

**任务**: [基础设施 / 基础设施]：冻结运行 DTO、错误码和测试基础
**类型**: 基础设施
**文件**: `src/backend/bisheng/assistant/domain/schemas/runtime.py（新增）`、`src/backend/bisheng/common/errcode/assistant.py`、`src/backend/bisheng_langchain/gpts/tools/code_interpreter/workspace_io.py（新增，仅协议）`、`src/frontend/packages/locales/src/api_errors/{zh-Hans,en,ja}.json`、`src/backend/test/assistant/conftest.py（新增或扩展）`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | N/A | 此任务不适用 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: runtime_contracts、referenceErrors 三语 20 项、两端类型检查。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T004

**任务**: [后端 Domain / 测试]：模型候选、协作与旧配置兼容测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_model_selection.py`、`src/backend/test/assistant/test_reference_upgrade.py`、`src/backend/test/llm/test_assistant_candidate_availability.py`、`src/backend/test/llm/test_assistant_llm_executor_default.py`、`src/backend/test/llm/test_assistant_management_scope.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: model_selection、reference_upgrade、candidate_availability；原候选管理测试中的手动探测基线另记。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T005

**任务**: [后端 Domain / 实现]：统一候选和运行模型准入并兼容自动优化配置
**类型**: 实现
**文件**: `src/backend/bisheng/api/services/assistant.py`、`src/backend/bisheng/llm/domain/services/default_reference_extractor.py`、`src/backend/bisheng/llm/domain/services/llm.py`、`src/backend/bisheng/llm/domain/repositories/model_selection_repository.py`、`src/backend/bisheng/llm/application/model_default.py`、`src/backend/bisheng/llm/application/model_selection.py`、`src/backend/bisheng/llm/application/assistant_reference_upgrade.py`、`src/backend/scripts/refresh_assistant_model_references.py`、`src/backend/scripts/README.md`、`features/v3.2.0-beta1/004-assistant-runtime-skills/model-reference-upgrade.md`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T004） | 依赖 PASS
**验证证据**: T004 + auto_optimization_billing_loop；投影原生池/两次刷新、原配置不变。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T006

**任务**: [后端 Domain / 测试]：工作区事务、文件选择与关闭竞争测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_workspace_service.py`、`src/backend/test/assistant/test_artifact_service.py`、`src/backend/test/assistant/test_runtime_contracts.py`、`src/backend/test/assistant/test_object_leases.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: workspace_service、artifact_service、object_leases；未知/过期 context、删除/epoch/读写租约。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T007

**任务**: [后端 Domain / 实现]：实现持久工作区、运行私有层及产物发布
**类型**: 实现
**文件**: `src/backend/bisheng/assistant/domain/repositories/runtime_repository.py`、`src/backend/bisheng/assistant/domain/services/workspace_service.py`、`src/backend/bisheng/assistant/domain/services/artifact_service.py`、`src/backend/bisheng/assistant/domain/services/workspace_backend.py`、`src/backend/bisheng/assistant/domain/services/object_leases.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T006） | 依赖 PASS
**验证证据**: T006；权威字节恢复、不可变对象与新指针发布、关闭拒绝。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T008

**任务**: [后端 Domain / 测试]：技能 ID 绑定、当前包和同名路径兼容测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_skill_binding_service.py（新增）`、`src/backend/test/linsight/test_assistant_skills.py（新增）`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: skill_binding_service、linsight/assistant_skills；原包元数据/同名 ID/归属。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T009

**任务**: [后端 Domain / 实现]：实现精确技能绑定及 ID 目录中间件
**类型**: 实现
**文件**: `src/backend/bisheng/assistant/domain/services/skill_binding_service.py`、`src/backend/bisheng/assistant/domain/repositories/runtime_repository.py`、`src/backend/bisheng/linsight/application/assistant_skills.py`、`src/backend/bisheng/linsight/domain/repositories/assistant_skills.py`、`src/backend/bisheng/linsight/domain/services/assistant_skills.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T008） | 依赖 PASS
**验证证据**: T008 + knowledge_unification/as_bindings；空技能保存不初始化包存储。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T010

**任务**: [后端 Domain / 测试]：真实助手图与原生/文字工具协议测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_agent_factory.py（新增）`、`src/backend/test/assistant/test_model_protocol.py（新增）`、`src/backend/test/linsight/test_deepagents_07_compat.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: agent_factory、model_protocol；真实图/未知能力/流式/无工具后回退；文字前缀后 native 调用红→绿。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T011

**任务**: [后端 Domain / 实现]：显式组装共享内核助手图及协议适配
**类型**: 实现
**文件**: `src/backend/bisheng/linsight/domain/services/agent_factory.py（增加 create_assistant_agent）`、`src/backend/bisheng/linsight/domain/services/assistant_model_protocol.py（新增）`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T010） | 依赖 PASS
**验证证据**: T010 + 既有 turn_budget/tool_loop/resilience/deepagents_07_compat；原账本模型传入。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T012

**任务**: [后端 Domain / 测试]：三类执行器统一回传和技能执行视图测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_executor_bridge.py`、`src/backend/test/linsight/test_code_interpreter_workspace_mirror.py`、`src/backend/test/sandbox/test_container_executor_close_race.py`、`src/backend/test/sandbox/test_e2b_deliverables.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: executor_bridge + workspace_mirror + E2B deliverables + Container close race。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T013

**任务**: [后端 Domain / 实现]：接入执行器私有写入端口并兼容原技能路径
**类型**: 实现
**文件**: `src/backend/bisheng/assistant/domain/services/executor_bridge.py`、`src/backend/bisheng/tool/application/assistant_executor.py`、`src/backend/bisheng_langchain/gpts/tools/code_interpreter/base_executor.py`、`src/backend/bisheng_langchain/gpts/tools/code_interpreter/e2b_executor.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T012） | 依赖 PASS
**验证证据**: T012；Local/Container 共享 Base 分支、E2B 独立分支均先私有回传，旧发布策略测试。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T014

**任务**: [后端 Domain / 测试]：附件入区、预算、图片和局部失败测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_attachment_service.py`、`src/backend/test/assistant/test_openai_image_content.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: attachment_service、openai_image_content；原件、4000/15000 预算、类型/大小/图片/部分失败。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T015

**任务**: [后端 Domain / 实现]：实现同区附件处理及 OpenAI 图片输入适配
**类型**: 实现
**文件**: `src/backend/bisheng/assistant/domain/services/attachment_service.py（新增）`、`src/backend/bisheng/workstation/domain/services/direct_attachments.py（仅必要注入扩展）`、`src/backend/bisheng/assistant/domain/services/published_assistant_service.py（仅消息内容解析部分）`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T014） | 依赖 PASS
**验证证据**: T014；DirectAttachmentSource 可选策略保持旧默认；相关旧套件缺 fakeredis 单独记录。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T016

**任务**: [后端 Domain / 测试]：知识权限、完整检索和分页预算回归测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_knowledge_runtime.py（新增）`、`src/backend/test/linsight/test_assistant_knowledge_budget.py（新增）`、`src/backend/test/api/test_assistant_knowledge_auth_gate.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: knowledge_runtime、assistant_knowledge_budget、assistant_knowledge_auth_gate、agent_knowledge_boundary。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T017

**任务**: [后端 Domain / 实现]：统一受限知识检索及完整结果预算
**类型**: 实现
**文件**: `src/backend/bisheng/api/services/assistant_agent.py`、`src/backend/bisheng/workflow/nodes/agent/agent.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T016） | 依赖 PASS
**验证证据**: T016；复用既有 SearchKnowledgeBase/context_budget 的完整结果与引用能力。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T018

**任务**: [后端 Domain / 测试]：助手多入口运行、记忆及生命周期集成测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_runtime_service.py`、`src/backend/test/chat/test_assistant_history_tool_pairing.py`、`src/backend/test/chat/test_assistant_stop_lifecycle.py`、`src/backend/test/assistant/memory_support.py`、`src/backend/test/assistant/test_memory_turn.py`、`src/backend/test/assistant/test_memory_redaction.py`、`src/backend/test/assistant/test_auto_optimization_billing_loop.py`、`src/backend/test/assistant/test_creation_audit_visibility.py`、`src/backend/test/open_api/test_assistant_completion_errors.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: runtime_service、memory_turn/redaction、stop_lifecycle、OpenAI errors、creation audit、auto optimization。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T019

**任务**: [后端 Domain / 实现]：统一应用、调试、评测和助手开放入口
**类型**: 实现
**文件**: `src/backend/bisheng/assistant/domain/services/runtime_service.py`、`src/backend/bisheng/assistant/application/runtime.py`、`src/backend/bisheng/api/services/assistant_agent.py`、`src/backend/bisheng/assistant/domain/services/published_assistant_service.py`、`src/backend/bisheng/chat_session/application/chat/`、`src/backend/bisheng/common/chat/__init__.py`、`src/backend/bisheng/open_endpoints/api/endpoints/assistant.py`、`src/backend/bisheng/public_endpoints/api/endpoints/assistant.py`、`src/backend/bisheng/api/v1/assistant.py`、`src/backend/bisheng/api/v1/chat.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T018） | 依赖 PASS
**验证证据**: T018 + 145 项会话/工作流适配回归；旧 memory_session/admission 夹具基线失败另记。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T020

**任务**: [后端 Domain / 测试]：节点原能力、批次交付及开放序列化测试
**类型**: 测试
**文件**: `src/backend/test/workflow/test_assistant_runtime.py`、`src/backend/test/workflow/test_agent_node_history.py`、`src/backend/test/workflow/test_agent_knowledge_boundary.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: workflow/assistant_runtime、agent_node_history、agent_knowledge_boundary；逐键文本/文件/历史。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T021

**任务**: [后端 Domain / 实现]：迁移助手节点并贯通逐批文件输出
**类型**: 实现
**文件**: `src/backend/bisheng/workflow/nodes/agent/agent.py`、`src/backend/bisheng/workflow/application/assistant_skills.py`、`src/backend/bisheng/workflow/application/execution_admission.py`、`src/backend/bisheng/chat_session/application/assistant_runtime.py`、`src/backend/bisheng/workflow/callback/event.py`、`src/backend/bisheng/workflow/graph/graph_state.py`、`src/backend/bisheng/workflow/graph/graph_engine.py`、`src/backend/bisheng/workflow/graph/workflow.py`、`src/backend/bisheng/worker/workflow/redis_callback.py`、`src/backend/bisheng/worker/workflow/tasks.py`、`src/backend/bisheng/api/services/workflow.py`、`src/backend/bisheng/api/services/flow.py`、`src/backend/bisheng/api/v1/workflow.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T020） | 依赖 PASS
**验证证据**: T020 + 画布 context 组件；既有执行边界/continuation/离线输入/自动重跑回归。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T022

**任务**: [后端 API / 测试]：上下文、上传和稳定文件入口鉴权测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_runtime_api.py`、`src/backend/test/knowledge_unification/test_as_bindings.py`、`src/backend/test/public_endpoints/test_http_allowlist.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: runtime_api 真实 ASGI HTTP、guest nonce/receipt、跨主体/删除/关闭/Range；公开精确白名单。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T023

**任务**: [后端 API / 实现]：接线上下文、候选、上传和授权下载接口
**类型**: 实现
**文件**: `src/backend/bisheng/assistant/api/runtime.py`、`src/backend/bisheng/assistant/application/runtime.py`、`src/backend/bisheng/api/router.py`、`src/backend/bisheng/api/v1/schemas.py`、`src/backend/bisheng/public_endpoints/api/endpoints/assistant.py`、`src/backend/bisheng/open_endpoints/api/endpoints/workflow.py`、`src/backend/bisheng/chat_session/domain/chat.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T022） | 依赖 PASS
**验证证据**: T022 + 公开匿名身份/WS 拒绝回归；开放工作流精确主体文件检查。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T024

**任务**: [Worker / 测试]：租约回收、清理重试及租户消息测试
**类型**: 测试
**文件**: `src/backend/test/assistant/test_workspace_cleanup.py`、`src/backend/test/assistant/test_cleanup_worker.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: workspace_cleanup、cleanup_worker；生产者/读租约、迟到写、失败复扫、公平顺序、tenant headers。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T025

**任务**: [Worker / 实现]：注册按租户的工作区回收任务
**类型**: Worker
**文件**: `src/backend/bisheng/worker/assistant/workspace_cleanup.py`、`src/backend/bisheng/worker/__init__.py`、`src/backend/bisheng/worker/config.py`、`src/backend/bisheng/assistant/application/runtime.py`、`src/backend/bisheng/assistant/domain/services/workspace_service.py`、`src/backend/bisheng/assistant/domain/repositories/runtime_repository.py`、`src/backend/bisheng/assistant/domain/repositories/runtime_maintenance_repository.py`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | N/A | 此任务不适用 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | N/A | 此任务不适用 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T024） | 依赖 PASS
**验证证据**: T024；仅系统租户 ID 枚举、业务严格租户写删、Beat 注册、payload/header/current 一致。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T026

**任务**: [前端 Platform / 测试]：模型配置入口与协作选择组件测试
**类型**: 测试
**文件**: `src/frontend/platform/src/pages/ModelPage/manage/SystemModelConfig.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.commit.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.memory.test.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/AssistantOptimizationModel.test.tsx`、`src/frontend/platform/src/components/bs-comp/formFields/AssistantRuntimeSelect.test.tsx`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: SystemModelConfig/WorkbenchModel 4 套、AssistantOptimizationModel、AssistantRuntimeSelect。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T027

**任务**: [前端 Platform / 实现]：移动自动优化入口并接入统一模型候选
**类型**: 实现
**文件**: `src/frontend/platform/src/pages/ModelPage/manage/SystemModelConfig.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/WorkbenchModel.tsx`、`src/frontend/platform/src/pages/ModelPage/manage/tabs/AssistantOptimizationModel.tsx`、`src/frontend/platform/src/components/bs-comp/formFields/AssistantModelSelect.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/ModelSelect.tsx`、`src/frontend/platform/src/controllers/API/assistantRuntime.ts`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/component/AssistantRuntimeItems.tsx`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T026） | 依赖 PASS
**验证证据**: T026；原 auto_llm slot 独立保存、模型候选/保留值、首选及空候选。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T028

**任务**: [前端 Platform / 测试]：助手和节点技能配置、上游文件与帮助测试
**类型**: 测试
**文件**: `src/frontend/platform/src/components/bs-comp/formFields/AssistantRuntimeSelect.test.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/__tests__/memorySwitch.test.tsx`、`src/frontend/platform/src/util/workflowAssistant.test.ts`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: AssistantRuntimeSelect、memorySwitch、workflowAssistant；ID 保留/移除和新增节点参数。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T029

**任务**: [前端 Platform / 实现]：交付助手及节点技能配置闭环
**类型**: 实现
**文件**: `src/frontend/platform/src/components/bs-comp/formFields/AssistantSkillSelect.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/Setting.tsx`、`src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/index.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/Parameter.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/component/AssistantRuntimeItems.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/component/VarSelectItem.tsx`、`src/frontend/platform/src/controllers/API/assistantRuntime.ts`、`src/frontend/platform/src/types/assistant/index.tsx`、`src/frontend/platform/src/types/flow/index.ts`、`src/frontend/platform/src/util/workflowAssistant.ts`、`src/frontend/platform/src/util/flowCompatible.ts`、`src/frontend/platform/src/util/flowUtils.ts`、`src/frontend/platform/public/locales/{zh-Hans,en-US,ja}/{bs,flow,model}.json`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T028） | 依赖 PASS
**验证证据**: T028；Setting 与节点复用搜索多选、后端生成摘要；页面位置/帮助留手动清单。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T030

**任务**: [前端 Platform / 测试]：调试上下文、附件、产物卡片及共享 DTO 测试
**类型**: 测试
**文件**: `src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/TestChat.runtimeFiles.test.tsx`、`src/frontend/platform/src/test/assistantRunLogClosing.test.ts`、`src/frontend/platform/src/pages/BuildPage/flow/hooks/useAssistantDebugContexts.test.tsx`、`src/frontend/packages/chat/src/hooks/useRuntimeContext.test.tsx`、`src/frontend/packages/chat/src/components/MessageBubble.files.test.tsx`、`src/frontend/packages/chat/src/components/WorkflowFileField.test.tsx`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: TestChat.runtimeFiles、assistantRunLogClosing、useAssistantDebugContexts、useRuntimeContext、MessageBubble.files。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T031

**任务**: [前端 Platform / 实现]：接入调试上传、生命周期和统一文件展示
**类型**: 实现
**文件**: `src/frontend/platform/src/pages/BuildPage/assistant/editAssistant/TestChat.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/RunTest.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowNode/RunLog.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/FlowChat/ChatPane.tsx`、`src/frontend/platform/src/pages/BuildPage/flow/hooks/useAssistantDebugContexts.ts`、`src/frontend/platform/src/controllers/API/workflow.ts`、`src/frontend/platform/src/components/bs-comp/chatComponent/`、`src/frontend/platform/src/components/bs-comp/appChat/AssistantRuntimeAttachments.tsx`、`src/frontend/platform/src/components/bs-comp/appChat/PlatformConversationMessages.tsx`、`src/frontend/packages/chat/src/core/`、`src/frontend/packages/chat/src/components/{MessageBubble,ConversationAttachments,ConversationMessages}.tsx`、`src/frontend/packages/chat/src/hooks/useRuntimeContext.ts`、`src/frontend/packages/chat/src/index.ts`、`src/frontend/packages/api-client/src/referenceErrors.ts`、`src/frontend/packages/api-client/src/referenceErrors.test.ts`、`src/frontend/packages/locales/src/`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T030） | 依赖 PASS
**验证证据**: T030 + 共享附件/WorkflowFileField；StrictMode/迟到创建/pagehide/正式上下文保留。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T032

**任务**: [前端 Client / 测试]：正式/公开对话附件与历史文件交互测试
**类型**: 测试
**文件**: `src/frontend/client/src/pages/appChat/assistantRuntimeFiles.test.tsx`、`src/frontend/client/src/api/assistantRuntime.test.ts`、`src/frontend/client/src/pages/appChat/components/ClientMessageAttachments.runtime.test.tsx`、`src/frontend/client/src/pages/appChat/workflowMediaAttachment.test.ts`、`src/frontend/client/src/pages/appChat/appStreamStop.test.tsx`、`src/frontend/client/src/pages/appChat/appMessageStop.test.ts`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | N/A | 此任务不适用 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | N/A | 此任务不适用 |
| 4 | 数据库约定 | N/A | 此任务不适用 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | N/A | 此任务不适用 |
| 7 | 设计同步 | N/A | 此任务不适用 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 N/A | 依赖 PASS
**验证证据**: Client 六个定向套件 22 项；新上传/旧媒体/当前 metadata/停止 trace。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## Task Review: T033

**任务**: [前端 Client / 实现]：交付正式及公开助手对话附件体验
**类型**: 实现
**文件**: `src/frontend/client/src/pages/appChat/ChatInput.tsx`、`src/frontend/client/src/pages/appChat/ChatMessages.tsx`、`src/frontend/client/src/pages/appChat/useAreaText.ts`、`src/frontend/client/src/pages/appChat/useWebsocket.ts`、`src/frontend/client/src/pages/appChat/useChatHelpers.ts`、`src/frontend/client/src/pages/appChat/appChatFileUtils.ts`、`src/frontend/client/src/pages/appChat/index.tsx`、`src/frontend/client/src/pages/appChat/components/{ClientMessageAttachments,InputFiles}.tsx`、`src/frontend/client/src/api/assistantRuntime.ts`、`src/frontend/client/src/locales/{zh-Hans,en,ja}/{shared.gen,api_errors.gen}.json`  

| # | 检查项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 架构分层 | PASS | 新业务经 Owner/Repository；transport 协调器在会话 application，守卫无违规。 |
| 2 | 命名规范 | PASS | 模块/测试/服务按所属命名，AC 追溯在任务表；存量命名问题未扩散。 |
| 3 | 序列化约定 | PASS | 新 DTO 与 ORM 分开；HTTP 成功沿用 resp_200，WS/API 保留原序列化。 |
| 4 | 数据库约定 | PASS | 显式 tenant/UTC/有界索引和可移植类型；真实 MySQL/DM8 并发待 T034。 |
| 5 | 前端约定 | PASS | 使用所属应用请求层、原状态管理、共享 UI 和三语；新组件命名导出。 |
| 6 | 信息泄漏 | PASS | 输入事实经校验；文件私有代理，错误/日志不回传包密钥、对象地址或上传回执。 |
| 7 | 设计同步 | PASS | D3 已同步实际路径、数据/消息字段、模型/技能/租约、清理及已知坑。 |

**元数据验证**: 文件范围 PASS（实际路径见 tasks，兼容导入范围单独登记） | 配对测试 PASS（T032） | 依赖 PASS
**验证证据**: T032；Client 2095 strict files、lint；复用共享 hook/卡片和现有预览器。
**结果**: PASS_WITH_NOTES（本地范围；真实环境证据集中在 T034，未宣称页面/发布验收完成）。

## 未完成任务

- T003：旧、新 Q01–Q04 部分诊断及 24 次中 16 次过载保留，不能填总体基线分数。用户最新确认本轮暂缓质量评分、忽略第三方过载，文字 Action 协议退出范围；不再以这些历史项阻塞本轮功能验收。
- T034：26 项 opt-in 用例已有分批通过观察（真实配置 25、假模型批量 1），3 个独立探针通过；本轮五个代码问题修复并现场复验。137 个工作区关闭、pending/error/对象为 0，Root 五类配置及原 Office 包 hash 不变。补充页面矩阵及合入前 L2 未完成，不签发整体 L2 PASS；本轮不要求真实 DM8，质量/过载按上述用户口径处理。

2026-12-14 后续缺陷复核：首条附件在父会话落库前提前绑定导致 10427，已在共享 WorkspaceService.input_metadata 修复；已签发 pending context 只校验本主体原件，运行入口仍要求真实父会话，已绑定/删除/外人父会话继续拒绝。回归先失败后 **46 passed**，Ruff/架构守卫通过；7d8c7b3448 已部署，正式 consumer 现场通过。见 validation/model-live-20261214.md；没有改变已确认 AC 或模型运行规则。
