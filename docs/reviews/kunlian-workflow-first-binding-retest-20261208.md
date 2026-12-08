# 昆联工作流首绑前置条件复测 2026年12月8日

目标为 `7d51e7f9c84f4a2aac5decc77ff74456`，ONLINE、当前发布版本 25。对方更新了同名说明文档，补齐首绑请求体 `{"external_workflow_id":"7d51e7f9c84f4a2aac5decc77ff74456"}`，声明客户端已开通 workflow 相关 scope，执行票据受众为 `bisheng-workflow-test`。

## 两个准备接口仍为403

使用现有真实租户管理员与新的复测调用键：

| 操作 | 实际结果 | request_id |
|---|---|---|
| POST `/tenant/api/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tool`，正文 `{}` | 403 / PERMISSION_DENIED | `0e2d35a600d3c7739c2bb937b339c08c` |
| POST `/tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests`，正文与首轮相同 | 403 / PERMISSION_DENIED | `7af72bb0afd1fb17320a5ad3e9ef1a31` |

调用键分别为 `e2e-kunlian-tool25-retest-20261208-02`、`e2e-kunlian-prepare25-retest-20261208-02`。均未返回 test_id 或正式工作流会话。

## 已推进到真实用户令牌和新增scope授权

1. 在 104 通过真实身份解析得到原所有者用户 2 / 租户 2，sub=`a190cff1-7ec7-4dd3-90c2-53f6a25deda7`；工作流业务创建者为用户 2，F048 edit 检查通过。
2. 发现原所有者 SSO Access Token 过期后，已使用真实租户管理员会话，经正式应用入口、OIDC bridge、授权码和 PKCE 回调重新登录。没有伪造用户、服务端会话或票据。
3. 内省新登录的原所有者令牌为 **200 / active=true**，client_id=`bisheng-workflow-test`、sub 与 tenant_id 均正确。实际 scope 仅为 openid、profile、platform.resources.read、platform.model.invoke、platform.agent.invoke，尚不含 platform.workflow.bind。
4. 按现有 SDK 用旧受众 `moduvela-platform-resources` 兑换 platform.workflow.bind 资源令牌，返回 **400 / invalid_target**，request_id=`6fce7d9b5ea64b037e1206ef5298bcf8`。
5. 按新登记受众 `bisheng-workflow-test` 兑换，返回 **400 / invalid_grant**。对照普通读取 scope 也失败，见下表。不能仅凭该结果认定新增用户授权是唯一原因。
6. 在正常 OIDC 请求中显式申请新增 platform.workflow.bind 后，身份服务进入 **`/sso/consent` 用户授权确认页**。截至本轮结束，尚未提交同意，也未提交首绑。

| 令牌核查 | 实际结果 | request_id |
|---|---|---|
| 新登录用户令牌内省 | 200，active=true，客户端及用户匹配 | `8116f8dac6928da67eae0b9257510ab5` |
| audience=bisheng-workflow-test，scope=platform.resources.read | 400 / invalid_grant | `158dbda81f12fc016481e060c39ed655` |
| audience=bisheng-workflow-test，scope=platform.workflow.bind | 400 / invalid_grant | `17a18583ef684123d8e59f5195064f62` |

## 待确认的具体操作

拟为原所有者 `bisheng-workflow-tenant` 向已登记客户端 `bisheng-workflow-test` 新增一次 OAuth 用户同意，仅新增 platform.workflow.bind。该 scope 会保存在用户对客户端的授权记录中，并赋予客户端以该用户身份进行工作流绑定的资格；实际联调操作只针对本工作流。

得到明确同意后，按正式协议重新登录并提交该新增 scope 的同意，再用正式 Token Exchange 换发的资源令牌调用：

```http
POST http://ai-gateway.comlansh.com:30001/api/platform/v1/workflow-access/bindings
Authorization: Bearer <正式兑换出的用户资源令牌>
X-Idempotency-Key: e2e-kunlian-first-bind-7d51-20261208-01
Content-Type: application/json
```

```json
{"external_workflow_id":"7d51e7f9c84f4a2aac5decc77ff74456"}
```

绑定调用键尚未用于实际 POST；后续同一首绑意图的重试沿用该键。若正式资源令牌兑换仍失败，停止首绑并按上表请求标识核查，不以原始 SSO Access Token 替代资源令牌调用该接口。

自动审批拒绝了代提交新增 OAuth 用户同意并在兑换失败时使用原始用户令牌调用首绑接口的方案，理由为现有“重新复测”授权不足以明确覆盖持久的新 scope 授权与敏感凭据转交。本轮没有执行被拒绝的操作，后续方案已去掉原始用户令牌替代路径，等待用户明确同意新增 OAuth 授权及指定首绑。

## 验收边界

104 当前仍期望 `moduvela-platform-resources` 执行受众；对方新登记为 `bisheng-workflow-test`，该差异尚未修改或经过实际执行票据验证。工作流仍为版本 25，正式运行记录为 0。本轮只刷新了正常 SSO 登录，没有修改线上配置、角色或毕昇资源权限，没有提交新增 scope 同意或首绑。

完整脱敏证据：[retest-with-binding-scope.json](./evidence/kunlian-workflow-20261208/retest-with-binding-scope.json)。对方更新说明的原文副本见 [首绑说明](./evidence/kunlian-workflow-20261208/counterparty-first-binding-update-20261208.md)。
