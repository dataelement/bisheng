# Tasks: 工作台按主属租户使用

**关联规格**: [spec.md](./spec.md)
**版本**: v3.1.0

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md | ✅ 已评审 | 2026-12-07 用户确认 |
| design.md | ✅ 已评审 | 2026-12-07 用户确认 |
| tasks.md | ✅ 已拆解 | |
| 实现 | ✅ 已完成 | 4 / 4；合入 release #2916（7f5811ec9e），116 已验证（见 T004） |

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

- [x] **T004**: 116 端到端验证（2026-12-07 20:21 台北时间，Drone 6907 部署后）
  **覆盖 AC**: AC-01、AC-02、AC-03、AC-08
  **结果**:
  - 页签存储预置管理视图 60 后进工作台新建对话：`message_session` 与 `chatmessage` 的 `tenant_id` 均为 1；侧栏显示根租户会话；页签存储仍为 60（AC-01、AC-02）。
  - 同一页签打开管理端：顶部租户仍为"测试应用审批"（60）（AC-03、F004 AC-02）。
  - `message/list` 返回 478 条 = 根租户 463 + 子租户 18/23/25/60 共 15 条（AC-08）。
  **未验证**: 非管理员账号的浏览器复测（需要人工登录；非超管路径未改，由单测覆盖）；AC-09 用量归属（本次日常对话未产生 `llm_call_log` 记录，无法从库里判断）。

## 实际偏差记录

- 无。
