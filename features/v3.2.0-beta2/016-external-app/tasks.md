# F016 开发清单

| 文档 | 状态 |
| --- | --- |
| spec.md | ✅ 已评审 |
| design.md | ✅ 已评审 |

以下按顺序实施，路径相对 src。验证串行执行。

- [x] T1 backend/bisheng/app_runtime 和 core/database/alembic 持久化与授权，测试地址边界、跨租户及旧卡片。覆盖 AC: AC-02、AC-03、AC-04、AC-07
- [x] T2 依赖 T1，backend/bisheng/app_publish、api/services/workflow.py、workstation 接入直接上下线、标签、列表与打开，测试终态、普通员工和类型隔离。覆盖 AC: AC-05、AC-06、AC-07
- [x] T3 依赖 T2，frontend/platform/src/pages/BuildPage 共用创建编辑和管理菜单，验证回显、校验和发布。覆盖 AC: AC-01、AC-02、AC-03、AC-04、AC-05
- [x] T4 依赖 T2，frontend/client/src/pages/apps 和路由实现两个打开入口，验证桌面、移动、失败不跳转。覆盖 AC: AC-06、AC-07
- [ ] T5 依赖 T1–T4，架构、国际化、端到端验证和代码审查。覆盖 AC: AC-01 至 AC-07

## 自检影响
对照部署自检 APP-017、APP-020、APP-021、WS-024、WS-033、E2E-073。重点回归应用创建、类型和标签筛选、广场打开。共享文件触及的工作流节点功能没有改动。

## 实际偏差记录
- 后端 35 项、管理端 18 项、客户端此前 94 项通过。涵盖 SQLite 与进程内 HTTP 全流程、直接上下线、在线改址权限及旧回调隔离、打开入口、非法目标和访问失败。身份、审批服务和权限投影使用测试替身。
- 两端类型检查、国际化、改动范围 ESLint 与 Ruff 通过。管理端保留已有未使用的 lint 豁免。架构检查无违规，workstation 的 apps.py 存在原有 RULE-3 警告。
- Alembic 单头 v320b2_f016_external_app。SQLite 验证升级、空表回退和有外部应用时拒绝回退。部署前需先迁移。
- 扩展回归的审批处理器 10 项、应用状态 77 项失败，替换为分支原版相关实现后复现相同用例。未改动这些既有测试。
- T5 的真实 MySQL / DM8、OpenFGA、审批队列和桌面及移动浏览器联调尚未执行，见 [验收用例](test-cases.md)。
