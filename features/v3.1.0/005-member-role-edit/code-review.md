# Code Review Report

**Feature**: 成员编辑完整展示与显式撤销已有角色

**Review scope**: 现有组织成员编辑链路及其角色绑定事务、平台表单、三语文案、回归用例与设计

**Base branch**: `origin/feat/3.1.0`，基线 `971c72e97fe4`

## 七维审查

| Dimension | High | Medium | Low | Status |
| --- | --- | --- | --- | --- |
| Boundary Conditions | 0 | 0 | 0 | PASS |
| Permission & Auth | 0 | 0 | 0 | PASS |
| Concurrency Safety | 0 | 0 | 0 | PASS |
| Information Leakage | 0 | 0 | 0 | PASS |
| Test Coverage | 0 | 1 | 0 | PASS_WITH_WARNINGS |
| Code Style | 0 | 0 | 0 | PASS |
| Docs Sync | 0 | 0 | 0 | PASS |

## 复查证据

- 缺省撤销字段不参与替换；仅兼职撤销不会把未提交的可分配角色当空集合。旧表单仍可保存。
- 原部门管理权、成员关系、有效主属检查保留。新增撤销先验证属于当前人员的普通角色。跨租户兼职不可查看或修改主属授权；仅有兼职管理权时，目录外已有授权只读，写入口重新检查主部门管理权。未信任前端 revocable 标记。
- 原有效角色读取规则及新授予资格不变。显式撤销复用锁定角色定义和人员的 Repository 事务，删除全部存储租户副本并写审计。表单其他字段仍沿用既有业务事务边界，不宣称全表单原子事务。
- 未新增跨业务 ORM 查询、数据库结构或专有 SQL；不暴露其他租户编号及目录内容，无密钥或原始错误日志输出。
- 移除先标记草稿、保存时确认；异常保留草稿，防重复提交；关闭或更换成员时 AbortSignal 使旧确认失效。
- 后端、前端和静态检查证据见 [verification.md](./verification.md)。规格、设计、任务和现场用例一致。

## Findings

### MEDIUM

- [Test Coverage] 真实部署 E2E（MySQL/DM8、OpenFGA 和浏览器）未执行，保留现场验收清单。扩展组合的八项 SSO 准备失败已在精确基线复现，不是本修复新增失败。

## Overall: PASS_WITH_WARNINGS

未发现需要阻止本修复合入的代码问题；这份审查不等于 116 部署或现场验收通过。
