# 知识权限、市场管理与审计溯源修复验证

日期：2026-12-04。交付目标：`feat/3.1.0`；修复分支：`codex/fix-knowledge-market-audit-20261204`；审查基线：`8112adf5a4a160939ada228afac48f9d6be7087c`。
规格和设计来自用户已评审并确认的三项方案，见 [spec](../../features/v3.1.0/006-knowledge-market-audit-fixes/spec.md)、[design](../../features/v3.1.0/006-knowledge-market-audit-fixes/design.md)、[部署后验收用例](../../features/v3.1.0/006-knowledge-market-audit-fixes/test-cases.md)。本次没有部署或修改 116 业务数据。

## 行为与实现

1. 关闭运行人权限校验时，工作流 RAG/知识检索/Agent 和助手按创建者当前权限检索。普通库、QA、知识空间及旧选择器中真实空间均受约束；失效身份返回空，权限服务异常不降级放行。缓存工具每次检索复查；空间文件检索前后过滤。模型调用和计费仍属于运行人。
2. 管理市场只读列表、详情、版本信息、安装包下载和截图使用同一个服务端验证目标。保留 Home pin、管理员验证和 Desktop 凭据范围，写接口继续采用本人主属租户。前端开放只读详情、下载并显示说明，租户切换卸载旧视图并取消下载；返回的工作台原生资源 URL 也包含经验证的管理目标。
3. 通用历史组装批量加载当前页的引用，兼容 legacy message_id 和新关联表并去重。返回标准 citations，正文无标记、source=0 也可显示来源；知识/临时文件的旧签名 URL 不进入历史响应，预览继续走原鉴权。没有存量引用的旧消息不构造虚假来源。
4. 工作流节点、助手 tips 与市场只读说明已同步中文、英文、日文。

实现中的两项必要约束：创建者校验临时隔离 ambient permission actor，调用方个人数据收窄另行求交；助手发布阶段复用持锁的 reference_session 初始化模型，实际数据检索仍强制经过守卫。没有增加数据表、迁移或第三方依赖。

## 定向验证

| 检查 | 结果 |
| --- | --- |
| 后端权限、缓存工具同步/异步、身份撤权/停用、API actor 与个人范围交集、空间前后过滤、旧选择器、模型引用与发布事务、市场 ASGI admission、引用 Repository、普通/审计历史、分页/会话拒绝、范围清单和架构脚本 | **146 passed** |
| platform 市场交互、只读详情/下载、下载范围头和旧视图取消、引用预览与旧来源入口 | **45 passed** |
| chat 引用回放、无标记来源、引用预览 | **22 passed** |
| api-client 浏览器范围、存储/会话、错误边界 | **98 passed** |
| platform、api-client、chat lint / typecheck（逐个执行） | 通过；platform 仅有既有 BatchTagDraftDialog 的未使用 eslint-disable 告警 |
| check-i18n | 通过，无新增三语漂移 |
| Ruff check / format、git diff --check、shell 语法 | 通过 |
| Architecture Guard | 0 VIOLATION；chat_schema.py 的既有 RULE-3 迁移期告警保留 |
| 请求范围清单 | 由当前实际应用重新生成，1063 路由方法；对应注册检查通过 |

Python 使用既有 3.11 虚拟环境与 `PYTHONPATH=.`；pytest 关闭缓存写入。Node 25 测试使用 `NODE_OPTIONS=--no-experimental-webstorage`，让 jsdom 提供浏览器 Storage；否则既有引用测试会遇到不完整的 Node localStorage。前端没有因此改动生产存储逻辑。

关键测试路径：
- `test/workflow/test_knowledge_authorization_boundary.py`、`test_agent_knowledge_boundary.py`
- `test/api/test_assistant_knowledge_auth_gate.py`
- `test/knowledge/test_space_flow_retrieval.py`、`test_knowledge_file_visibility_batch.py`、`test_knowledge_file_visibility_primary_filter.py`
- `test/knowledge_unification/test_legacy_retrieval_consumers.py`、`test_kn_rag_model_admission.py`
- `test/dsh_market/test_market_management_view.py`
- `test/chat_session/test_history_citations.py`、`test_session_read_security.py`、`test_deleted_session_access.py`
- `test/citation/test_message_citation_relations.py`、`test_access_scope_tiering.py`
- `test/admin/test_request_scope_registry.py`、`test/common/test_arch_guard_path_scope.py`
- `src/pages/BuildPage/dsh/MarketArtifactDownload.test.tsx` 和市场交互测试

## 扩展回归与基线

另在隔离 worktree 的原始基线 `8112adf5a4` 执行相同既有测试文件集合，对比失败用例 ID：**无新增失败**。基线为 108 failed / 252 passed / 1 skipped，修复后的扩展运行记录为 104 failed / 271 passed / 1 skipped；后续补充的同步守卫回归也已单独纳入定向检查。

保留的 104 个失败：市场既有测试 103 个（test_market 37、test_workbench 16、test_workbench_screenshots 42、test_screenshot_browser_auth 8），以及旧助手绑定测试 1 个。市场失败主要表现为测试夹具的租户上下文与自动租户过滤不匹配，`db.refresh()` 无法在当前上下文读回其他租户记录；并未逐条改造这批旧夹具。旧助手测试仍 monkeypatch 已从模块移除的 get_reference_binding_runtime。两类均已在原始基线复现，不能宣称全套回归通过。

本次修复了直接相关旧测试的权限语义、身份与事务夹具，并让引用回填测试和空间身份测试正确恢复租户 ContextVar。架构脚本的 RULE-1 原来误判 workflow/common 为基础设施 common，现限定为 bisheng/common 和 bisheng/core，三个正反测试通过。

## SDD 代码审查

| 维度 | 结论 |
| --- | --- |
| 边界 | 缺失/停用身份、空结果、真实知识类型、分页消息范围和批量参数上限已覆盖。 |
| 权限与认证 | 普通身份撤权路径、创建者选择、API actor 覆盖和个人范围、伪造租户/Home pin、Desktop 管理拒绝均有针对性验证。 |
| 并发 | 原发布事务不新增权限查询；引用批量读取不写数据；下载复用原版本/摘要检查；旧请求取消和范围快照继续生效。 |
| 信息暴露 | 历史剥离文件签名 URL；管理读仅为验证后的目标；未写入账号、密码、令牌。 |
| 测试 | 定向检查通过，扩展无新增失败；真实 OpenFGA/向量引擎/双数据库/浏览器验收待部署后完成。 |
| 风格与架构 | 复用现有权限、检索、引用、请求包装器与共享 UI；0 新依赖、0 迁移；检查结果如上。 |
| 文档 | spec / design / tasks / QA 用例与实现一致；无用户已确认方案的业务偏差。 |

结论：**PASS_WITH_WARNINGS**。警示为既有回归失败及真实环境验收限制，无未处理的新增高风险代码发现。

## 尚未验证

没有部署 116，没有执行真实 MySQL/DM8、OpenFGA 故障注入、真实模型计费和多账号浏览器端到端验收。SQLite/替身与 ASGI 测试不能替代这些检查。安装包仅可下载原服务允许的当前版本；缺失历史来源数据不能从正文可靠恢复。
