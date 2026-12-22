# Release Contract — v3.2.0-beta2

> 本文件是版本级领域归属与全局约束的权威来源。
> **所有 spec.md 在动笔前必须先阅读本文件。**
> 每次 spec 评审时，必须对照本文件检查一致性。
>
> v3.2.0-beta2 是本版本线的第一个 Feature，本文件随该 Feature 建立；后续 Feature 进入本版本时在此追加。

---

## 表 1：领域对象归属

| 领域对象 | Owner Feature | 说明 |
|---------|--------------|------|
| 登录页「申请试用完整功能」入口链接（系统配置 `env.saas_tenant_request_form_url`） | F001-saas-trial-request | 包括新增（默认值）、运行期改值、置空隐藏 |
| 登录页「申请试用完整功能」入口开关（系统配置 `env.saas_tenant_request_enabled`） | F001-saas-trial-request | 默认 `false`；管理员在「系统 → 参数配置」显式开启 |
| 飞书「SaaS 试用申请」多维表格与表单视图 | F001-saas-trial-request | 外部系统资产，本 Feature 负责创建与维护；毕昇侧只消费其公开链接 |
| 飞书「SaaS 试用申请」多维表格与表单视图的**后续维护** | 外部维护人（王雨） | 本期只做初始化（建表、建表单视图、配问题与分享）；后续表单字段、必填规则、说明文案由王雨维护；表单链接变更时须同步参数配置 `env.saas_tenant_request_form_url` |
| 试用申请记录的「处理状态」（待处理/跟进中/已开通/已关闭） | F001-saas-trial-request | 状态在飞书多维表格内维护，毕昇侧不持有 |
| 租户开通动作 | 既有租户模块（管理端「部门与租户」） | 本 Feature 只引导申请，不新增任何开通写路径 |

**规则**：
- 非 Owner Feature 的 AC 中不得出现其他对象的「创建/修改/删除」行为，只能「读取」或「调用」Owner 的 Service
- 新增领域对象时必须先更新本表

---

## 表 2：跨 Feature 不变量（INV-N）

| ID | 不变量描述 | 涉及领域对象 | 来源 spec |
|----|-----------|------------|---------|
| INV-1 | `env.saas_tenant_request_enabled` 未开启（默认 `false`）、未配置 `env.saas_tenant_request_form_url` 或部署未开启多租户时，登录页不得出现任何试用申请入口 | 登录页入口 | F001 |
| INV-2 | 试用申请入口只引导外部提交申请，不得让访客自助创建租户；开通仍由管理端人工完成 | 租户开通动作 | F001 |
| INV-3 | 单租户部署（`multi_tenant.enabled=false`）不得在任何界面出现「租户 / 子租户 / Root」等字样 | 全站文案 | 既有约定（`src/frontend/AGENTS.md`） |
| INV-4 | 试用入口出厂即关闭（`env.saas_tenant_request_enabled` 默认 `false`、链接默认空串）；新装与升级不得改变任何现有部署的既有行为 | 登录页入口 | F001 |

**规则**：
- 新增不变量：先在此表追加，再写 AC
- 修改不变量：必须列出 Impacted Specs 清单，逐一回写并重新评审
- 冲突检测：若 AC 与不变量矛盾，spec 评审不通过

---

## 表 3：Feature 依赖图

| Feature | 依赖（必须先完成） | 说明 |
|---------|-----------------|------|
| F001-saas-trial-request | 无 | 只复用既有的 `GET /api/v1/env` 配置下发链与登录页底部栏，不改任何既有业务契约 |

---

## 已分配模块编码（MMMEE）

| 模块编码 (MMM) | 模块 | Owner Feature |
|----------------|------|---------------|
| — | — | 本 Feature 不新增错误码、不新增后端模块 |

---

## 变更历史

| 日期 | 变更内容 | 影响范围 |
|------|---------|---------|
| 2026-12-21 | 初始版本（随 F001-saas-trial-request 建立） | v3.2.0-beta2 |
| 2026-12-21 | 新增入口开关 `env.saas_tenant_request_enabled`（默认 `false`）与不变量 INV-4 | v3.2.0-beta2 |
| 2026-12-22 | 表 1 补「表单后续维护归王雨」一行：本期只做初始化；表单链接变更须同步参数配置 `env.saas_tenant_request_form_url` | v3.2.0-beta2 |
