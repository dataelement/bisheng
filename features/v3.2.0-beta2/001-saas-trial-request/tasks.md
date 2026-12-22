# Tasks: 登录页 SaaS「申请试用」入口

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

- **受影响的验收用例和检查项**：以 `git diff --name-only upstream/feat/3.2.0-beta2 | python3 docs/deploy-checklist/validate.py --affected` 的输出为准（本次改动涉及 `src/backend/bisheng/initdb_config.yaml`（移除 `env` 段里的链接键）、`common/services/config_service.py`、`common/init_data.py` 与 `src/backend/bisheng/selfcheck/checks.json`）。受影响项均为「引用了 `initdb_config.yaml` 某一段」的检查项，其断言内容是**段落存在性与取值**（`env` / `workflow` / `knowledges` / `linsight` 段存在、`office_url` 占位值语义、Redis 缓存与 DB 原文一致），从 `env` 段移走一个子键不改变这些断言的含义 → **不需要改检查逻辑**。
- **需要同步的代码定位**：`initdb_config.yaml` 移除 2 行会让指向本文件 `252-265`（`in_app_message_forwarding` 注释块）的 `code_refs` 行号前移 → 同一次提交里把两份 `checks.json`（`docs/deploy-checklist/v3.2.0/checks.json` 与 `src/backend/bisheng/selfcheck/checks.json` 副本）一起更新为 `252-265`；`endpoints.py` 新增 3 行会让指向它的 `code_refs` 整体后移 3 行。
- **新增的检查项**：无。理由：试用申请表单链接属于**可选商业配置**，未配置时功能按设计关闭（入口不显示），不是部署故障；且新增自检项必须在 `e2e.json` 同步 `tech` 条目与 `cases`（QA 维护），本次不越界修改 QA 文件。后续如需「试用入口是否已配置」的报告项，由 QA 排 `e2e.json` 条目后再补。

---

## 开发模式

**按 Wave 组织任务**：无依赖的归 Wave 1，可并行的归同一 Wave。

**前端**：本 Feature 无新增请求、无新增状态，只有一个显示条件分支 → 用一个组件单测覆盖三态（不引入 Playwright，仓库侧为 🚧 规划中）。

---

## Tasks

### Wave 1 — 配置与契约（无依赖，可并行）

- [x] **T001**: 链接独立配置行 + 启动补齐 + 自检代码定位同步
  **文件**: `src/backend/bisheng/common/models/config.py`（枚举新增 `SAAS_TENANT_REQUEST_FORM_URL`）、
  `src/backend/bisheng/common/services/config_service.py`（`get_trial_request_form_url` / `ensure_trial_request_form_url_row`）、
  `src/backend/bisheng/common/init_data.py`（启动补行）、`src/backend/bisheng/api/v1/endpoints.py`（`get_env` 塞该键）、
  `src/backend/bisheng/initdb_config.yaml`（移除 `env` 段里的链接键）、
  `docs/deploy-checklist/v3.2.0/checks.json` 与 `src/backend/bisheng/selfcheck/checks.json`（`code_refs` 行号）
  **逻辑**: 链接存 `config` 表独立行，运维一条 SQL 改值；读取每次直读数据库（不走 Redis 缓存）保证改完立即生效；服务端按 `normalize_http_url` 严格校验（非 http(s)、畸形 URL、控制字符一律丢弃并告警），与前端 `normalizeTrialRequestUrl` 形成双重过滤；启动时补齐空行且不覆盖已有值（补行失败记 error，唯一键冲突记 info）；旧版本写进 YAML 的值一次性搬进新行且同样过校验；`initdb_config.yaml` 移除 `env.saas_tenant_request_form_url`，`checks.json` 行号同步前移
  **覆盖 AC**: AC-04, AC-05
  **验证**: `python3 docs/deploy-checklist/validate.py` 通过；`git diff` 中两份 `checks.json` 内容一致；`test_trial_request_form_url.py` 全部用例通过

- [x] **T002**: 前端类型与配置映射
  **文件**: `src/frontend/platform/src/types/api/app.ts`、
  `src/frontend/platform/src/contexts/locationContext.tsx`、
  `src/frontend/platform/src/utils/trialRequestUrl.ts`（评审阶段新增）
  **逻辑**: `AppConfig` 增加可选键 `saas_tenant_request_form_url?: string;`；`loadConfig()` 映射 `saasTenantRequestUrl`，取值先经 `normalizeTrialRequestUrl` 归一化（只认绝对 http(s) 地址，其余按未配置处理）
  **覆盖 AC**: AC-04
  **依赖**: 无

- [x] **T003**: i18n 三语言文案
  **文件**: `src/frontend/platform/public/locales/{zh-Hans,en-US,ja}/bs.json`（`login` 命名空间）
  **逻辑**: 新增 `login.saasTrialRequest`：zh-Hans「申请试用」/ en-US「Request a Trial」/ ja「デモを申請」
  **覆盖 AC**: AC-06
  **依赖**: 无

