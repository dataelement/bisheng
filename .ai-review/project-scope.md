# 项目评审边界卡（project-scope）

> 本文件随代码入库。不记录任何密码、Token、内网地址或不宜对外交付的内部对比备注。
> 依据：负责人于 2027-01-02 确认的边界答复；仓库事实来自对 `dataelement/bisheng` 的只读体检。

## 1. 纳入评审的仓库与目标分支

| 仓库 | 目标分支 | 说明 |
|---|---|---|
| `dataelement/bisheng` | `feat/3.2.0-beta2` | 唯一纳入评审的目标分支（单仓，不涉及跨仓）。体检基线提交：`ca1e7a26c7af9e10f0e8b773269ef26ce9548d7e` |

- 只评审目标分支为 `feat/3.2.0-beta2` 的 PR。指向其他分支的 PR 不在本边界内，回报后不审。
- 基线提交号仅用于说明本目录初始化时对齐的版本；每次评审仍以该 PR 的最新 Head SHA 为准。

## 2. 触发方式与默认不审范围

### 触发方式

- **自动触发**：PR 的目标分支为 `feat/3.2.0-beta2`，且 PR 附有 PRD（PR 正文写明需求范围，或关联 PRD 文档）时触发评审。PR 正文与 PRD 是本次评审的范围边界。
- **缺少 PRD**：目标分支命中但 PR 未提供 PRD 时，在 PR 评论中说明缺少 PRD、请作者补充，不凭猜测划定需求范围。
- **手动复审**：支持在 PR 评论中手动要求复审；返工复审按 `review-spec.md` 的增量复核规则执行。
- 评审结论只以普通评论写回 PR，不执行 Approve / Request-changes，不合并。

### 决策者与输出形式

- 拍板人同时包含**产品（非技术背景）**与**技术负责人**。
- 采用双层输出：默认展开区只写大白话结论与对使用者的业务影响（生僻术语加括号解释）；完整提交号、文件路径与行号、触发条件、最小补证场景放入 `<details>` 折叠区，供开发查阅。

### 默认不审范围（推荐，待负责人确认）

仅当 PR 的改动**全部**落在下列路径、且不涉及任何行为或配置语义变化时，默认不做完整业务评审，只留一条简短备注：

- 纯文档：`docs/**/*.md` 中的说明性文档、`features/**` 中的过程文档、根目录及各子项目的 `README*`、`CHANGELOG*`。
- 纯展示资源：`docs/images/**`、截图等图片资源。
- 纯文字勘误：文档或注释中的错别字、排版修正。

以下情况即使命中上述路径，也**不**默认不审：文档本身就是规则来源（`docs/constitution.md`、各级 `AGENTS.md`、`docs/SDD-Guide.md`、`docs/deploy-checklist/**`、`.ai-review/**`），因为改动它们会改变评审依据。

### 永不默认不审（即使看起来只是部署或流水线改动）

- `docker/**`（含 `docker/helm/**`、`docker/docker-compose*.yml`、`docker/install.sh`、`docker/**/config*`、`docker/.env.example`）
- `deploy/**`、`deploy.sh`、`update.sh`
- `scripts/**`
- `.github/workflows/**`、`.drone.yml`、`.pre-commit-config.yaml`
- 鉴权、权限、租户、配置加载与数据库迁移相关代码（如 `src/backend/bisheng/permission/**`、`src/backend/bisheng/tenant/**`、`src/backend/bisheng/core/**`、`src/backend/bisheng/core/database/alembic/**`）

原因：这些路径承载凭据、鉴权开关、端口暴露、迁移顺序和门禁本身，部署或流水线改动同样可能引入安全或数据风险。

## 3. 必过门禁来源与留待 QA 实境验收项

### 必过验证证据：公开仓远程 CI ＋ 本地门禁脚本互补

- **远程 GitHub Actions CI（已覆盖项直接采信）**：`dataelement/bisheng` 为公开仓库，所有 PR 会自动触发 **Backend Regression**、**Self-check Quality**、**Frontend Quality** 三个免费托管工作流。凡这 3 个工作流在 PR 最新 Head SHA 上全部跑绿，**直接作为对应检查项的有效通过证据**，无需作者本地重复运行贴日志。
- **本地门禁脚本命令（CI 未覆盖项以此为准）**：除上述 3 个工作流之外的必检项（如架构守卫、权限旁路扫描、后端 Ruff、迁移单头、租户边界回归、Helm/Compose 与其他后端模块单测），仍以**本地门禁脚本命令**为必过证据。
- 证据必须绑定 PR 当前最新完整提交号（Head SHA）。提交号缺失、与最新提交不一致（含重新推送后仍贴旧输出），或漏跑本次改动命中的必检项，一律视为验证未覆盖。
- 按改动域选取的本地命令清单见 `gate-coverage.md`，常用命令包括：
  - 后端（在 `src/backend/` 下）：`uv run ruff check .`、`uv run ruff format --check .`、与改动相关的 `uv run pytest ...`；涉及迁移时另跑 `uv run alembic heads` 与 `uv run python -m pytest test/database/test_alembic_single_head.py`。
  - 架构守卫：对改动文件运行 `bash scripts/arch-guard.sh <文件>`，并查看输出中是否有 `VIOLATION`（该脚本始终以 0 退出，不能只看退出码）；权限相关改动另跑 `bash scripts/check-rbac-rebac-leak.sh`。
  - 前端（在 `src/frontend/` 下）：受影响应用的 `pnpm --filter bisheng lint` / `pnpm --filter bishengchat lint`、对应 `typecheck`、`pnpm check-i18n`，以及相关单测。
  - 部署与 Helm：`scripts/tests/` 下对应的 Helm、Compose、离线包测试。
- 缺少适用最新提交号的必跑门禁证据，按 `review-spec.md` 归为真阻塞（验证未覆盖），并写明需要补跑的命令。

### 留待 QA 实境验收

以下内容不由代码评审下结论，留给 QA 在真实环境中验收：

- 不涉及权限、写数据或路由入口变更的纯排版与视觉微调。
- 需要真实部署环境、真机或多节点环境才能确认的行为，例如 DM8 全量兼容、中间件联调、端到端与浏览器交互（仓库 `docs/SDD-Guide.md` 将 DM8 全量、中间件集成、API e2e、Playwright 归为发布前或周期性的集中回归，而非每个 PR 的门禁）。
- 客户部署环境上的自检项实际运行结果。
- 产品体验取舍：评审只汇总业务影响，交由产品或负责人拍板。
