# 昆联工作流真实调用联调登记

日期：2026-12-04。目标为既有 `workflow_execution` 协议；不使用尚未部署的 Redis v1 `integration_execution`。

## 已准备的毕昇测试资源

| 项目 | 登记值 |
|---|---|
| 毕昇测试服务器 | 192.168.106.104，主机 shanghang-node104 |
| 公网 Origin | http://110.16.193.170:50055 |
| OIDC 发行方 | http://ai-idp.comlansh.com:30001 |
| 已有应用客户端 | bisheng-workflow-test |
| 昆联租户 | ce767a2d-e46a-4e11-bd1d-50c8ea4ef4b7 |
| 测试发起者 iss | http://ai-idp.comlansh.com:30001 |
| 测试发起者 sub | a190cff1-7ec7-4dd3-90c2-53f6a25deda7 |
| 最近登记过的 Workspace | 94b78176-c34d-4ef1-9b8f-1722210910f3；由昆联按当前接入登记再次核对 |
| 毕昇内部租户／用户 | 2／2；已通过当前可信身份和 F048 使用权限检查 |
| 专用工作流 | adf7417245304f7e839be985a7cd7a90 |
| 固定发布版本 | 23 |
| 名称 | e2e-kunlian-20261204-echo |
| 测试输入 | `{"question":"e2e-kunlian-20261204-smoke"}` |
| 预期输出 | `{"result":"e2e-kunlian-20261204-ok"}`；为合成固定文本，尚未做真实委托执行验收 |
| 建议本轮逻辑调用键 | e2e-kunlian-20261204-smoke-01；首次发起前由昆联与毕昇共同冻结，此后同次调用一直复用 |

该工作流只有开始、文本输入、文本输出和结束节点，不调用模型、工具、代码或外部数据。通过现有创建、配额、所有者权限投影及发布服务创建，已校验内部执行材料和对外输入输出契约。没有改动原有工作流。

## 需要昆联核查的资料回调

目标：`POST http://ai-gateway.comlansh.com:30001/api/v1/integrations/bisheng-workflow/snapshots`。

- 发布后自动持久事件：`workflow-sync-a26b50da36204517b012b425ae5f6eef`。
- 104 Outbox 状态 FAILED，首次投递 HTTP 404。
- 同一原事件的诊断：无效签名返回 401，request_id `31918ffc389970f36ec08e9d7ca8fa6e`；有效签名返回 404，request_id `4cb53c3725476641db3f40423aa91c53`。
- 两次响应均为 text/plain。尚不能据此确定是注册源、工作流可见性／回查还是受保护路径的后续路由问题，需要昆联按 request_id 查具体处理位置。
- 原事件与原正文已保留，不换事件号、不修改已发正文。问题修复后按原事件显式恢复投递并核对实际目录落地，不能把 202 收件当成目录最终生效。

## 需要昆联准备的真实执行入口

请使用上述已登记应用、租户、自然人及固定发布版本，准备或触发一次真实的昆联运行，按现有用途签发 `workflow_execution` 票据。由昆联从可信运行意图生成 context_id、资源版本、用途及相应约束；毕昇不自行伪造这些身份或票据。

需要验证：POST `/api/v2/workflow/invoke` 固定版本受理，原操作查询、会话查询、同键同意图重试、同键异体冲突及失权／越租户拒绝。查询和取消使用各自已登记用途，不能默认任意调用票都具备这些权限。

当前 104 入站实现读取 `platform_agent.resource_audience=moduvela-platform-resources`；需与昆联实际 workflow_execution 票据的登记受众核对。没有取得真实票据前不根据模拟值改动受众配置。

票据通过权限 0600 的文件交付给执行工具，登记文档、URL、日志及联调证据均不包含票据或客户端秘密。可用 `scripts/kunlian_workflow_integration.py run --manifest ...` 继续原调用。
