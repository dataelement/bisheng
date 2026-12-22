# F011 实施与验证

[规格](spec.md) · [设计](design.md) · 3.2.0-beta2、3.1.2 维护线

## 状态

| 步骤 | 状态 | 备注 |
|---|---|---|
| spec.md | ✅ 已评审 | 2026-12-22 确认 |
| design.md | ✅ 已评审 | 2026-12-22 确认 |
| tasks.md | ✅ 已拆解 | 双版本验证 |
| 实现 | ✅ 已完成 | 6/6；先提交至 beta2，再回移至 3.1.2 维护线 |

## 自检影响

WS-027（E2E-054）直接调用个人技能服务，在写入之前识别权限关闭；同步说明。WS-011 和 WS-018 仅命中同文件，日常对话、报告生成均不经过上传入口，无需调整。无新增项。3.1.2 无此模块。无新表、错误码、Worker、数据迁移或依赖。

## Wave 1：验证规则、界面

- [x] **T001 后端 Domain、API 测试**（依赖：无）。`src/backend/test/role/` 验证旧角色、缺父项、保存关闭后重读、多角色、身份与租户；`test/linsight/test_personal_skill_api.py` 和 DSH 路由测试分别验证校验、新建、覆盖拒绝 11054 且未写入和有权放行，`test/selfcheck/checks/test_ws.py` 覆盖禁用。覆盖 AC: AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08。
- [x] **T002 Platform**（依赖：无）。`src/frontend/platform/src/pages/SystemPage/components/{RolesView.tsx,roleMenuSelection.ts}` 增加首页子项 `upload_personal_skill`、默认勾选和父子联动，移动限额，更新 `public/locales/*/bs.json`。手动验证：新建、修改、重开，关闭首页不保留子项，限额仍可保存。
- [x] **T003 Client**（依赖：无）。`src/frontend/client/src/pages/{capabilities,skills}` 与 `components/Skills` 仅在 `user.plugins` 有公开键时提供上传、更新及引导。手动验证：切换角色后刷新技能页、详情和移动端菜单，验证可用项与限制，不影响删除。

## Wave 2：角色权限及前端回归

- [x] **T004 后端 Domain、API**（依赖：T001）。`src/backend/bisheng/role/domain` 统一读写规则，`database/models/role_access.py`、`user/domain/services/auth.py` 注册和汇总角色授权。`linsight/api/endpoints/personal_skill.py`、`dsh/api/endpoints/skills.py` 五个 POST 共用权限检查。同步 `selfcheck/domain/checks/ws/linsight.py` 和 `checks.json`。设计 §3，遵循 INV-SKILL-01；不改变其他菜单和 F076 资源判断。运行 T001。
- [x] **T005 两端组件测试**（依赖：T002、T003）。`src/frontend/platform/src/test/` 验证勾选、联动、顺序和菜单清单；`src/frontend/client/src/pages/`、`components/Skills/` 测试授权、无权、空列表及更新入口。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-06, AC-07。

## Wave 3：本地双版本验证

- [x] **T006 集成与预演**（依赖：T004、T005）。在 `src/backend/test/` 和 `src/frontend/{platform,client}` 运行相关回归、质量检查、架构检查及 E2E，检查 `docs/deploy-checklist`。在 3.1.2 独立工作树预演适用的补丁，不带 beta2 自检和独有菜单，重复验证。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08。

## 实际偏差记录

- T004：内置普通角色复用首页默认值，避免修改初始化模块。见设计 §3.1。
- T006：3.1.2 沿用原有技能开关和菜单，独立适配旧测试的跳转、应用卡片权限断言和技能响应字段，未引入 beta2 的企业技能策略。见设计 §6.2。

## 2026-12-22 本地验收与审查

| 验证范围 | 3.2.0-beta2 | 3.1.2 维护版预演 |
|---|---|---|
| 角色、技能、用户菜单、跨请求权限；beta2 另含全部自检测试 | 1005 通过、13 跳过 | 102 通过 |
| Platform 定向 Vitest | 50 通过 | 23 通过 |
| Client 定向 Jest | 103 通过 | 49 通过 |
| 架构检查、项目钩子 Ruff、格式、两端 lint、三语键 | 通过 | 通过；未修改的 BatchTagDraftDialog 有 1 条警告 |
| 类型检查 | Platform 通过；Client 8 条 TS2339 与未修改基线逐条一致 | 两端通过 |

`test/e2e/test_e2e_personal_skill_upload.py` 使用隔离 SQLite、测试 Cookie 身份和内存对象存储。两版均验证普通用户在同一会话内校验通过、撤权拒绝、重新授权后上传和删除。另以 3.1.2 的菜单写入结果验证 beta2 的读取逻辑，6 种状态符合预期。未执行真实数据库升级、外部中间件联调或浏览器验收，见[手工清单](e2e-checklist.md)。

扩展回归：两个版本分别有 8 个 SSO 和 4 个审批用例与干净基线同样失败，涉及 AuthJwt、scenario_name 测试替身和 SQLite 连接参数。beta2 的导航测试因 Recoil 替身缺少 atom 而失败，干净基线可复现。beta2 锁定的图标包为 0.2.41，本机复用版本为 0.2.37，Avator 和 AppTypeTabs 缺少三个图标导出。未更新共享依赖。

L1：T001、T005 的测试命名和验收编号通过；T002、T003、T004 的分层、授权、国际化及文档核查通过；T006 记录上述验证限制。L2：边界、权限、并发、信息泄漏、代码规范、文档同步未发现阻断问题。测试覆盖保留实际环境验证项，结论为 PASS_WITH_WARNINGS。
