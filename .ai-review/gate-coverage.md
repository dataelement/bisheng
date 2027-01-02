# 门禁覆盖对照表（gate-coverage）

> 只读体检范围：`dataelement/bisheng` 的 `feat/3.2.0-beta2`（`ca1e7a26c7af9e10f0e8b773269ef26ce9548d7e`）。
> 本项目必过证据采用**“公开仓远程 CI ＋ 本地门禁脚本”互补口径**（见 `project-scope.md` 第 3 节）：`dataelement/bisheng` 为公开仓库，PR 自动触发的 3 个 GitHub Actions 工作流（**Backend Regression**、**Self-check Quality**、**Frontend Quality**）使用免费托管机，其在最新 Head SHA 上的全绿结果**直接视同有效门禁证据**，无需作者本地重复贴日志；其余未纳入这 3 个工作流的必检项（如架构守卫、权限旁路扫描、后端 Ruff、迁移单头、租户边界回归、Helm/Compose 与其他后端模块单测）仍以**本地门禁脚本命令**为准。
> 检查层级：**机器拦截**＝有确定性脚本或测试可判定通过/失败；**脚本初筛**＝脚本能提示但不会失败退出，或只覆盖部分场景；**AI 深审**＝目前只能靠评审阅读判断。

| 检查层级 | 检查项 | 本项目现状 | 对应脚本/命令 | AI 评审动作 |
|---|---|---|---|---|
| 脚本初筛 | 架构守卫 RULE-1～RULE-10（对应宪法 C1 / C4 / C6 / C7） | 设计为 Claude Code 编辑后的 PostToolUse 钩子（`.claude/hooks/arch-guard-hook.sh`）。脚本按单个文件检查，发现问题时只打印 `VIOLATION` / `WARNING`，**始终以 0 退出**；钩子注释写明“arch-guard is advisory, it must never block edits”。未发现在 GitHub Actions 工作流中调用它。 | `bash scripts/arch-guard.sh <文件>` | 不能视为已拦截。要求作者对本次改动的文件逐个运行并贴出输出与 Head SHA；输出中出现 `VIOLATION` 即按对应宪法条款判断。 |
| 机器拦截 | 权限旁路：消费侧直读 `RoleAccessDao`（INV-T19，宪法 C4） | 全仓扫描脚本，命中白名单以外的调用时以 1 退出。 | `bash scripts/check-rbac-rebac-leak.sh` | 权限相关改动要求贴出该命令在最新提交上的结果；已通过则不重复肉眼扫描同类调用。 |
| 机器拦截 | 后端代码风格与格式（Ruff） | 仓库根 `.pre-commit-config.yaml` 配置了 ruff 与 ruff-format（排除 `scripts/`、`docs/`、`docker/` 等目录），需开发者本地安装 pre-commit 才会在提交时运行。`src/backend/AGENTS.md` 说明编辑钩子会对后端 `.py` 自动执行 ruff。GitHub Actions 中的 Ruff 只出现在 CLI、SDK、runtime-manager 等子项目工作流。 | `cd src/backend && uv run ruff check . && uv run ruff format --check .` | 格式类问题不重复肉眼查；只在证据缺失时要求补跑。 |
| 机器拦截 | 数据库迁移单头（迁移拓扑） | `test/database/test_alembic_single_head.py` 离线断言只有一个 head；`src/backend/entrypoint.sh` 在 `alembic upgrade head` 失败时 `exit 1` 拒绝启动。alembic 规则见 `src/backend/bisheng/core/database/alembic/AGENTS.md`。 | `cd src/backend && uv run alembic heads`；`uv run python -m pytest test/database/test_alembic_single_head.py` | 改动 `bisheng/core/database/alembic/` 时要求贴出上述结果并绑定 Head SHA；已通过则不再重复核对 head 数量，仍需审查迁移内容是否只含 DDL、是否兼容 DM8。 |
| 机器拦截 | 租户请求范围与租户边界回归 | `.github/workflows/tenant-context-quality.yml` 在 PR 改动 `src/backend/**` 或 `src/frontend/packages/api-client/**` 时运行一组指定测试（请求范围注册与准入、网关范围、管理目标边界、部门目录范围、租户上下文预检、持久任务范围、工作流变量租户边界）。 | `cd src/backend && uv run pytest -q test/admin/test_request_scope_registry.py test/admin/test_request_scope_admission.py test/admin/test_request_scope_bootstrap.py test/admin/test_gateway_scope.py test/permission/test_management_target_boundary.py test/department/test_management_directory_scope.py test/tenant/test_context_preflight.py test/tenant/test_durable_task_scope.py test/workflow/test_variable_tenant_boundary.py` | 后端改动涉及路由注册或租户边界时，要求本地贴出这组测试结果。 |
| 机器拦截 | 前端 lint、类型检查、单测与 i18n | `.github/workflows/frontend-quality.yml`（**Frontend Quality**）在所有 PR 上自动运行配置测试、`@bisheng/api-client` / platform / client 单测、locales 检查、`pnpm check-i18n`，以及两个应用的 lint 与 typecheck。历史违规冻结在各应用 `eslint-suppressions.json`，只允许减少。 | PR 远程 CI：**Frontend Quality**（或本地运行 `src/frontend` 对应 `pnpm` 命令） | 直接核对 PR 最新提交上的 **Frontend Quality** 检查全绿即可，无需作者重复贴本地输出；已通过则不重复查格式、类型与三语键一致性。 |
| 机器拦截 | 自检与部署清单 | `.github/workflows/selfcheck-quality.yml`（**Self-check Quality**）在所有 PR 上自动运行 `python3 docs/deploy-checklist/validate.py`、`uv run pytest -q test/selfcheck test/onboarding` 与自检 testid 的 vitest。 | PR 远程 CI：**Self-check Quality**（或本地运行对应校验与测试命令） | 直接核对 PR 最新提交上的 **Self-check Quality** 检查全绿；改动触及自检项引用的接口、表或设置时，另核对 PR 模板中的自检同步勾选项。 |
| 机器拦截 | Helm 模板与打包 | `.github/workflows/helm.yml` 在 Helm 相关路径变更的 PR 上运行。 | `python -m pytest scripts/tests/test_standard_helm.py scripts/tests/test_helm_package.py -q` | `docker/helm/**` 改动要求贴出该测试结果；凭据、鉴权与暴露面仍需 AI 深审。 |
| 机器拦截 | 应用运行时与 Compose 安装 | `.github/workflows/app-runtime-quality.yml` 运行 Compose 安装测试、`docker/install.sh --prepare-only`、Compose 校验，以及 runtime-manager 的 ruff 与 pytest。 | `bash scripts/tests/compose/test-install.sh`；`bash scripts/tests/compose/verify-app-runtime-compose.sh` | 部署脚本或 Compose 改动要求贴出对应结果。 |
| 机器拦截 | 后端业务回归（memory / workflow / open_api） | `.github/workflows/backend-regression.yml`（**Backend Regression**）在所有 PR 上自动覆盖 `test/memory`、`test/workflow`、`test/open_api` 三组后端业务测试。 | PR 远程 CI：**Backend Regression**（或本地 `cd src/backend && uv run pytest -q test/memory test/workflow test/open_api`） | 直接核对 PR 最新提交上的 **Backend Regression** 检查全绿即可，无需作者重复贴本地输出。 |
| AI 深审 | 后端其他模块单元测试 | `docs/SDD-Guide.md` 将“统一快速 PR 门禁（后端单测、前端组件测试、Ruff、架构守卫）”标为计划中；上述三组之外的后端模块暂无统一入口。 | `cd src/backend && uv run pytest test/<模块>/` | 要求作者贴出与改动模块相关的测试结果及 Head SHA；缺失时按验证未覆盖处理。 |
| AI 深审 | 双库兼容 MySQL + DM8（宪法 C2） | 宪法写明 DM8 兼容由发布前或周期性的集中回归验证，不是每个 PR 的门禁；`alembic revision --autogenerate` 只反映 MySQL。 | 无逐 PR 自动检查 | 涉及模型、迁移或 SQL 的改动需人工核对是否使用 `dialect_helpers`、是否避开 MySQL 专有语法；DM8 实库验证留待集中回归 / QA。 |
| AI 深审 | 多租户读写范围（宪法 C3） | 宪法标注为 review；自动过滤只覆盖监听器能识别的查询，批量写入、原生 SQL、子查询需显式限定租户。 | 无专门脚本（租户边界回归测试只覆盖上列用例） | 涉及查询、批量更新删除、原生 SQL 或新增带 `tenant_id` 模型的改动需深审。 |
| AI 深审 | 本地文件系统不保存共享状态（宪法 C8） | 宪法标注为 review。 | 无 | 涉及跨进程共享文件、启动初始化位置的改动需深审。 |
| AI 深审 | 错误码编号与三语文案（宪法 C5） | `pnpm check-i18n` 检查三语键一致性与后端错误码覆盖，但宪法指出未带 `: int` 注解声明的错误码不会被其正则识别。 | `cd src/frontend && pnpm check-i18n` | 新增错误码时核对编号是否占用、三语文案是否同 PR 落地。 |
| AI 深审 | 硬编码密钥（宪法 C6，RULE-7） | RULE-7 只是 WARNING，且只匹配 `password` / `secret_key` / `api_key` / `access_token` 赋值为 8 个字符以上字面量的写法。 | `bash scripts/arch-guard.sh <文件>` | 部署配置、`.env` 示例、脚本中的凭据仍需深审。 |

