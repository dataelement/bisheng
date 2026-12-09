# 104 Redis v1 联调记录与执行阻塞（2026-12-09）

目标：`7d51e7f9c84f4a2aac5decc77ff74456`，发布版本 **25**。分支：`feat/v3.0.0/118-kunlian-integration`。

**身份、目录和真实授权已打通；实际执行仍被拒绝。当前卡在执行协议切换，不是身份或权限数据没有同步。**

| 环节 | 实测结果 |
| --- | --- |
| Redis mTLS、独立 ACL、双向收发 | 通过，SQL Inbox/Outbox 持久化 |
| 昆联身份 → 毕昇 | 9 条记录 APPLIED；仅映射现有本地租户 2、用户 2/23，不复制管理员权限 |
| 毕昇目录 → 昆联 | 工作流 25 版、`READ_ONLY / USER / NONE`；目录快照获对方 APPLIED |
| 昆联授权 → F048 → 昆联回执 | 查看、执行 invoke 授权 APPLIED；真实 F048 操作 FINALIZED；平台读回 APPLIED |
| 撤销授权 | 修订 2 FINALIZED，移除适配器 Viewer 后实际 use 检查拒绝；原两项 Owner 保留 |
| 恢复与稳定性 | 同一 grant_id 修订 3 FINALIZED / APPLIED，use 恢复；观察 205 秒、3 条对端 checkpoint，未再反复暂停 |
| 平台工具同步 / 测试准备 | 均 200，测试准备 ready |
| 实际调用 / 结果返回 | **未通过**：schema 200，旧运行接口 403，平台工具记录 `TOOL_NOT_DISPATCHED` |

## 1. 已通过的真实授权接口

使用平台现有租户管理员的正常会话、CSRF 和独立幂等键调用前端实际使用的业务接口；这与目录专用 X-API-Key 查询接口是不同的接口族。

```http
PUT /tenant/api/studio/external-redis/grants/grant-workflow-e2e-7d51-owner-20261209?integration_id=bisheng-workflow
Content-Type: application/json

{"grantee":{"kind":"USER","user":{"iss":"http://ai-idp.comlansh.com:30001","sub":"a190cff1-7ec7-4dd3-90c2-53f6a25deda7"}},"resource":{"resource_type":"WORKFLOW","resource_id":"7d51e7f9c84f4a2aac5decc77ff74456","version_id":"25"},"permission":{"actions":["VIEW","EXECUTE"],"execution_operation_ids":["invoke"],"data_scope":{"kind":"NONE"}}}
```

首次返回 **200 / OK**，request_id=`9465cf6c509bafcec280f70ad993ac0e`，`data` 如下：

```json
{"event_id":"5f157d36-360d-49f9-b1a3-f403dda3d0a3","decision_id":"97e9396f-2673-4334-89b8-5acb6cd867f2","revision":"1"}
```

104 在入向序号 **4384** 处理该真实事件，F048 FINALIZED。平台 `GET /tenant/api/studio/external-redis/grants?integration_id=bisheng-workflow&page_size=20` 读回 `receipt_status=APPLIED`、`effective_status=APPLIED`。同一授权修订 2 的撤销事件为 `368ef031-eb8f-415e-a3df-7f4a3a3a9ff3`，修订 3 的恢复事件为 `52707a93-8e18-44da-a011-bf322bed6e6b`；三次均 FINALIZED。最终平台读回修订 3 APPLIED，request_id=`d12a3fdaacc94152465d2acb8d37d8de`。

最终核对时水位为入向 **4406/4406**、出向已发布及对方确认 **109/109**，无协议缺号、冲突、隔离或投递失败；原快照请求与首批 72 条消息摘要在进程重建后保留。完整脱敏证据见 [integration.json](./evidence/kunlian-redis-v1-20261209/integration.json)。

## 2. 现在具体卡在哪里

测试 ID：`a7439b4968532ad57f389cda3306ff0c`。首轮 run_id：`b95e60747d5f2dcd6cf414f620934678`；带 HTTP 元数据核对的诊断 run_id：`7c8380966418488fda7ad659f2ff35a8`。

```mermaid
flowchart LR
    A[身份快照 APPLIED] --> B[目录快照 APPLIED]
    B --> C[授权下发 / F048 FINALIZED / APPLIED]
    C --> D[平台测试 ready / 审批 approved]
    D --> E[schema GET 200]
    E --> F[旧 workflow-runs POST 403]
    F --> G[TOOL_NOT_DISPATCHED / 无实际结果]
```

104 在 **2026-12-09 04:37:54–55 UTC（12:37:54–55 台北时间）** 观察到以下真实请求，只采集方法、路径、状态和指定头的存在性，没有记录票据、报文或参数正文：

