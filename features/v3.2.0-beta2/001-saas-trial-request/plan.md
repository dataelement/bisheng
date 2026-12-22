# Plan: 毕昇 3.2 登录页 SaaS「申请试用」入口（跳转飞书表单 → 汇总多维表格）

> 本文件由 `plan-down` 技能产出，作为 `spec.md` / `design.md` / `tasks.md` 的上游输入。执行细节以 `tasks.md` 为准，方案论证以 `design.md` 为准。

## 1. 目标（Objective）

在毕昇 3.2 的平台登录页提供一个「申请试用」入口，点击跳转飞书表单；表单提交自动汇总进飞书多维表格供商务跟进。入口链接存放在数据库 `config` 表的独立配置行，运维改一条 SQL 即可生效、无需重启（本期不做管理界面）。

成功判据：潜在客户在登录页自助提交试用申请 → 商务在飞书多维表格看到并跟进，全程无人工搬运。

## 2. 范围（Scope）

**纳入**

- 登录页底部栏「申请试用」文字链（链接非空 + 已开多租户时显示）
- 数据库 `config` 表独立配置行 `saas_tenant_request_form_url`（默认空值，升级自动补齐行）
- 前端类型 / 配置映射 / i18n 三语言（zh-Hans / en-US / ja）
- 飞书专用多维表格 + 表单视图，产出公开填写链接
- 链接写入目标环境数据库 `config` 表

**排除**

- 自助创建租户 / 自助开通账号（仍由管理端人工完成）
- 试用到期回收、额度控制、试用转正式订单
- 在毕昇内建申请表或新增后端接口
- 表单防刷、点击埋点、多表单分流
- 「申请试用链接」的管理界面（本期链接只由运维改数据库维护）

## 3. 规范符合性（Standards Compliance）

| 规则 | 做法 |
|---|---|
| 仓库 SDD 流程（`docs/SDD-Guide.md`） | 本 feature 属「小功能」track，但产出完整 spec / design / tasks / test-cases；文档落在 `features/v3.2.0-beta2/001-saas-trial-request/` |
| Ponytail（`.claude/skills/ponytail/SKILL.md`） | 最小完整改动：复用既有 `GET /api/v1/env` 下发链与 `config` 表既有存取范式，链接放独立配置行、后端只加取数与补行；一个分支条件配一个单测 |
| `docs/constitution.md` | C3 多租户：未开多租户不显示入口；C6 无硬编码密钥；C7 前端不新增直连 HTTP；不新增错误码 |
| `src/frontend/AGENTS.md` | TS only、函数式 + 具名导出、不直接 `axios`、英文注释、≤600 行、三语言同 PR |
| 单租户不出现「租户」字样 | 入口以 `appConfig.multiTenantEnabled` 为门槛（INV-3） |
| 自检影响（SDD §1.2） | 同步 `checks.json` 的 `code_refs` 行号；不新增检查项（理由见 tasks.md「自检影响」） |
| 提交规范 | Conventional Commits；代码与文档同一原子提交；commit 带 `(ref #<ID>)`；PR 首行 `Closes #<ID>`；走 fork 向上游提 PR |

## 4. 里程碑（Milestones）

| 里程碑 | 内容 | 产出 |
|---|---|---|
| M1 | 建 worktree（`feat/v3.2.0-beta2/001-saas-tenant-request`，基线 `upstream/feat/3.2.0-beta2`）、`/init`、SDD 文档、GitHub Issue | 本目录 5 份文档 + Issue 编号 |
| M2 | 飞书多维表格 + 表单视图 + 公开分享链接 + 提交自测 | `base_token` / `table_id` / `shared_url` |
| M3 | 代码改动：配置键 + 类型 + 映射 + i18n + 登录页入口 + 单测 | 6 个文件 |
| M4 | 验证与落地：配置链路、前端可见性、静态检查、双轮评审、提交 PR | 评审结论 + PR 链接 |

## 5. 任务拆解（Task Breakdown）

