# Tasks：部门模型审计

关联：[spec.md](spec.md) · [design.md](design.md)。版本：v3.2.0-alpha2。

## 状态

| 步骤 | 状态 | 备注 |
| --- | --- | --- |
| spec.md | ✅ 已评审 | 用户 2026-12-15 确认 |
| design.md | ✅ 已评审 | 用户 2026-12-15 确认 |
| tasks.md | ✅ 已拆解 | 按 tasks checklist 自查通过 |
| 实现 | ✅ 已完成 | T001—T006 完成，本地验证见 code-review.md；未部署 |

## Wave 1：基础与领域

- [x] **T001** 模型与测试基础：扩展 model_audit_setting.py 模型、schema 及 audit fixtures；新增覆盖与批次表，空表维持旧行为。仅新增表，无删改旧表；回退须先停用部门策略，旧代码不理解覆盖。依赖：无。
- [x] **T002** 领域测试：在 test/dsh/test_department_model_audit.py 先写继承、主部门事实、目录、增量事务、幂等及原有错误处理回归；复用现有 audit fixtures。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-09, AC-10, AC-11, AC-12, AC-13, AC-20。依赖：T001。
- [x] **T003** 领域实现：组织 application/Repository 补主部门事实；model_audit_setting Repository 实现 read_effective、departments 和完整批次 change；Service 保留原权限与失败边界。详见 design §4。依赖：T002。

## Wave 2：API 与调用链

- [x] **T004** API/采集测试：test/dsh 新增 HTTP 端点集成测试并扩展已有 audit runtime/title/feedback 测试，覆盖管理员/普通账号、本人认证、三档采集、在途与敏感词例外。覆盖 AC: AC-07, AC-08, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20。依赖：T003。
- [x] **T005** API 和调用链：管理目录、保存 schema、本人的 S.CREDENTIAL 路由；capture、标题和反馈传认证 user_id，写事务内统一主部门解析；不改变敏感词接收及异步 writer。依赖：T004。

## Wave 3：验收与交付

- [x] **T006** 定向回归、API E2E、Ruff/arch-guard、代码审查及接口文档收尾；比较相同选择的基线，记录真实 MySQL/DM8 或部署验收未执行项。覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20。依赖：T005。

## 实际偏差记录

无。

## 验证结果

本地验证与现有基线失败见 code-review.md；没有前端或新增 worker 任务，既有 worker 消费捕获时冻结的模式。真实 MySQL/DM8 的锁竞争验证未执行。
