# 平台 Workflow 在线测试准备拒绝：最小复现与联调交接

目标为 `7d51e7f9c84f4a2aac5decc77ff74456`，平台登记 operation_id=`0b99849647a24dc6b4912868480d538c`，当前发布版本 **25 / e2e-echo-ui-20261207**。

截至 2026-12-07，本轮将失败定位到平台测试准备链路：真实租户管理员请求得到 **403 / PERMISSION_DENIED**，没有返回测试 ID、执行票据或工作流 session_id。同一追踪窗口内，104 收到平台的版本读取并返回 200，未观察到目标 Workflow schema、候选执行或正式运行受理请求。毕昇侧两个真实主体的 visible/edit/use 及当前版本 schema 服务检查通过。

该证据不能进一步区分平台内部的路由授权、资源绑定、模型资格、执行配置或代码缺陷；也不能排除平台执行配置指向另一个服务。现有平台/租户审计查询未提供拒绝分支，用户没有第三方后端日志或服务器访问方式。当前无法从毕昇工作区直接修复这个平台拒绝条件，正式执行与结果查询仍未通过。

## 最小复现

使用现有 `bisheng-workflow-tenant` 的真实 TENANT 会话。刷新 `/tenant/console/session`，保持服务端 Cookie，并使用响应的 `X-CSRF-Token`。不要在排查材料中粘贴这些凭据。

```http
POST http://ai-gateway.comlansh.com:30001/tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests
Accept: application/json
Content-Type: application/json
Origin: http://ai-gateway.comlansh.com:30001
Referer: http://ai-gateway.comlansh.com:30001/tenant/studio/assets/workflows
X-CSRF-Token: <当前会话响应值>
Cookie: <当前租户会话>
Idempotency-Key: e2e-kunlian-final-trace-test25-20261207-01
```

```json
{"model":"model-166f91d8-575b-4e08-aabe-2ab3fccd0f0b","model_source":"platform"}
```

本轮实际响应 HTTP **403**：

```json
{
  "code": "PERMISSION_DENIED",
  "message": "PERMISSION_DENIED",
  "data": null,
  "request_id": "a362a1a40c40e22ae581f836ffe4511d"
}
```

路径和正文与已加载前端 `0bass9623nd66.js` 模块 722407 的 `prepareTest` 一致；这个准备接口通过 URL 选择登记记录，正文只发送 model/model_source，不发送 workflow_version_id 或 question。模型来自该管理员实际查询到的可用模型列表，unavailable_reason 为空。当前会话的 CSRF 响应头、Cookie 和 session 正文字段一致；刷新会话后立即发起同一形状请求也返回 403，request_id=`1c83ba879a42dfff97bedb9502981a19`。

管理员具有 ACTIVE / TENANT_ADMIN，158 项权限；`workflow.create`、`tenant.agent.debug`、`tenant.agent.use`、`asset.read` 的范围均为 TENANT_ALL。平台登记返回 can_manage_access=true、can_edit_access=true、ONLINE、current_version_id=25、refresh_pending=false。

同一正文改用管理 API 前缀 `/tenant/api/studio/workflow-creations/{operation_id}/tests` 返回 404 / NOT_FOUND，不能作为可用的替代执行接口。console 下的工作流列表和 Agent 列表 GET 均返回 200；因此也不能把本次失败泛化为整个 console 不可访问。

## 关联请求和 104 追踪

| 操作 | 实际结果 | request_id |
|---|---|---|
| GET `/tenant/api/studio/workflow-creations/{operation_id}/management` | 200，当前版本 25 | `a12b41c3998bbef8c6128d1e6501094b` |
| POST `/tenant/api/studio/workflow-creations/{operation_id}/tool`，正文 `{}` | 409 / STATE_CONFLICT | `02c19377ed4ae883389b00bb24236113` |
| POST `/tenant/console/studio/workflow-creations/{operation_id}/tests`，正文见上 | 403 / PERMISSION_DENIED | `a362a1a40c40e22ae581f836ffe4511d` |

在这三次顺序请求前启动 104 后端容器的 40 秒只读 v2 HTTP 元数据追踪。只保留方法、路径、允许的主体查询字段和状态码，不保存原始报文、Authorization、Cookie、CSRF 或业务正文。捕获到唯一相关连接：

```text
GET /api/v2/kunlian/workflows/7d51e7f9c84f4a2aac5decc77ff74456/versions
user_account=毕昇-WORKFLOW
HTTP/1.1 200 OK
```

实际毕昇审计同样记录用户 2、GET versions、200，trace_id=`47b6f8e7127f458e8b0e32d97f3805d9`。该窗口未观察到目标 schema、`/api/v2/workflow/invoke` 或 `/api/v2/kunlian/workflow-runs`。追踪在认证之前观察入口，补足了此前“认证后审计没有记录”的局限；它仍仅覆盖这一个容器及该时间窗口，不代表第三方其他下游。两端时钟存在偏差，关联依据为顺序正例和捕获窗口，未直接等同绝对时间戳。

104 通过真实身份解析复核：原管理员为用户 2 / 租户 2，测试 Owner 为用户 23 / 租户 2，visible/edit/use 六项全部允许。正常 Workflow schema 应用服务在不指定版本及明确指定 25 时均成功，必填输入为 question:string，输出为 result:string。明确指定旧版本 22 返回 10571 / HTTP 409。此为服务检查，未冒充平台实际发出的 schema HTTP 调用。

平台同时保留创建时 version_id=22 和 current_version_id=25，需对方核查同步调用定义实际选择哪个版本；当前没有观察到 schema 请求，不能据此认定 409 就是版本参数错误。

## 对方需核查的具体条件与恢复验收

1. 按上述两个失败 request_id 定位内部拒绝分支，给出实际要求的 permission_code、scope、owner/binding 条件或未就绪配置项。尤其核对 TENANT_ADMIN + TENANT_ALL + can_manage_access=true 为何仍被测试准备拒绝。
2. 如果已发起下游调用，提供实际目的主机、路径、主体参数、版本、状态和脱敏错误体；若目的地是 104，可用上面的成功版本读取 trace 对照。不要提供密钥或完整票据。
3. 核对调用定义为何 STATE_CONFLICT，实际选择的版本应与当前发布 25 一致。若实际要使用历史版本，需先统一双方契约。
4. 平台准备接口正常返回 test_id 后，继续轮询准备状态、正常创建 runtime 测试会话并提交运行，保留实际 run_id、毕昇 session_id、终态和输出。真实发起者若为测试账号，票据主体应为用户 23 对应的 sub，不以原所有者替代。
5. 按 [候选 HTTP 执行登记](./kunlian-7d51-execution-handoff-20261207.md) 验证实际受理、同意图查询及精确结果回显。未取得正式会话之前，不将既有 Workflow Preview 的成功结果计为该接口通过。

完整脱敏证据：[platform-agent-403-diagnosis.json](../reviews/evidence/kunlian-workflow-20261207/platform-agent-403-diagnosis.json)。本轮没有修改实现、线上配置、角色、授权或工作流版本；用户要求保留的毕昇单工作流 Owner 继续保留。