### Wave 2 — 入口与测试（依赖 Wave 1）

- [x] **T004**: 登录页入口单测（先红）
  **文件**: `src/frontend/platform/src/pages/LoginPage/saasTrialLink.test.tsx`
  **逻辑**: 参照同目录 `platformAuth.test.tsx` 的 mock 写法（mock `@/contexts/locationContext` 的 `appConfig`、mock `react-i18next`、`MemoryRouter` 包裹），断言三态
  **测试**: `shows the trial-request entry when a form url is configured and multi-tenant is on` → AC-01；`hides the trial-request entry when no form url is configured` → AC-02；`hides the trial-request entry when multi-tenant is disabled` → AC-03；`accepts only absolute http(s) trial-request links` → 链接归一化
  **覆盖 AC**: AC-01, AC-02, AC-03
  **依赖**: T002, T003

- [x] **T005**: 登录页入口渲染
  **文件**: `src/frontend/platform/src/pages/LoginPage/login.tsx`（底部栏 `row-start-3` 容器）
  **逻辑**: 在版本号左侧、图标组外侧渲染文字链；条件为 `appConfig.saasTenantRequestUrl` 非空且 `appConfig.multiTenantEnabled`；`target="_blank" rel="noopener noreferrer"`；样式沿用文件内 `text-blue-500 text-sm hover:underline` 惯例
  **测试**: T004 全部通过
  **覆盖 AC**: AC-01, AC-02, AC-03
  **依赖**: T002, T003, T004

### Wave 3 — 飞书资产与端到端验证

- [x] **T006**: 飞书「SaaS 试用申请」多维表格 + 表单视图
  **工具**: `feishu-cli`（写操作必须 `--as user`）
  **逻辑**: 建 base → 建表 → 建 9 列（5 列进表单、4 列内部）→ 建表单视图并加 5 个问题 → 开分享取 `shared_url` → 提交样例并在表中查到 → 删除样例
  **覆盖 AC**: AC-07
  **依赖**: 无

- [x] **T007**: 配置落地与端到端验证
  **逻辑**: 把 `shared_url` 写入目标环境数据库 `config` 表的 `saas_tenant_request_form_url` 行（运维一条 SQL，本期无管理界面）；`curl /api/v1/env` 确认返回；本地 `pnpm --filter platform dev --port 3011`（`VITE_API_PROXY_TARGET` 指向目标后端）看登录页入口与跳转；跑 `pnpm check-i18n`、`pnpm --filter platform lint`、`pnpm --filter platform typecheck`、`pnpm --filter platform test`
  **覆盖 AC**: AC-01, AC-04
  **依赖**: T005, T006

### Wave 4 — 评审与交付

- [x] **T008**: 双轮代码评审 + 提交 + PR —— zen codereview（15 文件 / 4 问题全部修复）+ codex CLI（48/50「可以提交」）；提交 `0514a2375d`（含 `(ref #3003)`）；PR：dataelement/bisheng#3005
  **逻辑**: ① `mcp__zen__codereview` ② `mcp__zen__clink` → codex CLI 深度分析；5 维度评分 ≥45 才提交；Conventional Commits + `(ref #<ID>)`；代码与本目录文档同一原子提交；推 fork 后向上游 `dataelement/bisheng` 提 PR，正文首行 `Closes #<ID>`
  **依赖**: T007

---

## 实际偏差记录

> **只留一行指针**，论证在 design.md（决策 / 坑），这里不重复（见 `docs/SDD-Guide.md` §4）。

- T001 偏离（原方案是把链接放在 `initdb_config` 的 `env` 子键；用户要求「改数据库即可、不做 GUI」→ 改为 `config` 表独立行，后端加取数与启动补行）→ 更新 design 决策 2 与 §4
- T004 偏离（用例名与计划不同：实际为 `shows the trial-request entry when a form url is configured and multi-tenant is on` 等三条）→ 断言三态不变
- T006 偏离（飞书表单问题与表格列是同一对象，删问题会删列）→ 更新 design §5 坑 8
- T007 偏离（119 管理员登录被验证码拦截，未走管理端「系统 → 系统配置」保存；本 Feature 已改为直接改 `config` 表独立行，不再依赖管理端）→ 更新 design §5 坑 9
- 评审阶段补充（非偏离）：链接增加 http(s) 协议白名单（`utils/trialRequestUrl.ts`），并把 spec §3 的「不做格式校验」改为「只认绝对 http(s) 地址」→ 更新 design 决策 3
- 需求调整（非偏离）：飞书表单新增「您的岗位或职位」（第 6 项），邮箱与试用用途 / 定制需求由选填改必填，六项全部必填 → 同步 spec AC-07 与 PRD
