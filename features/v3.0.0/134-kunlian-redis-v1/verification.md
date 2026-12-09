# F134 本地验证记录（2026-12-04）

已在 `feat/v3.0.0/118-kunlian-integration` 独立工作区开发首版代码，基线为 `778817048d79cd6b0c40fa119dd0df5f3d9e2113`。截至 2026-12-04，所有更改尚在本地；未推送、未部署、未修改 104 环境。本轮按用户要求先开发，环境和对方接口问题单独协调。

## 结果

- Python **3.11.13**；选定回归 **280 passed / 1 failed**，无 error 或 skip。
- 本次新增协议/适配器测试 **67 项全部通过**，包括文档六条工作流样例、SQL 持久收发、崩溃重读、原字节重发、序号缺口、修订冲突、快照切换、F048 冻结计划与未知结果、角色变更、管理员限制、停传输仍拒绝准入、入站 audience、网关证明和 ASGI 幂等调用。
- 唯一失败：`test/permission/test_f048_api_process_runtime.py::test_api_runtime_injects_facade_into_business_loaders`，`SkillPermissionAdapter` 缺少 `_loader`。在基线 HEAD 的独立归档目录重跑同一用例，复现同样的异常及断言位置；未改动该无关问题。全组 pytest 实际退出码仍为 1，不宣称全仓测试通过。
- 54 个改动/新增 Python 文件 Ruff check/format 通过；逐文件架构守卫 **0 violation / 0 warning**；补充新模块守卫名单。原候选入口的跨 API 导入已改为现有 application 认证端口，并保留旧身份输入拒绝检查。
- QA 参考文档按主仓模板检查：16 条用例、每行八列、结果列全部保留「待执行 / —」。配置示例没有交付密码、令牌或证书内容。

机器可读结果和完整用例选择见 [local-validation.json](../../../docs/reviews/evidence/kunlian-redis-v1-20261204/local-validation.json)。测试使用独立 SQLite 文件与 Redis/HTTP/F048 边界替身，不依赖真实中间件。ASGI 测试验证端点、校验和持久调用绑定，运行边界使用替身；现有运行回归另行覆盖原生引擎与节点中止。不得把二者组合表述成公网端到端通过。

## 实现边界

只服务 `bisheng-workflow`。默认 disabled/shadow；shadow 不写本地业务授权、不发送真实目录、不回 APPLIED。managed 明确冻结旧源并建立新身份/目录基线，停传输不会解除已有 managed 边界。

本次只开放已映射自然人、固定版本、可验证的线性文本工作流，数据范围为 NONE。EDIT、AGENT、SCOPED 不公布，按协议明确拒绝。没有自动创建外部租户/账号或复制管理员角色；现有 Owner 负责登记与本地资格。F048 仍为实际权限权威，创建者来源保留；本地授权执行身份显式登记，不能代替业务执行用户。

## 待环境验收

真实专用 Redis 业务消息、MySQL/DM8 锁与事务、OpenFGA 最终投影、对方 v1 生产者/回执/执行凭证、受控网关证明生产端及公网闭环均 **NOT_RUN**。现有 HTTP snapshots 404 的地址和登记由对接方核实，本轮没有修复服务器或绕过认证。

启用与恢复步骤见 [部署说明](../../../docs/deployment-kunlian/redis-v1-adapter.md)，QA 执行见 [test-cases.md](./test-cases.md)。这些项目通过前保持执行开关关闭，不计上线就绪。

## 2026-12-07 提交前复核

用户授权提交、推送该分支并继续真实联调。原临时工作区的 Git 入口及 8757 个未改动基线文件缺失；先完整备份保留文件，再迁移到仓库内独立工作区 `.worktrees/kunlian-integration-20261207`，按原 HEAD 恢复缺失基线文件，没有覆盖开发文件或主工作区。

重跑同一选定回归仍为 **280 passed / 1 failed**，唯一失败仍是原基线 `SkillPermissionAdapter._loader`；新增适配器测试 **67 项通过**。54 个 Python 文件 Ruff check、format 和架构守卫通过，详细结果见 [本轮本地验证](../../../docs/reviews/evidence/kunlian-redis-v1-20261207/local-validation.json)。真实接口复测另行记录；本地新代码尚未部署。

代码已于 2026-12-07 推送，实现提交 `e8f9a11544`。104 使用显式密码认证重试后登录成功；实际后端目录、Redis mTLS/ACL、测试工作流固定发布版本及当前 F048 use 检查通过。原正文有效签名回调仍 HTTP 404，request_id 为 `09fb05d82ddc23b95281841bbeaf8a3c`；详见 [12 月 7 日联调记录](../../../docs/reviews/kunlian-workflow-integration-20261207.md)。真实委托运行仍待票据，新增适配器未部署。