| 任务 | 内容 | 文件 | 依赖 |
|---|---|---|---|
| T001 | 链接独立配置行 + 启动补齐 + 自检代码定位同步 | `src/backend/bisheng/common/models/config.py`、`common/services/config_service.py`、`common/init_data.py`、`initdb_config.yaml`、两份 `checks.json` | — |
| T002 | 前端类型与配置映射 | `src/frontend/platform/src/types/api/app.ts`、`src/frontend/platform/src/contexts/locationContext.tsx` | — |
| T003 | i18n 三语言 | `src/frontend/platform/public/locales/{zh-Hans,en-US,ja}/bs.json` | — |
| T004 | 入口单测（先红） | `src/frontend/platform/src/pages/LoginPage/saasTrialLink.test.tsx` | T002, T003 |
| T005 | 登录页入口渲染 | `src/frontend/platform/src/pages/LoginPage/login.tsx` | T004 |
| T006 | 飞书多维表格 + 表单视图 | 飞书侧（`feishu-cli`，用户身份） | — |
| T007 | 配置落地与端到端验证 | 目标环境参数配置 + 本地 dev server + 静态检查 | T005, T006 |
| T008 | 双轮评审 + 提交 + PR | — | T007 |

## 6. 依赖关系（Dependencies）

```mermaid
graph TD
  T001[T001 配置键] --> T007[T007 端到端验证]
  T002[T002 类型与映射] --> T004[T004 单测]
  T003[T003 i18n] --> T004
  T004 --> T005[T005 登录页入口]
  T005 --> T007
  T006[T006 飞书表单] --> T007
  T007 --> T008[T008 评审 + 提交 + PR]
```

## 7. 风险管理（Risk Management）

| 风险 | 影响 | 对策 |
|---|---|---|
| 飞书 CLI 拿不到 `shared_url` | 入口无可用链接 | `form patch` 返回体优先；读回用 `form get`(base/v3) / `form detail --share-token`；再不行在飞书界面手工开分享复制链接 |
| 表单问题与表格列映射不确定 | 内部列暴露给外部填写人 | 加完问题后 `form field list` 校验，多余问题 `form field delete` |
| 链接独立配置行在存量部署上可能不存在 | 运维 UPDATE 不到行，以为没生效 | 启动时补齐空行（不覆盖已有值）；旧 YAML 值一次性搬进新行 |
| `/init` 改写受跟踪的 `CLAUDE.md`（AGENTS.md 符号链接） | PR diff 脏、破坏仓库约定 | 生成物另存 `.claude/docs/`，随后 `git checkout -- CLAUDE.md` 还原，不提交该文件 |
| 119 环境跑的是 beta1 镜像 | 前端改动在 119 不可见 | 后端链路靠参数配置验证；前端用本地 dev server 代理 119 后端验证 |
| 本机 3001 端口被常驻容器占用 | dev server 起不来 | 改用 3011 |
| 公开表单被刷 | 无效线索 | 只收基础信息；后续可按需收敛分享范围 |

## 8. 资源需求（Resource Requirements）

- 主仓库：`C:\Dev\projects\bisheng-rs\bisheng`（origin = fork `laiyinyizao007/bisheng`，upstream = `dataelement/bisheng`，无推送权限，走 fork + PR）
- 工作区：`C:\Dev\projects\dataelem\bisheng-3.2-saas`（新 worktree）
- 工具链：pnpm（前端 workspace）、node、python3（自检校验脚本）、`feishu-cli` v1.40（profile `dataelem`）
- 验证环境：119 独立环境（`http://192.168.106.119:3025/`、后端 `:7885`，已开多租户）；本地 dev server 端口 3011
- 人员决策：表单归属位置（默认云空间根目录）、分享范围（默认 `anyone_editable`）、表单首屏时效承诺（默认「1 个工作日内」）

## 9. 验收标准（Acceptance Criteria）

- [ ] `features/v3.2.0-beta2/001-saas-trial-request/` 下 spec / design / tasks / test-cases / plan 齐备
- [ ] 分支 `feat/v3.2.0-beta2/001-saas-tenant-request` 基于 `upstream/feat/3.2.0-beta2`；提交不含 `CLAUDE.md`
- [ ] `GET /api/v1/env` 返回 `saas_tenant_request_form_url`；改数据库该行后免重启生效
- [ ] 存进去的值不是绝对 http(s) 地址时，接口返回空串且登录页不显示入口（服务端与前端各校验一次）
- [ ] 登录页在「已配置 + 已开多租户」时显示入口并跳转飞书表单；未配置或未开多租户时不显示
- [ ] 入口文案三语一致：「申请试用」/ `Request a Trial` / `デモを申請`
- [ ] 飞书表单提交一条样例 → 多维表格新增一行且字段正确
- [ ] `pnpm check-i18n`、`pnpm --filter platform lint`、`pnpm --filter platform typecheck`、`pnpm --filter platform test` 全绿；新分支单测覆盖入口三态
- [ ] 双轮评审（zen codereview + codex clink）通过，5 维度评分 ≥45
- [ ] fork 提交 + 向上游提 PR，正文含 `Closes #<ID>`，commit 含 `(ref #<ID>)`

