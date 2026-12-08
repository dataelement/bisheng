# 权限配置五项缺陷修复与验证

- 日期：2026-12-04（Asia/Taipei）
- 基线：`origin/feat/3.1.0`，`e4ed8d886e`
- 分支：`codex/fix-permission-config-20261204`
- 流程：现有行为修复，采用 hotfix track；无数据库结构变更。

## 修复结果

| 问题 | 修复行为 | 主要回归证据 |
|---|---|---|
| 权限配置列表乱序 | 按模型在已发布目录中的最早创建时间升序排列，同时间按首次行 ID 稳定排序；新建模型位于末尾，后续发布保持顺序 | SQL Catalog 连续创建、发布两个反字典序 key；未发布草稿不干扰顺序 |
| 风险等级按钮文案 | 中文“恢复默认”，同步英文、日文 | 三语键检查与权限文案测试 |
| 恢复错误地回到上次保存状态 | 恢复内置等级和启用状态，继续使用既有确认/影响分析/发布流程；已保存配置偏离默认值时按钮仍可用 | 已保存非默认配置恢复、确认草稿差异、取消后重新打开 |
| 删除模型显示通用错误 | 后端保留 `25004` 并返回授权引用或投影残留原因；前端按原因显示对应提示，授权计数不重复计算 source/tuple | ACTIVE/PENDING/失败 Grant 引用、残留、HTTP 响应字段、旧后端响应兼容 |
| 重选当前授权模型报 500 | 前端直接跳过重复选择；后端在权限和版本校验后跳过同模型来源迁移 | 重选不发请求，切换其他模型正常；启用/停用模型、过期来源版本、同模型与真实迁移混合批次 |

后端直接收到同模型 MOVE 时，授权 source 的版本和来源 tuple 不变；请求仍使用现有资源版本及投影事务流程。页面正常操作会直接跳过请求。

## 验证

| 检查 | 结果 |
|---|---|
| 后端相关回归 | 97 passed（8 个文件） |
| 前端相关回归 | 58 passed（6 个文件） |
| Ruff format / check | 所有修改的 Python 文件通过 |
| `pnpm lint` | 完整工作区通过；既有 `BatchTagDraftDialog.tsx` 有 1 条未使用 eslint-disable 警告 |
| 最终前端修改文件定向 ESLint | 通过 |
| `pnpm typecheck` | platform、client 和共享包全部通过 |
| `pnpm check-i18n` | 通过，无新增漂移 |
| `scripts/arch-guard.sh` | 以仓库相对路径检查全部修改的代码文件，通过 |
| `git diff --check` | 通过 |

后端执行文件：`test_f048_catalog_runtime.py`、`test_f048_catalog_service.py`、`test_f048_catalog_api.py`、`test_f048_grant_policy.py`、`test_f048_grant_api.py`、`test_f048_grant_sources.py`、`test_f048_resource_api.py`、`test_inactive_model_existing_roster.py`（均位于 `src/backend/test/permission/`）。

前端执行文件：`f048ActionLevelBoard.test.tsx`、`f048PermissionRoster.test.tsx`、`f048RolesAndPermissions.test.tsx`、`f048ModelEditor.test.tsx`、`f048PermissionApi.test.ts`、`f048PermissionI18n.test.ts`（均位于 `src/frontend/platform/src/test/`）。

顺带修正两处已有测试适配：前端 API 测试补齐可选配置参数 `undefined`；后端 HTTP 合同测试注入资源规范化和认证身份替身，避免意外连接真实权限运行时。产品 API 的调用约定和认证逻辑未因这两处测试调整而改变。

## Code Review Report

**Review scope**：上述五项修复，相对 `feat/3.1.0` 的代码、测试和 F048 设计文档。

| Dimension | High | Medium | Low | Status |
|---|---|---|---|---|
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 0 | 0 | PASS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync | 0 | 0 | 0 | PASS |

无待修复发现。排序只改变响应展示顺序，不改变规范化快照或 checksum；删除仍通过既有零引用门禁；同模型 MOVE 不绕过资源/Catalog/来源版本、受保护来源和管理范围检查。默认等级映射对应当前后端内置初始化值，后续变更内置值时需同步前端映射，已记入 F048 设计已知坑。

**Overall: PASS**

## 交付边界

116 测试环境的 Web 与 SSH 可访问，已只读核对其 backend/worker/frontend 使用 `release` 镜像。本次没有部署、重启服务或修改测试环境的权限数据。

上述结果为本地策略、HTTP 合同、组件和 SQLite SQL 集成验证。真实 MySQL/DM8、OpenFGA 以及部署后的 116 浏览器验收尚未执行，不将其表述为已完成验收。

部署后建议按用户提供的五项步骤回归，并用普通授权管理用户验证重复选择和真实权限切换；全局风险等级的恢复默认会影响已有模型，应在检查影响分析后确认发布。
