---
name: sdd-code-review
description: >-
  SDD 第 8 步：Feature 全部任务完成后、合入前的特性级多维度代码审查，对照 spec/design/tasks 按 7 个维度出 PASS / NEEDS_FIX 报告。
  用法：/sdd-code-review --base <目标分支>（通常是发版线，如 feat/3.0.0）。
  TRIGGER when: 用户运行 /sdd-code-review，或在 SDD feature 合入前要求特性级代码审查。
  与 Claude Code 自带的 /code-review（云端多 agent 找缺陷）不是同一个工具。
---

# Skill: sdd-code-review

## 描述

L2 特性级多维度代码审查。Feature 全部任务完成后执行（SDD 第 8 步）。

本 skill 是仓库内的唯一原件：`.cursor/skills` 与 `.agents/skills` 都是指向 `.claude/skills` 的软链接，改这里即可。

## 触发

```
/sdd-code-review --base feat/3.0.0
```

`--base` 取 Feature 要合入的目标分支，下文用 `<base>` 指代。

---

## 审查流程

1. 执行 `git diff <base>...HEAD --stat` 获取变更文件列表
2. 执行 `git diff <base>...HEAD` 获取完整 diff
3. 对照所选 SDD 流程要求的 Feature 文档。无需新建文档的热修，按改动涉及的现有契约或设计约束审查
4. 按 7 维度逐一审查
5. 输出审查报告

---

## 7 维度审查框架

### 维度 1：边界条件

| 检查项 | 说明 |
|--------|------|
| null/None 处理 | 外部输入是否校验 None/空字符串 |
| 空集合 | 列表/字典为空时是否正确处理（不抛异常） |
| 数值边界 | 分页 page/size 合法性、ID 为 0/-1 |
| 字符串长度 | 数据库字段长度限制是否在 API 层校验 |
| 超时处理 | 外部调用（LLM/MCP/HTTP）是否设置超时 |
| 分页溢出 | 请求超出总页数时返回空列表而非错误 |

### 维度 2：权限与认证

> 权限规则以[架构宪章](../../../docs/constitution.md) C4 为准。审查时沿调用链核对以下事项。