## 10. 评审记录（Review History）

| 日期 | 环节 | 结论 |
|---|---|---|
| 2026-12-21 | 计划评审（用户批准） | 通过；文案由「定制租户申请」改为「申请试用」，并补齐内外术语分层说明 |
| 2026-12-21 | 仓库规范复核（`docs/SDD-Guide.md`、`docs/constitution.md`、`src/frontend/AGENTS.md`） | 补充自检影响处理、决策记录与坑位；代码改动范围不变 |
| 2026-12-21 | 实现阶段自查（自检影响扫描 + 全量前端测试 + 119 链路验证） | 受影响检查项 6 条均为「引用 `initdb_config.yaml` 段落存在性」类，断言含义不变；全量测试 29 个文件失败为**基线既有失败**（改动前后一致）；`GET /api/v1/env` 已验证返回新键 |
| 2026-12-21 | 实现阶段安全补强 | 链接增加 http(s) 协议白名单（`utils/trialRequestUrl.ts`），spec §3「不做格式校验」改为「只认绝对 http(s) 地址」 | 评审发现配置值直接进 `href`，一次误填可能变成可点击脚本链接 |
| 2026-12-21 | 建立上游 Issue | dataelement/bisheng#3003 | 提交与 PR 需要关联任务号 |
| 2026-12-21 | 需求调整（用户） | 链接配置改为直接改数据库、不做管理界面；飞书表单新增「您的岗位或职位」，六项全部必填 | 用户反馈 |
| 2026-12-21 | 双轮代码评审（G8） | ① `mcp__zen__codereview`：15 个文件、4 个问题全部修复（外部专家模型 503 未出独立评分）；② `mcp__zen__clink` → codex CLI：**48/50**「可以提交」，其提出的 URL 解析建议已落地 | 提交前质量闸门 |
| 2026-12-21 | 数据库配置方案的双轮复审（G8） | ① `mcp__zen__codereview`：0 个阻塞问题，5 条低/提示级（读失败日志刷屏、服务端未丢弃非法值、并发竞态日志不区分、每次多一次 DB 查询、迁移边角）；② `mcp__zen__clink` → codex CLI：1 个中风险（补行失败被吞 → 运维 UPDATE 影响 0 行不可见）+ 1 个低风险（服务端只做前缀校验）。**已落地**：服务端改用 `urlsplit` 严格校验并丢弃非法值、补行失败改记 error（唯一键冲突记 info）、读失败日志去堆栈、迁入旧值同样过校验，单测补到 34 个用例全绿 | 需求调整后的二次质量闸门 |

## 11. 修订日志（Revision Log）

| 版本 | 日期 | 改动 | 原因 |
|---|---|---|---|
| v1 | 2026-12-21 | 初版 | 计划批准 |
| v2 | 2026-12-21 | 文案改为「申请试用」；补飞书表单/多维表格范围与分享范围决策 | 用户反馈文案更贴近访客认知 |
| v3 | 2026-12-21 | 按仓库 SDD 规范补 release-contract、spec/design/tasks/test-cases 结构与自检影响处理 | 复核 `docs/SDD-Guide.md` 后对齐仓库既有流程 |
| v4 | 2026-12-21 | 记录实测结果（自检影响扫描、全量测试基线失败、119 链路验证、Issue #3003）与链接协议白名单补强 | 实现与验证阶段的事实回填 |
| v5 | 2026-12-21 | 双轮评审结论回填；链接校验改为 `new URL()` 解析后判 protocol | codex CLI 评审建议 |
| v6 | 2026-12-21 | 链接配置改为数据库 `config` 表独立配置行（不做管理界面）；同步 spec/design/tasks/test-cases/release-contract；表单六项必填 | 用户要求「链接配置改数据库即可」与「新增岗位字段并全部必填」 |
| v7 | 2026-12-21 | 落实双轮复审意见：服务端严格校验链接（`normalize_http_url`）、补行失败记 error、迁入旧值同样校验；单测扩到 34 例 | codex CLI 复审结论 |