## 最值得优先左移的门禁缺口

1. **让架构守卫真正能失败退出。** `scripts/arch-guard.sh` 目前只检查单个文件、始终 `exit 0`，只作为编辑钩子提示，PR 阶段没有确定性拦截。建议增加一个对“本次改动文件集合”运行、遇到 `VIOLATION` 时非零退出的本地入口，作为本地必过证据。
2. **提供一条可本地执行、输出绑定提交号的统一门禁命令。** 目前后端通用单测、Ruff、架构守卫分散在不同命令与钩子中，`docs/SDD-Guide.md` 也把统一快速 PR 门禁列为计划中。由于远程 Actions 额度不足，建议提供一个本地汇总脚本，按改动路径运行对应检查，并在输出开头打印当前 `git rev-parse HEAD`，方便评审核对证据是否对应当前 Head SHA。
3. **把迁移与双库的静态规则前移。** 迁移单头已有离线测试，但“迁移只含 DDL”“DM8 兼容写法”仍靠评审。建议增加本地静态检查：新增迁移文件中出现数据读写（如 `SELECT` 后 `UPDATE`/`INSERT`）或 C2 禁用写法（如 `sqlalchemy.JSON`、`LONGTEXT`、`JSON_EXTRACT`）时失败，DM8 实库验证仍留给集中回归。
