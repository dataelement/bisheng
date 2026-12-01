# Code Review Report

**Feature**: 管理员切换租户后的模型调用与助手候选模型修复  
**Review scope**: 两处后端热修、回归测试和现有设计说明同步  
**Base branch**: `origin/feat/3.1.0`，基线 `76a062ac894a81bb57ed0c956477102a05bf6aa0`  
**Branch**: `codex/fix-tenant-model-availability-20261201`  
**Changed files**: 8（含本报告）

## 问题与修复

1. 管理员切换租户后，用量投影错误地把成员关系当作已准入事件的落库前提。116 的 worker 日志持续出现 `Projection requires a retained tenant membership`，事件属于租户 60、用户 3。只读查询确认用户仅属于 Root，目标租户已存在该用户的独立账本；Redis 中有 10 条 pending 事件，`backpressure=1`。修复后，无策略/成员行可锁的调用使用保留租户行串行化 SQL 写入。事件与 worker 租户一致校验、提交后 ACK、幂等落库保持原处理方式，不创建成员关系或分配额度。
2. 助手候选列表逐项校验时，离线或类型不符模型抛出的 `model_default_models_unavailable` 阻断了整份列表。修复后，仅在助手候选展示路径过滤这类明确不可用项，返回其余已准入模型；原配置与显式执行槽位校验仍保留。身份、来源和验证服务异常继续传播。

截图中的模型 936 在现场仍为离线，但当前 Root 助手模型配置已不包含它；指定助手仍绑定在线模型 933。因此，历史模型配置阻断场景通过隔离数据重现，未重新加入现场配置或删除任何现场模型。

## Summary

| Dimension | High | Medium | Low | Status |
|-----------|------|--------|-----|--------|
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 0 | 0 | PASS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync (design.md) | 0 | 0 | 0 | PASS |

审查核对了 `project_batch` 的 Stream 与直接 SQL 两种调用方、`aget_available_default` 的助手与工作台调用方，以及现有身份准入、模型共享和显式槽位执行边界。候选接口回归使用普通用户身份，未依赖超管权限短路。

## 验证

最终组合回归使用本机临时 MySQL 8.0、Redis 7.2，数据库限定 `dsh_test_` 前缀，Redis 使用每用例独立前缀。结果：**94 passed**，无跳过、无失败。

覆盖文件：

- `test/dsh/test_usage_repository.py`
- `test/dsh/test_projection_worker.py`
- `test/dsh/test_quota_admission.py`
- `test/dsh/test_quota_settlement.py`
- `test/dsh/test_unlimited_account_invocation.py`
- `test/llm/test_assistant_candidate_availability.py`
- `test/llm/test_optional_chat_title.py`
- `test/knowledge_unification/test_model_default_slot_admission.py`
- `test/knowledge_unification/test_llm_default_read.py`

关键新增验证包括无成员关系的有/无账本入账、重复事件不重复计费、缺少保留租户时回滚、MySQL 双请求首次月汇总插入、Redis 积压落库后清除背压并重新准入、离线/类型不符默认模型与画像优化模型不阻断健康候选、HTTP 候选接口返回健康模型、原配置保留和显式执行仍拒绝失效模型。

MySQL 验证同时修正了既有测试夹具的外键插入顺序：先 flush 用户，再写 `UserDepartment`。这只影响测试数据准备。

修改的五个 Python 文件通过 Ruff lint、格式检查和架构守卫；`git diff --check` 通过。

### 已知基线

修复前，在未修改的基线上运行 `test_usage_repository.py` 与 `test_assistant_management_scope.py`，结果为 6 passed、1 skipped、12 failed。12 项失败均来自后一个旧测试文件：候选测试仍 mock 已不再使用的 getter，探测测试缺少当前提供商仓储/目标校验的依赖。本次未将该旧套件计入通过项，也未扩大修复范围去重写它。

## 部署与验收状态

- 116 只进行了容器、日志、SQL 和 Redis 只读检查，没有部署代码或修改运行数据。
- 发布修复时，API 与执行 DSH 投影的 worker 都需要使用新后端版本；已有 pending 事件由正常投影重试落库并清除背压，不应清空账本或补造成员关系。
- 部署后需验证管理员切换到租户 60 的会话调用，以及指定助手编辑页在存在离线候选时仍能选择健康模型。
- DM8 与部署后的真实页面验收尚未执行；本次未新增 SQL 方言专用语法、接口或表结构。

## Overall: PASS
