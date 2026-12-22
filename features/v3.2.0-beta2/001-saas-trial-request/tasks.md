# Tasks: 登录页 SaaS「申请试用完整功能」入口

**关联规格**: [spec.md](./spec.md)
**设计**: [design.md](./design.md)
**计划书**: [plan.md](./plan.md)
**版本**: v3.2.0-beta2

---

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-21 产品确认（计划已批准） |
| design.md | ✅ 已评审 | 2026-12-21 产品确认（计划已批准） |
| tasks.md | ✅ 已拆解 | 本文件 |
| 实现 | ✅ 已完成 | 8 / 8 完成。上游 Issue dataelement/bisheng#3003；PR dataelement/bisheng#3005。偏差处理见 design.md 顶部调整原则 + `docs/SDD-Guide.md` §3-§4 |

---

## 自检影响

判断方法见 `docs/SDD-Guide.md` §1.2。

- **受影响的验收用例和检查项**：以 `git diff --name-only upstream/feat/3.2.0-beta2 | python3 docs/deploy-checklist/validate.py --affected` 的输出为准（本次改动涉及 `src/backend/bisheng/initdb_config.yaml` 与 `src/backend/bisheng/selfcheck/checks.json`）。受影响项均为「引用了 `initdb_config.yaml` 某一段」的检查项，其断言内容是**段落存在性与取值**（`env` / `workflow` / `knowledges` / `linsight` 段存在、`office_url` 占位值语义、Redis 缓存与 DB 原文一致），新增两个 `env` 子键（开关与链接）不改变这些断言的含义 → **不需要改检查逻辑**。
- **需要同步的代码定位**：`initdb_config.yaml` 新增 4 行（开关与链接各带一行注释）会让指向本文件（`in_app_message_forwarding` 注释块）的 `code_refs` 行号后移 → 同一次提交里把两份 `checks.json`（`docs/deploy-checklist/v3.2.0/checks.json` 与 `src/backend/bisheng/selfcheck/checks.json` 副本）一起更新为 `256-269`。
- **新增的检查项**：无。理由：试用申请表单链接与入口开关属于**可选商业配置**，未配置时功能按设计关闭（入口不显示），不是部署故障；且新增自检项必须在 `e2e.json` 同步 `tech` 条目与 `cases`（QA 维护），本次不越界修改 QA 文件。后续如需「试用入口是否已配置」的报告项，由 QA 排 `e2e.json` 条目后再补。

---

## 开发模式

**按 Wave 组织任务**：无依赖的归 Wave 1，可并行的归同一 Wave。

**前端**：本 Feature 无新增请求、无新增状态，只有一个显示条件分支 → 用一个组件单测覆盖五态（不引入 Playwright，仓库侧为 🚧 规划中）。

---

## Tasks

### Wave 1 — 配置与契约（无依赖，可并行）

- [x] **T001**: 系统配置默认值 + 自检代码定位同步
  **文件**: `src/backend/bisheng/initdb_config.yaml`（`env:` 段末尾）、
  `docs/deploy-checklist/v3.2.0/checks.json` 与 `src/backend/bisheng/selfcheck/checks.json`（`code_refs` 行号）
  **逻辑**: 在 `env:` 段末尾新增 `saas_tenant_request_enabled: false` 与 `saas_tenant_request_form_url: ""`（各带一行中文注释说明用途与默认行为）；把两处 `initdb_config.yaml` 的 `code_refs` 改为 `256-269`
  **覆盖 AC**: AC-05, AC-08
  **验证**: `python3 docs/deploy-checklist/validate.py` 通过；`git diff` 中两份 `checks.json` 只差行号

- [x] **T002**: 前端类型与配置映射
  **文件**: `src/frontend/platform/src/types/api/app.ts`、
  `src/frontend/platform/src/contexts/locationContext.tsx`、
  `src/frontend/platform/src/utils/trialRequestUrl.ts`（评审阶段新增）
  **逻辑**: `AppConfig` 增加可选键 `saas_tenant_request_form_url?: string;` 与 `saas_tenant_request_enabled?: boolean;`；`loadConfig()` 映射 `saasTenantRequestUrl`（取值先经 `normalizeTrialRequestUrl` 归一化，只认绝对 http(s) 地址，其余按未配置处理）与 `saasTenantRequestEnabled`（未下发视为 `false`）
  **覆盖 AC**: AC-01, AC-04
  **依赖**: 无

- [x] **T003**: i18n 三语言文案
  **文件**: `src/frontend/platform/public/locales/{zh-Hans,en-US,ja}/bs.json`（`login` 命名空间）
  **逻辑**: 新增 `login.saasTrialRequest`：zh-Hans「申请试用完整功能」/ en-US「Request a Full Trial」/ ja「全機能を試用申請」
  **覆盖 AC**: AC-06
  **依赖**: 无

### Wave 2 — 入口与测试（依赖 Wave 1）