| 检查项 | 说明 |
|--------|------|
| 认证注入 | 需要认证的端点是否使用 `UserPayload = Depends(UserPayload.get_login_user)` |
| 资源动作鉴权 | 核对各业务入口怎样调用 C4 规定的权限入口，是否存在绕过路径（RULE-8） |
| 判定顺序 | 按 C4 核对拒绝条件和短路顺序，抽查拒绝后能否被其他权限分支放行 |
| 资源生命周期 | 核对资源创建、移动、复制、删除和授权变更是否走 C4 规定的投影台账（RULE-9） |
| 租户隔离 | 按 [C3](../../../docs/constitution.md#c3-multi-tenant-data-isolation) 核查 ORM 查询、批量写入和原生 SQL；确认整条链路使用已验证的目标租户，较宽的查询范围不会扩大写入范围 |
| 普通用户验证 | 权限相关的测试或手动验证是否用了非管理员账号（super_admin 会短路） |
| WebSocket 认证 | WS 端点是否使用 `UserPayload.get_login_user_from_ws` |

### 维度 3：并发安全

| 检查项 | 说明 |
|--------|------|
| OpenFGA 双写 | MySQL + OpenFGA 写入是否有失败补偿（failed_tuples 表） |
| 数据库事务 | 多表写入是否在同一事务内 |
| Celery 幂等 | 异步任务是否支持重试不产生副作用 |
| 竞态条件 | 并发创建同名资源是否有唯一约束或乐观锁 |
| 会话状态 | Redis 缓存读写是否考虑过期和并发更新 |

### 维度 4：信息泄漏

| 检查项 | 说明 |
|--------|------|
| 硬编码敏感信息 | 代码中无明文密码/密钥/token |
| 错误信息 | 异常响应不暴露堆栈/SQL/内部路径 |
| 日志脱敏 | logger 输出中敏感字段已脱敏 |
| 前端暴露 | 前端代码不包含后端 IP/密钥/内部 API 路径 |
| tenant_id 泄漏 | API 响应不向前端返回其他租户的 tenant_id |

### 维度 5：测试覆盖

| 检查项 | 说明 |
|--------|------|
| Service 测试 | 核心 Service 方法有单元测试（mock DAO） |
| API 测试 | 新端点有集成测试（happy path + 主要 error path） |
| AC 覆盖 | spec 中每条 AC 都有对应测试或手动验证 |
| 错误路径 | 权限拒绝、参数校验失败等错误路径有测试 |
| 测试质量 | mock 合理，不 mock 掉核心逻辑 |

> **务实适配**：核心 Service 方法必须有测试。
> 前端：可抽成纯函数的逻辑（数据转换、校验、兼容升级）要有 vitest 单测；交互与视觉走 `/e2e-test` 的手动验证清单，tasks.md 只写「手动验证」不算覆盖。

### 维度 6：代码风格

| 检查项 | 说明 |
|--------|------|
| DDD 分层 | 新代码在正确的层级（domain/services vs api/endpoints） |
| 命名一致 | DAO/Service/错误码命名遵循项目约定 |
| 实现范围 | 按 [Ponytail](../ponytail/SKILL.md) 核对本次变更是否复用了合适的现有实现，是否新增可省的封装或无用代码 |
| 格式化 | 核对本次 Python 改动的 Ruff 检查结果，命令见[后端规范](../../../src/backend/AGENTS.md) |

### 维度 7：文档同步（design.md 现状快照）

> **目的**：确保 feature 合入后，新 agent 接手时读 design.md 能 5 分钟建立准确认知 —— 没有过期描述、没有缺失的反直觉坑、没有未声明的对外契约。

| 检查项 | 说明 | 严重度 |
|--------|------|--------|
| design.md 存在 | 所选流程要求设计文档时，feature 目录有按 `features/_templates/design.md` 编写的 `design.md` | HIGH（应有而缺失时 NEEDS_FIX） |
| 决策同步 | diff 中新增/替换的关键技术决策（数据格式、配对/匹配策略、同步 vs 异步、二进制依赖等）在 §3 方案对比有记录，且给出"何时该重新考虑" | HIGH |
| 数据流/契约同步 | diff 触及 API 路径 / 请求响应字段 / 内部 Service 入参出参 / 数据库新表新字段 / 关键文件职责变化 → §4.1 数据流、§4.2 字段约定、§4.3 模块职责对应章节已更新 | HIGH |
| 已知坑同步 | 修了一个"代码里看不出的"反直觉 bug（典型：上游字段格式不符合直觉、运行时值与文档不符、必须的兜底逻辑）→ §5 已知坑 表新增一行（带"如果不知道会怎样"+"在哪处理"） | HIGH |
| 契约/依赖同步 | 新增对外 endpoint / 新依赖 chat/knowledge/permission 等模块的隐式契约 / 新增系统二进制依赖 → §6 Outgoing / Incoming 已补 | HIGH |
| 自检同步 | diff 改动了自检检查项所依赖的接口、服务、表、配置或页面 → `docs/deploy-checklist/` 和 `selfcheck/` 的对应检查项已同步修改（判断方法见 [SDD 指南 §1.2](../../../docs/SDD-Guide.md#12-self-check-impact)） | HIGH |
| 修订历史 | §修订历史 末尾追加了本次 feature 完成的条目（日期 + 改动 + 触发原因） | MEDIUM |
| 与 spec 不冲突 | design.md 对当前实现的描述未与 spec.md AC 矛盾（spec 是不变目标，design 是当前实现，二者口径必须对齐） | HIGH |

**判定要点**：
- 若 design.md 与代码现状偏离 → 必须修复（视为 HIGH），不能合入
- 仅本地小修小补（不改变对外行为、不引入新坑、不动决策）→ 本维度全 PASS 即可
- design.md 不存在但已在 SDD 流程要求之内 → HIGH，要求按模板补全后再审

---

## 判定规则

| 结果 | 条件 | 动作 |
|------|------|------|
| **PASS** | 无 HIGH 或 MEDIUM | 可合并 |
| **PASS_WITH_WARNINGS** | 仅 MEDIUM 级 | 可合并，记录待改进 |
| **NEEDS_FIX** | 有 HIGH 级 | 修复后重审（最多 2 轮） |

---

## 输出格式

```markdown
# Code Review Report

**Feature**: <feature_name>
**Review scope**: <描述>
**Base branch**: <base>
**Changed files**: <数量>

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

## Findings（如有）

### HIGH
- [Permission] `xxx_endpoint.py:42` — 资源删除前未调用 require_business_action(action="delete")

### MEDIUM
- [Style] `xxx_service.py:18` — DAO 方法未使用 @classmethod

## Overall: PASS / PASS_WITH_WARNINGS / NEEDS_FIX
```
