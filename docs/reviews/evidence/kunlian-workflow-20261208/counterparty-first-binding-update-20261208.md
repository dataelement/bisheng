# 毕昇工作流联调进展与首绑步骤

日期：2026-12-08  
涉及工作流：`7d51e7f9c84f4a2aac5decc77ff74456`（当前发布版本 `25`，操作账号 `bisheng-workflow-tenant`）

---

## 昆联侧已就绪

- `.191` 联调环境已修复测试准备 403 和调用定义同步 409。工作流执行连接已启用，毕昇能力探针与版本 `25` 的 Schema 均已通过 HTTP `200` 验证。
- `bisheng-workflow-test` 已开通 `platform.workflow.bind`、`platform.workflow.grant`、`platform.workflow.check` 和 `workflow.use`。执行票据签发方已配置，受众为 `bisheng-workflow-test`。

---

## 请毕昇完成工作流首绑

毕昇服务端核对工作流归属后，请使用操作账号新获授权的 `platform.workflow.bind` 用户资源令牌调用 `POST http://ai-gateway.comlansh.com:30001/api/platform/v1/workflow-access/bindings`。

- 请求头携带唯一的 `X-Idempotency-Key`，重试沿用原值。
- 请求体为 `{"external_workflow_id":"7d51e7f9c84f4a2aac5decc77ff74456"}`。

---

## 首绑后复测

1. 调用 `/tool` 同步调用定义，核对固定版本为 `25`。
2. 调用 `/tests` 准备在线测试，核对返回的 `test_id`。
3. 发起版本 `25` 冒烟执行，核对 `run_id`、`session_id` 和返回结果。业务输入为 `{"question":"e2e-kunlian-20261207-7d51-smoke"}`，预期输出为 `{"result":"e2e-kunlian-20261207-ok: e2e-kunlian-20261207-7d51-smoke"}`。
