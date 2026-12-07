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

用户提供的平台管理账号已正常登录，其身份属于 platform 管理域，identity_id=`091d7dbc-fcc0-4180-ac7d-5eb42d36697f`。平台工作流服务接入列表为空；目前未取得 workflow_execution 票据。后台为目标租户登记的入口为 `http://172.16.1.191:30080/t/ec422b55dc3944b59420a5f29d32f49c`，本机访问无有效响应、104 连接超时；同一路径在当前公网网关上为 404。需要对接方提供真实可达的租户运行入口或正式票据签发接口。

私有执行清单已准备在运维端，固定版本 24、上述调用键及输入。票据使用权限 0600 的文件交付；账号密码、平台 Cookie、CSRF 和执行票据均不纳入本文件或联调证据。

证据：[上线与原生执行](../reviews/evidence/kunlian-workflow-20261207/workflow-online-native-probe.json)、[平台登录与入口检查](../reviews/evidence/kunlian-workflow-20261207/platform-ticket-access.json)。新增 Redis 适配器仍未部署／启用，本文继续验证现有原生工作流协议。

## 界面发起方式

用户优先选择直接从界面发起实际运行，这可以由平台完成正常签票与调用，不要求手工交付票据。已在 `/platform/tenants` 界面确认目标租户，详情中的专属链接仍指向上述不可达私网地址，租户操作菜单只有「配置 / 续期」和「冻结租户」，当前提供的管理页面未见工作流运行控件。需要可达的实际运行页；进入后选择同一工作流、版本 24，填入上述合成输入，核对页面结果与对应正式会话。
