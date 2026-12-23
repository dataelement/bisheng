# 后端实现与代码审查报告

日期：2026-12-15。基线：`feat/3.2.0-alpha2@944a640b65f279e1813a707d45e4f8c09c0b630e`；工作分支：`codex/alpha2-department-audit`。审查含当前所有已跟踪修改及未跟踪的新文件，不以空的 HEAD 三点 diff 代替工作区审查。

## 实现结果

企业配置保留，新增稀疏部门覆盖及完整批次载荷历史；管理接口增量保存和目录查询，本人模式查询，以及采集、标题和反馈的主部门判定均已接通。根 OFF 优先、普通部门不封顶、兼属不参与、失败 OFF 降级，沿用原权限。没有前端或新增 worker 任务。

## SDD 代码审查

按项目 sdd-code-review 的七维度复核 spec/design/tasks、实际调用方、新增文件及完整工作区差异；未发现需要修复的实现问题。

| Dimension | High | Medium | Low | Result |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS：空覆盖/无主部门、继承删除、null/重复部门、分页边界及策略读取异常 |
| Permission & Authentication | 0 | 0 | 0 | PASS：原管理授权、本人桌面身份、严格租户过滤及挂载业务边界 |
| Concurrency | 0 | 0 | 0 | PASS_WITH_NOTES：原企业锁、版本与原子历史；新建冲突转业务错误；读取变化有限重试。真实 MySQL/DM8 锁竞争未验收 |
| Information Leakage | 0 | 0 | 0 | PASS：本人接口拒绝目标参数，错误不回显 SQL，配置历史无正文和凭证 |
| Test Coverage | 0 | 0 | 0 | PASS_WITH_NOTES：新增 15 项通过；远端部署及真实身份链未验证 |
| Code Style | 0 | 0 | 0 | PASS：Ruff、格式、F821、架构守卫 |
| Docs Sync | 0 | 0 | 0 | PASS：接口说明、设计快照、QA 参考及任务状态已同步 |

**Overall：PASS_WITH_WARNINGS**。警示仅为下述基线失败及环境验证限制，不是新增权限流程。

## 自动验证结果

1. 原定向基线：49 passed；修改后新增领域/HTTP/组织/端到端测试均通过。
2. 最终相同现有测试选择对比：

| 树 | 结果 |
| --- | --- |
| 未修改 alpha2（从基线 archive 到独立临时目录） | 289 passed, 3 skipped, 1 failed |
| 本工作区（同选择 + 新增 15 项） | 304 passed, 3 skipped, 1 failed |

两边失败都是 `test/dsh/test_model_audit_contract_api.py::test_config_declares_optional_fields_without_tenant_mode`，在构造旧 `DshSettings(enabled=True)` 时失败，enabled 是当前模型不接受的额外字段。本次未改该模型或该测试，没有修改无关代码掩盖基线失败。

3. 跳过为原有显式隔离 fixture、Docker MySQL、owned-store 三项 opt-in，未强行连接未知测试设施。
4. 新的本地 API E2E 位于 `test/e2e/test_e2e_department_model_audit.py`：真实 HTTP/SQLite/组织及业务逻辑，认证和供应商使用替身；完整验证保存、本人查询、主部门采集、标题/反馈及越权拒绝。每次使用全新内存数据库并在退出销毁，不修改任何共享业务数据。
5. Ruff check、format --check、F821 和 25 个 Python 文件的架构守卫通过。
6. 新表已验证 schema discovery 与运行时租户发现；无旧表 DDL、无数据回填。

最终回归命令（src/backend 目录）：

```sh
PYTHONPATH="$PWD" /Users/zhangguoqing/works/bisheng/src/backend/.venv/bin/python -m pytest test/dsh/test_model_audit*.py test/dsh/test_department_model_audit*.py test/dsh/test_native_responses.py test/dsh/test_native_responses_middleware.py test/department/test_managed_tenant_scope.py test/e2e/test_e2e_department_model_audit.py -q --disable-warnings
```

## 环境限制及交付状态

- 环境未设置专用 E2E_API_BASE 及 E2E 凭证，本期没有部署，也没有真实身份/OpenFGA、MySQL 双连接锁竞争或 DM8 验收；本地 SQLite 不能证明它们。
- schema 与运行时需要按现有升级流程统一切换；旧代码不能理解部门覆盖，启用后不能直接降回旧采集逻辑。
- 开发验证在独立工作区完成，未修改主工作区已有未提交文件；用户已授权合入远端 feat/3.2.0-alpha2，实际合入与推送结果以 Git 记录为准。本地另一个 alpha2 工作区的未推送登录改动不属于本次发布范围。
- QA 参考用例保持“待执行”，不把本地自动测试当作人工环境验收。
