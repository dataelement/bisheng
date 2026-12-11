# Release Contract — v3.2.0-beta1

> 本文件是版本级领域归属与全局约束的权威来源。
> **所有 spec.md 在动笔前必须先阅读本文件。**
> 3.2 beta1 的其它需求目前写在飞书「3.2 beta1」PRD 中，进入 SDD 时在此追加。

---

## 表 1：领域对象归属

| 领域对象 | Owner Feature | 说明 |
|---------|--------------|------|
| 新手引导状态 | F001-onboarding-selfcheck | 引导是否完成、当前步骤 |
| 自检运行与报告 | F001-onboarding-selfcheck | 运行编号、逐项结果、历史报告 |
| 自检账号 `selfcheck_bot` | F001-onboarding-selfcheck | 创建、启用、停用；用户对象本身仍归用户模块 |
| 检查项清单 | F001-onboarding-selfcheck | 检查项编号与验收用例编号的对应关系 |
| Vibe 可信代码部署与默认环境初始化 | F003-vibe-deployment | 复用既有 app_runtime 环境/交付模型；取消默认 Docker 宿主证明依赖 |
| 工作台知识库检索设置 | F002-unified-kb-search | agent 检索的默认条数、条数上限、rerank 候选池、标签展示上限（系统配置 `knowledges.agent_search`） |
| 知识库 rerank 模型槽位 | F002-unified-kb-search | `knowledge_llm.rerank_model_id`；系统模型设置本身仍归 llm 模块 |

---

## 表 2：跨 Feature 不变量（INV-N）

| ID | 不变量描述 | 涉及领域对象 | 来源 spec |
|----|-----------|------------|---------|
| INV-1 | 自检只能创建、修改、删除名称以 `selfcheck_` 开头的数据和自检账号自己的数据，不修改任何全局配置和真实用户的数据 | 自检运行 | F001 |

---

## 表 3：Feature 依赖图

| Feature | 依赖（必须先完成） | 说明 |
|---------|-----------------|------|
| F001-onboarding-selfcheck | 无 | — |
| F002-unified-kb-search | 无（依赖 3.1 的 F004、F028，已发布） | — |
| F003-vibe-deployment | 既有 F054/F086/F009 | 可信开发者与审批边界沿用确认方案，默认不管理宿主防火墙 |

---

## 已分配模块编码（MMMEE）

| 模块编码 (MMM) | 模块 | Owner Feature |
|----------------|------|---------------|
| 282 | 新手引导与系统自检（`common/errcode/selfcheck.py`，28201–28205） | F001-onboarding-selfcheck |

---

## 变更历史

| 日期 | 变更内容 | 影响范围 |
|------|---------|---------|
| 2026-12-09 | 新建；登记 F001 | F001 |
| 2026-12-09 | F001 分配错误码模块 282 | F001 |
| 2026-12-10 | 登记 F002；001 已合入发版线，本行起直接在发版线版本上追加 | F002 |

| 2026-12-11 | 登记 F003 Vibe 部署简化；历史宿主隔离承诺按新规格调整，保留业务与数据保护 | F003 / F054 / F086 / F009 |