用户随后指定工作流 `7d51e7f9c84f4a2aac5decc77ff74456`：按当前下线状态及版本 22 通过既有资料回调链路投递，**202 ACCEPTED / Outbox DELIVERED**，同事件原正文重试仍 202。紧接着对照原测试 ID 仍 404，支持原记录或来源绑定未就绪的判断；详见上述联调记录。此次没有部署 Redis 适配器，也没有执行工作流，目录最终落地仍待对方核对。

用户继续授权上线及实际执行后，保留原空白版本 22，同 ID 新建并上线文本回显版本 **24**；104 原生引擎实际输出与输入回显预期完全匹配，上线通知 202 / DELIVERED。用户提供的平台账号登录成功，但目标租户登记入口本机及 104 均不可达，尚未取得真实 workflow_execution 票据；正式 HTTP 委托受理及结果查询仍 **NOT_RUN**，不能将运维侧直接引擎运行计作外部端到端通过。请求和证据见 [执行联调登记](../../../docs/deployment-kunlian/kunlian-7d51-execution-handoff-20261207.md)。

前台入口后续已通过用户提供的 `/tenant/login` 及正确 `/tenant/t/...` 路径解决。用户确认原租户管理员 `bisheng-workflow-tenant` 使用与平台管理员相同的密码后，正式租户登录成功。已通过正常邀请／注册流程开通测试统一账号及目标租户成员，注册后撤销邀请；真实前台登录成功，已从工作台切换至开发中心工作流页。原先误建的无角色 PLATFORM 员工属于另一账号域，不与新租户成员混淆。

用户明确授权后，已临时给测试成员增加 `workflow.create`、`tenant.agent.debug` 和仅目标工作流的 edit 共享，写入／读回与真实前台显示均已确认。平台返回 can_edit_access=true、can_manage_access=false，前台只有登记信息编辑、没有在线测试。使用该真实成员会话及实际可用模型提交正式测试准备，仍为 **403 / PERMISSION_DENIED**，request_id=`2541baec99e48ec09b73af773cb33bee`。现有管理员正常同步该工作流调用定义也为 **409 / STATE_CONFLICT**，request_id=`c652b9983c7275141d6545e8e2d56892`。

本轮已按约定撤回上述全部三项临时权限，两次撤回接口为 200，读回确认工作流 private、无共享授权，仅保留测试账号原有 MEMBER 及入口、菜单、资产读取权限。真实前台刷新后新建按钮禁用、列表为空。先前审批阻塞已由用户明确授权解决，目前无再次扩权待确认。

已使用现有租户管理员及其既有权限发起正式工作流在线测试准备：`POST /tenant/console/studio/workflow-creations/0b99849647a24dc6b4912868480d538c/tests`，按当前前端形状提供实际可用 `model` 与 `model_source=platform`，返回 **403 / PERMISSION_DENIED**，request_id=`c9e1d5b0baaa7d7af42395193e255d09`。同一管理员读取工作流、资源授权与模型均为 200，会话包含 `workflow.create` 与 `tenant.agent.debug`。未返回测试 ID 或正式工作流会话，跨平台委托与结果返回仍 **NOT_RUN**，需要对方核查测试准备的服务端权限判断。密码、Cookie、邀请令牌和票据未进入仓库；未改变原管理员凭据或权限，新增 Redis 适配器仍未部署／启用。

104 最新只读复核为目标连接批次 7491 / 7491、PUBLISHED、约 125 秒，小于 600 秒有效期；新测试成员本地用户 23，ACTIVE / SUCCEEDED。真实 Worker 仍就绪，版本 24 正式运行记录仍为 0。完整入参、资源响应与撤权证据见 [授权后复测](../../../docs/reviews/evidence/kunlian-workflow-20261207/authorized-test-and-revocation.json)。本轮只有联调记录更新，没有修改或部署项目实现。

## 2026-12-07 Owner 授权与真实界面运行

用户继续明确要求授予配置所有者、先跑通联调。通过正常 F048 资源授权应用服务，由现有 Owner 用户 2 为测试用户 23 增加仅 `7d51e7f9c84f4a2aac5decc77ff74456` 的 owner 模型，resource_version=2、投影 CURRENT，visible/edit/use 三项检查通过；原创建者受保护授权保留，没有增加租户或平台管理员角色。该单工作流 Owner 授权按本轮要求保留。

测试账号从平台前台 Workflow管理 链接完成真实 OIDC SSO。发现此前版本 24 的输入节点缺少编辑页所需 `tab.options`，补齐这项及表单 `options` 元数据，通过正常版本创建与发布服务上线 **25 / e2e-echo-ui-20261207**；22、24 均保留，输入输出业务逻辑未改，没有修改或部署实现代码。

真实浏览器点击 Run、填写 question=`e2e-kunlian-20261207-7d51-smoke` 并提交后，得到精确回显 `e2e-kunlian-20261207-ok: e2e-kunlian-20261207-7d51-smoke`，页面显示 Run Success 和会话结束。**平台 SSO → 毕昇 Owner → Workflow Preview → 界面结果返回 PASS**。该过程不是运维脚本直接调用引擎，也没有经过候选 workflow_execution 票据受理；ChatMessage 持久行与候选 RunRepository 未发现对应记录，不伪造正式 session_id，不将其计作候选 HTTP 或 Redis v1 E2E。

