# Tasks: 工作台按主属租户使用

**关联规格**: [spec.md](./spec.md)
**版本**: v3.1.0

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-07 用户确认 |
| design.md | ✅ 已评审 | 2026-12-07 用户确认 |
| tasks.md | ✅ 已拆解 | |
| 实现 | 🔄 进行中 | 3 / 4 完成；T004 待 116 端到端验证 |

## Tasks

- [x] **T001**: `BrowserScopeSession` 主属模式及单测
  **文件**: `src/frontend/packages/api-client/src/browserScope.ts`、`browserScopeStorage.test.ts`
  **覆盖 AC**: AC-01、AC-02、AC-05、AC-06
  **依赖**: 无

- [x] **T002**: client 请求层改用主属模式；更新工作台断言
  **文件**: `src/frontend/client/src/api/request.ts`、`src/api/browserManagedTenant.test.ts`
  **覆盖 AC**: AC-01～AC-05
  **依赖**: T001

- [x] **T003**: 站内信对超管按收件人跨租户读取，审批动作在通知所属租户执行
  **文件**: `src/backend/bisheng/message/domain/services/message_service.py`、`src/backend/test/message/test_super_inbox_home_tenant.py`、`test_message_sender_avatars.py`
  **覆盖 AC**: AC-06、AC-08
  **依赖**: 无

- [ ] **T004**: 116 端到端验证（步骤见 design §7），含非管理员账号复测和用量归属核实
  **覆盖 AC**: AC-01～AC-10
  **依赖**: T001～T003 合入并部署

## 实际偏差记录

- 无。
