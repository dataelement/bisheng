# 7d51 工作流实际执行联调登记（2026-12-07）

用户已授权上线和实际执行。原当前版本 22 的定义为空；保留原版本，在同一工作流下通过正常业务服务创建并上线版本 **24 / e2e-echo-20261207**，定义见 [文本回显流程](./fixtures/workflow-7d51-echo-20261207.json)。工作流名称保持「功能测试101」，当前 status=2。

## 已验证

104 上当前可信用户的 F048 edit / publish / use 检查通过。实际原生引擎读取已发布图运行，输入 `{"question":"e2e-kunlian-20261207-7d51-smoke"}`，输出与下方预期完全一致。此探测调用原生执行器，尚未经过外部 HTTP 委托认证、正式 RunRepository 会话或 Celery 工作流运行受理，不能作为昆联发起的端到端验收。

上线事件 `workflow-sync-3ef9dc8c1e8e4da98ceda1abbedaabf9` 已通过正常异步通知链路投递：202 ACCEPTED / Outbox DELIVERED，request_id `74489ffe6135e0cb29498abd93841f5b`。实际 Worker 已注册 `kunlian.formal_workflow_run` 并监听 `workflow_celery`。观察时版本 24 尚无正式运行记录。

## 正式调用参数

```http
POST http://110.16.193.170:50055/api/v2/workflow/invoke
Content-Type: application/json
Authorization: Bearer <昆联为本次真实运行签发的 workflow_execution 票据>
X-Idempotency-Key: e2e-kunlian-20261207-7d51-smoke-01
```

```json
{
  "workflow_id": "7d51e7f9c84f4a2aac5decc77ff74456",
  "workflow_version_id": 24,
  "input": {
    "question": "e2e-kunlian-20261207-7d51-smoke"
  }
}
```

预期最终状态为 succeeded，输出为：

```json
{
  "result": "e2e-kunlian-20261207-ok: e2e-kunlian-20261207-7d51-smoke"
}
```

先查原调用 `GET /api/v2/workflow/invocations/e2e-kunlian-20261207-7d51-smoke-01`，再以同一个调用键和意图受理／确认。获取 session_id 后，核对原调用及 `GET /api/v2/workflow/sessions/{session_id}` 的版本、状态、output 和 result，并验证同键同意图返回原会话、同键异体拒绝。超时保留同一个键，先查询原调用，不能生成替代运行。各接口使用其实际登记允许的票据用途。

## 身份与票据交接

- 发行方：`http://ai-idp.comlansh.com:30001`，已登记 OIDC client_id：`bisheng-workflow-test`。
- 目标租户：`ce767a2d-e46a-4e11-bd1d-50c8ea4ef4b7`，code=`bisheng-workflow`。
- 目标 Workspace：`94b78176-c34d-4ef1-9b8f-1722210910f3`。
- 已核验的测试主体 sub：`a190cff1-7ec7-4dd3-90c2-53f6a25deda7`，毕昇内部租户／用户为 2／2，当前有本工作流使用资格。由昆联从真实发起者和运行意图生成可信 context_id 与执行票据。
- 当前 104 原生入站校验读取 `platform_agent.resource_audience=moduvela-platform-resources`；需与昆联实际签发的票据受众核对，不根据模拟值或资料回调凭据替换认证。

用户提供的平台管理账号已正常登录，其身份属于 platform 管理域，identity_id=`091d7dbc-fcc0-4180-ac7d-5eb42d36697f`。后台登记的内网入口及网关根路径 `/t/...` 曾不可达；后续已通过正确的 `/tenant/t/ec422b55dc3944b59420a5f29d32f49c` 公网入口完成测试统一账号登录。现有租户管理员也已正常认证；当前没有取得 workflow_execution 票据，正式测试准备请求返回 403，详见下文。入口与账号创建已不再是阻塞。

私有执行清单已准备在运维端，固定版本 24、上述调用键及输入。票据使用权限 0600 的文件交付；账号密码、平台 Cookie、CSRF 和执行票据均不纳入本文件或联调证据。

证据：[上线与原生执行](../reviews/evidence/kunlian-workflow-20261207/workflow-online-native-probe.json)、[平台登录与入口检查](../reviews/evidence/kunlian-workflow-20261207/platform-ticket-access.json)。新增 Redis 适配器仍未部署／启用，本文继续验证现有原生工作流协议。