| 请求 | 返回 | 新执行票据 / 网关证明 |
| --- | --- | --- |
| `GET /api/v2/kunlian/workflows/7d51e7f9c84f4a2aac5decc77ff74456/schema` | 200 | 无 / 无 |
| `POST /api/v2/kunlian/workflow-runs` | **403** | **无 / 无** |

平台调用输入为 `{"question":"e2e-kunlian-20261207-7d51-smoke"}`，审批已通过。平台 run 虽显示 succeeded，但工具记录为 failed / `TOOL_NOT_DISPATCHED`，不能计为业务执行成功。此次观察未采集原生 403 响应正文，不推测其字段。

毕昇 `KunlianRuntimeService.submit/authorize_run` 明确要求纳管工作流携带已验证的 `kunlian_execution_v1`；缺少时在运行受理前拒绝。当前 `mode=managed`、`execution_enabled=false`，源平台仍走旧运行适配器。这是执行协议及部署前置条件尚未完成，继续补 Owner 或同步身份不能解决。

## 3. 对接方与毕昇接下来各核对什么

1. **对接方派发端**：查诊断 run_id=`7c8380966418488fda7ad659f2ff35a8`、call_id=`chatcmpl-tool-96f2b3664270a115`，确认为何仍使用旧运行路由。工具最终为 failed / `TOOL_NOT_DISPATCHED`，不要仅以 run succeeded 判断执行成功。
2. **对接方签发端**：确认真实 `integration_execution` 签发和 `/oidc/introspect` 已部署，能返回文档约定的 `token_kind=integration_execution`、真人、固定资源/版本/操作、grant_id/当前修订、参数摘要和 cnf。普通 SSO、目录 Key、Redis 密码均不能替代。
3. **双方部署**：登记实际执行 audience、sender_client_id、HTTP 派发客户端证书指纹及 mTLS 入口。毕昇网关必须真实验证客户端证书，再生成内部网关证明；Redis 客户端证书不证明 HTTP 请求经过 mTLS。目前这部分部署未完成，不能只打开执行开关。
4. 上述条件就绪后，按文档新入口提交，重跑同一工作流并同时核对平台工具完成、毕昇持久运行 SUCCEEDED 和精确结果：

```http
POST /api/v2/workflow/invoke
Authorization: <该入口已登记的原生业务认证>
X-Kunlian-Execution-Token: <真实签发的 integration_execution 票据>
Idempotency-Key: <票据绑定的 call_id>
Content-Type: application/json

{"workflow_id":"7d51e7f9c84f4a2aac5decc77ff74456","workflow_version_id":"25","input":{"question":"e2e-kunlian-20261207-7d51-smoke"}}
```

网关证明头由受信网关产生，外部调用者不能自行填写。具体签名约定见 [部署说明](../deployment-kunlian/redis-v1-adapter.md#受控网关证明)。历史 shadow 模式下的正式 HTTP 回显已成功，不能替代此次 managed / v1 执行验收。

## 4. 本轮修复与环境边界

- `45d6d3a3f9`：F048 共享模型按工作流实际动作取交集，避免 Viewer 因文件 download 动作被错误拒绝；保留宽权限模型拒绝。
- `db01342e64`：checkpoint 允许对端最多超前 5 秒，修复约 1 秒时差引起的反复暂停；超过 120 秒、超前超过 5 秒及序号缺口仍拒绝。6 个边界测试先复现 2 项失败，修复后适配器与关联 F048 共 **120 项通过**，Ruff、架构守卫通过。
- 104 原系统时钟快约 153 秒，已用校验过的硬件 RTC 校准；仍需配置持续 NTP 同步。原配置保留，新配置和私密凭据分别挂载；API、Worker 同步更新，旧 HTTP 身份写源已冻结。旧镜像回退脚本已加 managed 对账保护。
- 当前仅原登记所有者用户 2 获得本次 Redis 查看/执行授权；用户 23 的原 Owner 行保留，但 Owner 不绕过 managed 准入。该固定版本纳管后不开放原生编辑或权限写入，其他成员的执行尚未验收。
- 目录专用 X-API-Key 未取得：现有用户同步 Key 在旧用户同步接口 200，在 IdP 的 `/api/v1/integrations/redis/platform` 返回 401，request_id=`495a262eee94a7a0212b5185adac59af`。已检查平台现有凭据设置，未发现该 Key 的签发入口。需对接方开通 `directory.read`、`event-status.read`；此 Key 不阻塞本轮已经完成的 Redis 业务收发和授权验证。
- 未验收：统一执行凭证、HTTP mTLS 网关证明、managed 实际执行与结果返回、DM8 和多副本。当前不能标记完整 v1 E2E 或上线就绪。
