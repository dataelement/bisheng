# Code Review Report

**Feature**: 应用会话标题与删除后旧链接修复

**Base**: feat/3.2.0-alpha1，`f479e40306e55f4c2542daa0b89abdc0c7052ea2`

**Date**: 2026-12-09

**Overall**: PASS_WITH_WARNINGS（本次范围无新增高风险发现）

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 1 | 0 | PASS_WITH_WARNINGS |
| Code Style | 0 | 1 | 0 | PASS_WITH_WARNINGS |
| Docs Sync | 0 | 0 | 0 | PASS |

复核范围：生成标题的全部 DAO 调用者、助手/工作流生成与轮询、重命名保存回调、软删除实现、history/info 读权限及各前端调用者、缓存初始化、共享会话只读和应用空态入口。

## 已执行验证

- 后端针对性回归：60 项通过（database/generated-title、workflow/session-title、chat_session/deleted-access、llm/optional-title）。真实 SQLite 的同步/异步 SQL 覆盖并发重命名、New Chat、删除、跨租户与缺少租户参数；延迟模型使用 Event 控制，未替换核心写入逻辑。
- 扩展后端回归：227 passed / 4 failed；修复前独立 worktree 相同选择为 207 passed / 4 failed。失败集合和原因一致，无新增失败。
- 前端：6 个 Jest 套件，61 项通过；覆盖晚到标题、同名重命名、删除、初始化/侧栏过期响应、草稿去重、缓存/未缓存旧链接、错误重试、分享与可见性拒绝。
- client lint、typecheck 全部通过；lint:prune 仅移除 1 项失效抑制，未增加冻结基线。
- locales 编译一致性和 check-i18n 通过；git diff --check 通过。
- Ruff format 通过。完整 Ruff 与修复前相同，均有 38 个既有 RUF013；除此规则外检查通过。架构守卫输出与基线一致，无新增违规。

复现命令（工作目录为各子项目）：

```sh
# backend
python -m pytest -q test/chat_session test/chat/test_assistant_stop_lifecycle.py test/database/test_session_generated_title.py test/workflow/test_workflow_session_title.py test/llm/test_optional_chat_title.py --tb=short
# frontend
pnpm --filter bishengchat lint
pnpm --filter bishengchat typecheck
node packages/locales/scripts/build.mjs --check
node scripts/check-i18n.mjs
# client
pnpm exec jest --runInBand --coverage=false --runTestsByPath src/pages/appChat/deletedConversation.test.tsx src/pages/appChat/appStreamStop.test.tsx src/pages/appChat/hooks/sidebarRequestErrors.test.tsx src/pages/appChat/visibilityAdmission.test.tsx src/pages/appChat/conversationShare.test.tsx src/pages/appChat/components/AppSidebarConvoItem.rename.test.tsx
```

本地复用了现有 Python venv 与前端依赖。停止流程的既有 Python 子进程契约测试需要 pytest 的临时配置和冷启动预加载；使用临时 PYTHON 启动器导入 test.conftest、预加载 common.chat.clients.base 后运行原脚本，未修改测试目标函数或生产权限逻辑。其余 React 场景使用正常 Jest 环境。

## 既有失败与边界

扩展回归 4 项均位于 `test/chat_session/test_moderation_continuation.py`：

1. `test_refreshed_browser_reads_owned_home_history_under_managed_target`：基线同样返回空历史，断言期望 2 条。
2. `test_workflow_input_update_uses_original_conversation_tenant`：基线同样缺少 workflow_pending_key fixture。
3. `test_workflow_title_reads_storage_owner_but_uses_execution_models`：基线的模型配置替身不接受 slots 参数，生成被可选模型兜底跳过。
4. `test_workflow_async_input_update_restores_execution_before_enqueue`：基线同样缺少 workflow_pending_key fixture。

这些现存问题未纳入本次两个修复。架构守卫在既有 common/chat/client.py 上的 RULE-1、两个既有 endpoint 上的 RULE-3 与基线完全相同；本次未添加领域/API 跨层依赖。

本地没有运行后端服务（127.0.0.1:7860 不可连接），未部署本次改动，真实环境 E2E、真实模型和 MySQL/DM8 验收未执行。SQL 使用现有 SQLModel/SQLAlchemy 通用条件，未引入方言特有语法或数据迁移。