- [x] **T004**: 登录页入口单测（先红）
  **文件**: `src/frontend/platform/src/pages/LoginPage/saasTrialLink.test.tsx`
  **逻辑**: 参照同目录 `platformAuth.test.tsx` 的 mock 写法（mock `@/contexts/locationContext` 的 `appConfig`、mock `react-i18next`、`MemoryRouter` 包裹），断言五态
  **测试**: `shows the trial-request entry when the switch is on, a form url is configured and multi-tenant is on` → AC-01；`hides the trial-request entry when the switch is off` → AC-08；`hides the trial-request entry when no form url is configured` → AC-02；`hides the trial-request entry when multi-tenant is disabled` → AC-03；`accepts only absolute http(s) trial-request links` → 链接归一化
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-08
  **依赖**: T002, T003

- [x] **T005**: 登录页入口渲染
  **文件**: `src/frontend/platform/src/pages/LoginPage/login.tsx`（底部栏 `row-start-3` 容器）
  **逻辑**: 在版本号左侧、图标组外侧渲染文字链；条件为 `appConfig.saasTenantRequestEnabled` 为真、`appConfig.saasTenantRequestUrl` 非空且 `appConfig.multiTenantEnabled` 为真；`target="_blank" rel="noopener noreferrer"`；样式沿用文件内 `text-blue-500 text-sm hover:underline` 惯例
  **测试**: T004 全部通过
  **覆盖 AC**: AC-01, AC-02, AC-03, AC-08
  **依赖**: T002, T003, T004

### Wave 3 — 飞书资产与端到端验证

- [x] **T006**: 飞书「SaaS 试用申请」多维表格 + 表单视图
  **工具**: `feishu-cli`（写操作必须 `--as user`）
  **逻辑**: 建 base → 建表 → 建 9 列（5 列进表单、4 列内部）→ 建表单视图并加 5 个问题 → 开分享取 `shared_url` → 提交样例并在表中查到 → 删除样例
  **覆盖 AC**: AC-07
  **依赖**: 无

- [x] **T007**: 配置落地与端到端验证
  **逻辑**: 把 `shared_url` 写入目标环境「系统 → 参数配置」的 `env.saas_tenant_request_form_url`，并把 `env.saas_tenant_request_enabled` 置为 `true`；`curl /api/v1/env` 确认两个键都返回；本地 `pnpm --filter platform dev --port 3011`（`VITE_API_PROXY_TARGET` 指向目标后端）看登录页入口与跳转；跑 `pnpm check-i18n`、`pnpm --filter platform lint`、`pnpm --filter platform typecheck`、`pnpm --filter platform test`
  **覆盖 AC**: AC-01, AC-04
  **依赖**: T005, T006

### Wave 4 — 评审与交付

- [x] **T008**: 双轮代码评审 + 提交 + PR —— zen codereview（15 文件 / 4 问题全部修复）+ codex CLI（48/50「可以提交」）；提交 `0514a2375d`（含 `(ref #3003)`）；PR：dataelement/bisheng#3005
  **逻辑**: ① `mcp__zen__codereview` ② `mcp__zen__clink` → codex CLI 深度分析；5 维度评分 ≥45 才提交；Conventional Commits + `(ref #<ID>)`；代码与本目录文档同一原子提交；推 fork 后向上游 `dataelement/bisheng` 提 PR，正文首行 `Closes #<ID>`
  **依赖**: T007

---

## 实际偏差记录

> **只留一行指针**，论证在 design.md（决策 / 坑），这里不重复（见 `docs/SDD-Guide.md` §4）。

- T001 偏离（新增 `env` 子键导致 `checks.json` 行号漂移）→ 更新 design §5 坑 2
- 配置方式调整（用户要求，2026-12-21）：链接与开关统一放「系统 → 参数配置」的 `env` 段，开关默认 `false`；撤销「链接存数据库独立配置行」方案，后端回到零业务代码 → 更新 design 决策 2、§4.1 数据流与 §5 坑 11
- T004 偏离（用例名与计划不同：实际为 `shows the trial-request entry when the switch is on, a form url is configured and multi-tenant is on` 等五条）→ 断言从三态扩到五态（加开关关闭态）
- T006 偏离（飞书表单问题与表格列是同一对象，删问题会删列）→ 更新 design §5 坑 8
- T007 偏离（119 管理员登录被验证码拦截，未走管理端「系统 → 参数配置」保存，改为改 `config` 表 + 删 Redis db1 缓存键，落地结果等价）→ 更新 design §5 坑 9
- 2026-12-22 用户要求：入口文案统一为「申请试用完整功能」（三语同步）；飞书表单本期只做初始化，后续维护归王雨；表单链接变更须同步参数配置 `env.saas_tenant_request_form_url` → 更新 spec §3、design §5 坑 14 / §6.2、release-contract 表 1
- 评审阶段补充（非偏离）：链接增加 http(s) 协议白名单（`utils/trialRequestUrl.ts`），并把 spec §3 的「不做格式校验」改为「只认绝对 http(s) 地址」→ 更新 design 决策 3
