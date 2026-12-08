# Tasks — F088 个人令牌写开关与千问办公授权完成页

**关联规格**: [spec.md](./spec.md) · 设计: [design.md](./design.md)
**版本**: v3.0.0-beta1（中粮 1125 分支）

## 状态

| 步骤 | 状态 | 备注 |
|------|------|------|
| spec.md / design.md | ✅ 已写 | 2026-12-08 |
| 实现 | ✅ | 写开关、签发、凭据校验、访问上下文、路由与注册表、HTTP 上传、授权完成页 |
| 测试 | ✅ | 后端 `test/open_api` + `test/open_mcp`，前端 `mcpAuthorized.test.tsx` |
| e2e | ⏳ 待现场 | 见 [e2e-checklist.md](./e2e-checklist.md) |

## Tasks

- T001 租户写开关：模型、迁移、服务、设置接口、审计（AC-01、AC-08、AC-10）
- T002 签发按用途给权限，凭据层只允许 MCP 专用位带写（AC-02、AC-03、AC-04）
- T003 访问上下文每次调用检查开关（AC-05）
- T004 创建、更新、上传对个人令牌开放，对等性测试覆盖全部 router 模块（AC-06）
- T005 HTTP 上传对个人令牌拒绝 `file_url` 与 `callback_url`（AC-07）
- T006 `/mcp-authorized` 页面与回环地址校验、三语文案（AC-09）