新 Owner 用户 23 的发布通知被第三方以 403 拒收，原事件保留；原登记所有者用户 2 通过正常服务另行同步当前状态，202 / DELIVERED，request_id=`a277f6bf89803f14bac98ca4ebddf121`，第三方查询确认 current_version_id=25、ONLINE、refresh_pending=false。Native Owner 和已明确授权的平台开发/登记权限齐全时，平台 Agent 测试准备仍 403，request_id=`c04c10207794b9a1b077ece1d6bd0806`。平台临时两项开发动作与登记 edit 共享复测后均撤回，毕昇单工作流 Owner 保留。新增 Redis v1 模块与配置在 104 仍不存在，未启用。

证据：[Owner 与界面执行](../../../docs/reviews/evidence/kunlian-workflow-20261207/owner-ui-execution.json)、[界面兼容图](../../../docs/deployment-kunlian/fixtures/workflow-7d51-echo-ui-20261207.json)。本轮验证为实际界面操作、F048 读回及发布/目录对账；没有实现代码变化，不重复运行无关本地回归。

## 2026-12-07 平台 Agent 委托准备拒绝的后续定位

以现有 TENANT_ADMIN、相关权限 TENANT_ALL、can_manage_access=true 及已同步的当前版本 25 复测，tests 仍 403，request_id=`a362a1a40c40e22ae581f836ffe4511d`；tool 仍 409，request_id=`02c19377ed4ae883389b00bb24236113`。请求正文与实际前端一致，CSRF 一致性通过。104 后端 40 秒只读 v2 HTTP 元数据追踪只捕获到同窗口的版本读取 200，没有目标 schema、invoke 或 workflow-runs 受理；实际审计正例 trace_id=`47b6f8e7127f458e8b0e32d97f3805d9`。管理员与测试 Owner 的真实身份解析及 visible/edit/use 均通过，当前版本 25 schema 应用服务通过。

失败边界为平台测试准备链路，具体内部权限、绑定或配置条件仍无法从现有访问权限判定。用户没有第三方后端日志/服务器访问方式。正式受理、票据及结果查询保持 NOT_RUN；既有界面回显 PASS 不替代此项，Redis v1 部署及业务验收仍未完成。本轮没有修改实现、配置或权限；仅校验脱敏 JSON、文档链接和差异，不重复无关回归。

证据：[平台 403 定位](../../../docs/reviews/evidence/kunlian-workflow-20261207/platform-agent-403-diagnosis.json)，可转交对方的参数和具体核查项见 [最小复现](../../../docs/deployment-kunlian/platform-agent-403-handoff-20261207.md)。

## 2026-12-09 Redis v1 真实环境阶段验证

在指定 104 和目标工作流 25 版上，完成真实专用 Redis mTLS/最小 ACL、持久收发、历史积压追平和进程重建恢复。随后同步切换 API/Worker 至 managed、冻结旧身份写源；真实 9 条身份记录及双方目录基线 APPLIED。通过平台正常 external-redis 业务接口下发 VIEW/EXECUTE/invoke 授权，104 真实 F048 FINALIZED、平台回读 APPLIED；撤权后适配器 Viewer 移除，实际 use 拒绝，原创建者和既有用户 23 Owner 保留。同一 grant_id 修订 3 恢复后 FINALIZED / APPLIED、use 恢复；新镜像观察 205 秒、3 条对端 checkpoint，未再出现授权反复暂停。

修复共享权限模型包含非 Workflow 动作造成的错误拒绝，以及约 1 秒时差造成的授权反复暂停。前者按 Workflow 有效动作取交集，后者允许最多 5 秒对端超前；120 秒过期、超前超过 5 秒和序号缺口继续拒绝。新增时钟边界测试在修复前 2 failed / 4 passed，修复后适配器 **76 项**及关联 F048 **44 项**，合计 **120 passed**；Ruff 和架构守卫通过。这是选定回归，不是全仓测试结论。

平台工具同步和测试准备 200 / ready，但实际派发仍是旧 `POST /api/v2/kunlian/workflow-runs`，完整请求头未带 v1 执行票据及网关证明，104 返回 403，源工具记录 failed / TOOL_NOT_DISPATCHED。已验证授权准入通过，拒绝发生在纳管执行必须携带已核验 v1 材料的边界。统一凭证、HTTP mTLS 网关证明、managed 实际执行/结果、DM8 和多副本仍未通过，不将历史 shadow HTTP 回显或平台 run succeeded 计入本次 v1 E2E。

部署镜像、快照/事件号、运行号、具体参数和后续分工见 [真实联调记录](../../../docs/reviews/kunlian-redis-v1-integration-20261209.md)。凭据仅保留在私密运维目录，未进入仓库。
