# 昆联工作流正式执行联调通过（2026年12月9日）

工作流 `7d51e7f9c84f4a2aac5decc77ff74456`、ONLINE 版本 `25` 已跑通：原所有者授权 → 用户资源令牌兑换 → 工作流首绑 → 调用定义同步 → 测试准备 → 平台实际调用毕昇 → 结果回传。平台 run、工具调用、测试记录和毕昇正式会话均成功。本轮没有修改业务代码。

## 本次补齐的配置与数据

- 用户已明确授权原所有者 `bisheng-workflow-tenant` 向客户端 `bisheng-workflow-test` 新增 `platform.workflow.bind`。正常用户同意接口返回 **200**，新登录令牌内省为 **active=true**，包含该 scope。
- 104 Gateway 的 `custom.kunlian.scopes` 原来只有五项，缺少新增 scope。其代码严格校验返回 scope 必须属于配置集合，因此扩展 scope 的登录回调出现 `400 / LOGIN_INVALID`。仅补入 `platform.workflow.bind` 并重启 Gateway 后，正常回调 **303**、工作流页面 **200**；没有放宽令牌校验。
- **用户资源令牌受众使用 `moduvela-platform-resources`**，新 scope 兑换返回 **200**。对照把资源受众填成 `bisheng-workflow-test`，读取和首绑 scope 都返回 `400 / invalid_grant`。说明文档中的执行票据受众不能直接套用于这次用户资源令牌兑换；本轮没有修改全局资源受众配置。
- 核对原所有者为毕昇用户 `2` / 租户 `2`、工作流创建者，且具备 F048 edit 后，以正式兑换的资源令牌提交唯一工作流首绑，返回 **200**。没有用原始 SSO Access Token 替代资源令牌。

Gateway 配置已在 104 备份，除新增这一项 scope 外，解析后的其他配置保持相同；用户 scope 同意与工作流绑定均已保留。

## 实际接口结果

平台地址为 `http://ai-gateway.comlansh.com:30001`，身份服务地址为 `http://ai-idp.comlansh.com:30001`。

| 操作 | 请求要点 | 结果 | request_id |
|---|---|---|---|
| POST `/oidc/consent`（身份服务） | 原所有者、原客户端，仅新增 bind scope | 200 | `501d1d129fef311b6e7e441f4e64e049` |
| POST `/oidc/token`（身份服务） | Token Exchange，audience=`moduvela-platform-resources`，scope=`platform.workflow.bind` | 200，资源令牌有效期 120 秒 | `dcbaa30a84928511256e563cde965a53` |
| POST `/api/platform/v1/workflow-access/bindings` | `{"external_workflow_id":"7d51e7f9c84f4a2aac5decc77ff74456"}` | 200，resource_id=`ew_4fbf00e1cbf144228de90b546f719b98` | `0d196e62ed59ebd8c5cc0b2ca03cf600` |
| POST `/tenant/api/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tool` | `{}` | 200，固定版本 `25` | `eca730c301358466632cc25b7d9a083f` |
| POST `/tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests` | model=`model-166f91d8-575b-4e08-aabe-2ab3fccd0f0b`，model_source=`platform` | 200，随后 ready | `7d7411532eaea5e2b5fa081abd63c603` |
| POST `/tenant/api/v1/runtime/sessions` | `{"category":"test"}` | 201 | `0c739e1875f5410ca347ad7db9a5c9ce` |
| POST `/tenant/api/v1/runtime/sessions/ddcae97ec060e6d8f3d187d00c05e910/runs` | 上述测试 agent / release，指令调用工作流并传入下面的 question | 202，最终 succeeded | `62797bbe05ac70238d34be49a2e02e97` |

首绑幂等键沿用 `e2e-kunlian-first-bind-7d51-20261208-01`。运行使用独立且固定的 session / run 幂等键；没有因中间状态重复发起工作流。平台工具确认也核对了同一资源、版本 `25` 和准确的 question 后才批准。

## 执行和结果核对

| 记录 | 标识 | 最终状态 |
|---|---|---|
| 平台 test | `d94243b772eca1dc3d6cab9492b40be1` | succeeded，关联下述 run |
| 平台 run | `903e0a600708ea7f4b29b8139d4520de` | succeeded |
| 平台 session | `ddcae97ec060e6d8f3d187d00c05e910` | 已创建且用于上述 run |
| 毕昇正式 workflow session | `acea3998275a4a50801571d5b1c98c91` | SUCCEEDED，版本 25 |

业务输入：

```json
{"question":"e2e-kunlian-20261207-7d51-smoke"}
```

毕昇持久化的实际输出与预期完全相等，平台工具记录为 completed、无错误码，平台最终答复包含相同结果：

```json
{"result":"e2e-kunlian-20261207-ok: e2e-kunlian-20261207-7d51-smoke"}
```

首个测试状态读取曾短暂返回 403，后续同一账号、同一测试接口已恢复 200 / ready，没有额外调整角色。执行结束后，测试记录也从 pending 更新为 succeeded，并关联实际 run_id。

## 验收边界

原 `/tool`、`/tests` 的 403 在上述配置与首绑完成后已消失，当前没有阻塞这条执行链路。未取得对方内部拒绝日志，因此不追认每次历史 403 / 409 的具体内部原因。

这次通过的是指定工作流版本 25 的正式 HTTP 执行和结果回传，不再只是原生 UI Preview。Redis v1 适配器仍未在 104 部署，其共享 Stream、权限事件及恢复能力不在本次通过范围内；其他工作流、其他账号和错误恢复场景未复测。

完整脱敏证据：[authorized-first-binding-e2e.json](./evidence/kunlian-workflow-20261209/authorized-first-binding-e2e.json)。前两轮记录保留在 [12月8日首绑前置条件复测](./kunlian-workflow-first-binding-retest-20261208.md) 中。
