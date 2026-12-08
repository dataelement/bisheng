# 昆联工作流修复后复测 2026年12月8日

目标为 `7d51e7f9c84f4a2aac5decc77ff74456`，平台登记 operation_id=`0b99849647a24dc6b4912868480d538c`，当前仍为 ONLINE、版本 **25 / e2e-echo-ui-20261207**。

按用户要求，在对方提供修复说明后，刷新现有租户管理员的真实会话，复测调用定义同步和 Agent 测试准备。**尚未通过：tool 从原 409 变为 403，tests 仍 403。** 两次均未返回 test_id、执行票据或工作流 session_id，无法继续提交正式运行和结果查询。毕昇正式 RunRepository 记录仍为 0。

## 本轮实际请求和响应

网关均为 `http://ai-gateway.comlansh.com:30001`。Cookie、X-CSRF-Token 取刷新后的真实租户会话，发送正常 Origin、Referer 和 application/json 请求；凭据不进入本记录。

| 操作 | 正文 | 实际结果 | request_id |
|---|---|---|---|
| POST `/tenant/api/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tool` | `{}` | **403 / PERMISSION_DENIED** | `94c9c641d632e757d0d4bcf9b35626f7` |
| POST `/tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests` | 下方 JSON | **403 / PERMISSION_DENIED** | `570b574fcbd599f7855ef01291162f6c` |

调用键分别为 `e2e-kunlian-tool25-retest-20261208-01`、`e2e-kunlian-prepare25-retest-20261208-01`，均由 Idempotency-Key 请求头传入。

测试准备正文：

```json
{"model":"model-166f91d8-575b-4e08-aabe-2ab3fccd0f0b","model_source":"platform"}
```

两次响应均为以下结构，request_id 对应上表：

```json
{"code":"PERMISSION_DENIED","message":"PERMISSION_DENIED","data":null,"request_id":"<上表对应值>"}
```

## 与此前失败相比的进展

104 本轮时间段新增两条 `GET /api/v2/kunlian/workflows/{workflow_id}/schema` 成功审计，均为 **200**、用户 2、credential_id=1：

- `48e7140c955b4b66acfd8e8468bbbad5`
- `26df0397a0e3431792180397644b1f17`

这与此前追踪只有版本读取、尚无 schema 调用不同，说明读取链路已经有进展；平台后续处理仍被 403 阻断。平台 request_id 与毕昇 trace_id 不相同，两端时钟存在偏差，此处按顺序复测窗口关联，不宣称已完成逐条 trace 贯通。未发现正式执行记录，不能把 schema 200 写成执行成功。

## 已复核的前置条件

- 真实 TENANT_ADMIN 会话有效，workflow.create、tenant.agent.debug、tenant.agent.use、asset.read 均为 TENANT_ALL；目标登记 can_manage=true、can_edit=true，source_version=25。
- 读取管理状态、可用模型、目标访问策略和工作流创建选项均为 200；选定模型可用，创建选项 available=true。
- Schema 实际使用的 **Key 1** 有 read、invoke 权限，未撤销、未过期，覆盖目标租户；现有 Key 不缺 invoke。
- 104 当前客户端为 `bisheng-workflow-test`，执行令牌校验配置期望 audience 为 **`moduvela-platform-resources`**。

## 仍需对方处理的条件

请按本轮两个新 request_id 定位成功读取 schema 后的具体拒绝分支。对方说明要求先开通客户端 scope／执行票据签发并完成平台首次归属绑定，这些是当前待核对项；通用 PERMISSION_DENIED 本身不能证明具体缺了哪个 scope 或绑定。

请同时确认客户端按上述 audience 完成配置，并补充 `POST /api/platform/v1/workflow-access/bindings` 的完整请求 JSON、所需 scope、用户资源令牌获取方式及成功／已绑定响应。现有说明只给了 URL 和绑定对象，本轮没有猜测字段发起首绑，也没有改动客户端权限或线上配置。

准备接口返回真实 test_id 且状态就绪后，再继续实际运行版本 25、记录 run_id/session_id、终态与精确结果回显。既有 UI Preview 成功记录继续单独保留。

完整脱敏证据见 [platform-post-fix-retest.json](./evidence/kunlian-workflow-20261208/platform-post-fix-retest.json)。本轮没有修改或部署业务代码，没有新增权限或改动工作流版本。