## 界面发起与当前阻塞

用户优先选择直接从界面发起实际运行，由平台完成正常签票与调用。应进入公网前台开发中心的「工作流」，而非 `/platform/tenants` 平台管理页。目标条目由现有租户管理员查询为「功能测试101」、ONLINE、当前版本 24、can_manage_access=true。

当前前端的「在线测试」为 Agent 测试面板，需要工作流开发／资源管理资格、`tenant.agent.debug` 及可用模型，并非直接输入 JSON 的原生工作流表单。现有管理员读取可用模型正常，按该前端实际发送形状提交测试准备：

```http
POST http://ai-gateway.comlansh.com:30001/tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests
Idempotency-Key: e2e-kunlian-admin-workflow-test-20261207-01
Content-Type: application/json
```

```json
{"model":"model-166f91d8-575b-4e08-aabe-2ab3fccd0f0b","model_source":"platform"}
```

现有管理员返回 **403 / PERMISSION_DENIED**，request_id=`c9e1d5b0baaa7d7af42395193e255d09`；没有测试 ID 或工作流会话。其会话包含 `workflow.create`、`tenant.agent.debug`，读取工作流及模型为 200。用户授权的新测试成员在临时获得两个开发动作及仅本工作流 edit 共享后，使用相同地址与正文、调用键 `e2e-kunlian-authorized-member-test-20261207-01`，仍返回 **403**，request_id=`2541baec99e48ec09b73af773cb33bee`。平台给该共享成员返回 can_edit_access=true、can_manage_access=false，前台仅显示登记信息编辑，未开放在线测试。

现有管理员另行执行正常「同步调用定义」：`POST /tenant/api/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tool`，JSON 正文 `{}`、调用键 `e2e-kunlian-7d51-tool-definition-20261207-01`，返回 **409 / STATE_CONFLICT**，request_id=`c652b9983c7275141d6545e8e2d56892`。需对方核对这两处服务端状态与资格判断，不能将拒绝计作毕昇引擎执行失败或端到端通过。

104 只读复核目标连接批次 7491 / 7491、PUBLISHED、有效期内，新测试成员已映射为用户 23、ACTIVE / SUCCEEDED，真实 Worker 就绪；版本 24 仍无正式运行记录。没有修改线上实现、适配器开关或原管理员权限。

## 已开通的测试统一账号

用户确认管理员密码后，`bisheng-workflow-tenant` 已通过正式租户登录接口认证，未修改原管理员凭据。通过该管理员创建邀请并完成正式统一账号注册，已开通 `kunlian-e2e-20261207@example.invalid`，member_id=`43214aea-afb9-4cde-b662-12fb06704811`。注册后撤销了邀请；已在前台正常输入测试账号密码、进入目标租户工作台，再切换到开发中心工作流页。

用户明确授权后，已临时增加 `workflow.create`、`tenant.agent.debug` 和仅指定工作流的 edit 共享，真实前台确认可见该工作流，但在线测试仍受上述资源管理资格限制。复测结束后已撤回全部三项临时权限，撤回接口与读回均确认成功；前台再次刷新后工作流列表为空、新建按钮禁用。当前仅保留默认 MEMBER 及原有 `tenant.entry.studio`、`tenant.studio.menu.assets.workflows`、`asset.read` 三项自定义联调角色权限。没有授予平台管理员、租户管理员或资源所有者角色，也没有待用户再次确认的扩权动作。

先前误建的同名 PLATFORM 员工是另一个账号域的记录，仍无平台角色或权限，不能与已登录的租户统一账号混淆。密码、邀请令牌及会话凭据均保留在运维侧 0600 私有文件中，不进入本登记文件。

证据：[前台与测试身份核查](../reviews/evidence/kunlian-workflow-20261207/frontend-account-onboarding.json)、[正式测试准备拒绝](../reviews/evidence/kunlian-workflow-20261207/formal-test-preparation.json)、[本轮授权、复测和撤回](../reviews/evidence/kunlian-workflow-20261207/authorized-test-and-revocation.json)。截至此次核查，前台真实工作流执行仍未完成。
