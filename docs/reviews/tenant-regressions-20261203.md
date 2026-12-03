# 116 租户回归问题修复记录

- 日期：2026-12-03（Asia/Taipei）。
- 分支：`codex/fix-tenant-regressions-20261203`。
- 基线：`origin/feat/3.1.0`，`a17313d65e81eab9c09509d7b4fb1952136f3bba`。
- 工作区：`/private/tmp/bisheng-tenant-regressions-20261203`。
- 交付范围：独立分支中的修复、回归与审查。116 仅只读取证，本次未部署、未修改测试业务数据。

## 问题与处理

| 问题 | 证据与原因 | 处理 |
| --- | --- | --- |
| 代码执行器价格因访问者身份不同而不同 | `GET /api/v1/dsh/admin/tool-pricing` 被声明为 IDENTITY，读取超管所属 Root；PUT 使用 TENANT，保存到已选择子租户。价格 Repository 原本已使用严格租户过滤 | 移除 GET 的错误覆盖，GET/PUT 统一 TENANT，并重新生成路由审计元数据 |
| 新子租户汇率 6.72，Root 6.721 | 116 `dsh_credit_setting.usd_cny_rate_micro`：Root 1 为 `6721000`，租户回归部门 69 为 `6720000`。原约定为各租户独立默认 6.72，不是精度截断 | 用户本轮明确改为创建时继承 Root 当时的汇率，之后独立维护；仅初始化新租户，不覆盖已有租户 |
| 助手自动优化缺管理租户 | 截图 URL 没有 `management_tenant_id`。基线 `f0c9a57b85` 已修复三个助手 EventSource 入口及后端 GET 参数解析；116 实际 JS 中也已包含对应 helper，后端已接受 GET 查询目标 | 保留已有修复，补充选中子租户 65 后实际助手优化与描述 URL 的回归。未在 116 浏览器中重新执行带模型调用的完整优化 |
| 超管管理预览显示应用不存在 | `qualified_scope` 通过资格校验后，`tenant_execution_scope` 清掉外层管理视图；后续重新鉴权把 Root 操作者与子租户应用比较 | 仅为已验证的 management 预览恢复目标管理范围，保留原操作者；approval 预览不获得管理视图 |
| 租管预览反复跳转 | 116 后端 `entry_authz_service` 已支持平台会话；独立运行的 app-proxy `authz.py` 却不含 `platform_session_hint` / `platform_access_*` 支持。基线 `ca3803467f` 已包含代理修复 | 提测时必须同时更新 app-proxy。此部署兼容性缺口与入口认证循环机制吻合，仍需部署后浏览器验证真实跳转链 |
| 选择可用知识空间后重复核验 | picker 勾选和会话确认分别以不同 scope 调用鉴权 hook，原 hook 每次逐项请求并在请求期间阻塞发送；真实可用列表已在服务端批量 visible 过滤 | 仅复用当前服务端列表对象的 30 秒内存访问提示，绑定用户对象与凭据。历史 JSON 恢复、身份变化仍重新验证，focus/reconnect 强制复核；后端实际检索仍检查可见空间与文件 |

116 对应 Vibe 应用为租户 69 的 `tool-studio`（模型聊天），应用 ID `25146940193148da81de96031c5d2a44`，待审 v2 为 `655fd5d0c43243e2a8692e802fe753d3`。已有两条 management 预览记录均已回收并标记 failed。未启动、回收或修改任何实例。

## 验证

- 平台与客户端分别执行 lint、typecheck，通过。
- 平台 `browserManagedTenant.test.ts`：7 passed，覆盖子租户选择后助手 SSE URL 参数与独立访客链接。
- 客户端可用列表、知识弹框、权限恢复与撤权回归：4 suites / 26 passed，覆盖列表刷新后的对象更新。使用进程级 Node preloader 避免加载本机未编译的可选 canvas，未修改共享依赖。
- 新租户汇率初始化、三种创建入口、首次独立保存、价格/积分设置与受影响 F118 创建场景最终定向合跑：49 passed。
- 管理预览 access + lifecycle 单独执行：25 passed；app-proxy 平台会话与预览：23 passed；backend entry 平台会话子集：12 passed。
- 集中后端选择在汇率继承改动前为 70 passed / 4 failed；同一选择的纯 HEAD 基线为 62 passed / 相同 4 failed。新增测试未引入新失败。
- 最终扩大至全部受影响 F118 引用应用测试文件、SSO 与新汇率初始化测试后：97 passed / 相同 4 failed，无新增失败。
- 这 4 个失败都来自 `test_f114_preview_lifecycle.py` 原夹具未设租户 3：其他现有积分设置测试注册全局租户过滤后，生命周期测试在默认租户 1 下读不到自己的租户 3 数据。没有修改产品来迁就夹具。
- 额外旧 `test_preview_entry.py` 为 17 failed / 2 passed；纯 HEAD 同样失败，原因是 SQLite 夹具未建立新身份鉴权所需 `user` 表。
- Python Ruff format/check、架构守卫、生成路由元数据和 `git diff --check` 均按最终改动再次检查。

## 审查与收尾

采用 hotfix 流程，按 `/sdd-code-review` 七维度对照既有契约审查；新租户继承汇率依据本轮用户明确选择更新既有规格。

独立审查发现列表刷新时 React Query structural sharing 可能保留旧对象，导致新访问提示没有随实际列表更新；已为这一个可用列表 query 禁用 structural sharing，并增加超过提示有效期后刷新相同列表的回归。该项 MEDIUM 已复查关闭。

独立七维度审查最终结论：**PASS**。

| 维度 | 结果 |
| --- | --- |
| 边界条件 | PASS |
| 权限与认证 | PASS |
| 并发与事务 | PASS |
| 信息泄漏 | PASS |
| 测试覆盖 | PASS |
| 代码风格 | PASS |
| 文档同步 | PASS |

未执行 DM8 实机回归或 116 部署后完整页面验收。部署时必须包含前端、后端及支持平台会话 Cookie 的 app-proxy；部署后用子租户管理员和切换到该租户的超管，对价格、助手优化、Vibe 管理预览和会话知识选择做真实页面验收。存量租户 69 的 6.72 按确认范围保留；本次不会自动改成 6.721。

## 后续修复：自动优化返回 19802

本轮工作区 `/private/tmp/bisheng-shared-model-status-20261203`，分支 `codex/fix-shared-model-status-20261203`，基线 `55e0e7d82a1d7a717d6b651417c15f1c28dadcd4`。

116 任务 `416ea14cd609432bb5da62ade8f13416` 对应租户 69 的「古诗词助手1」（`2e52f33cc10c458f858b86b6b9bcc376`），优化模型继承 Root 的 `933 / deepseek-v4-pro`，提供方 337，模型物理归属租户 1。请求已携带 `management_tenant_id=69`。

同一 trace `0aaa3c654c1a4ba6aaff896e4a742959` 先记录 `model_invoke status=success`，再在流式装饰器 finally 中，经 `BishengBase.update_model_status → LLMDao.aupdate_model_status → alock_idle_model` 抛 19802。模型已有异常状态，成功调用试图恢复正常；原状态写入沿租户 69 严格读取，因而看不到 Root 行。此为状态回写错误，不能据此判定模型调用失败。上一轮传输层回归未覆盖实际共享模型状态 DAO。

用户本轮确认两项边界：有调用权限的调用应记录模型健康结果；健康回写失败不能影响正常业务。

- `BishengBase` 同步、异步健康回写，仅在 DAO 写入期间使用已验证模型快照的归属租户；显式绑定模型、归属租户及提供方 ID，保留严格租户过滤、提供方锁和操作围栏。
- 请求鉴权、调用、计费及遥测继续处于调用租户 69。手动模型管理和 verify 的共享只读规则不变。
- DAO 返回是否实际更新一行。模型归属或提供方已变化、模型已删除时，不把旧观察写到新目标；零行更新不改变内存快照。
- 健康状态是非关键副作用。普通回写异常记录 `logger.exception`，成功结果、已输出的流片段及原始模型异常保持原样；取消信号不被捕获。实际更新成功后才修改内存快照。
- F023 设计已明确区分系统健康观测与用户发起的手动管理。

验证：新增真实 Base/DAO/SQLite/租户过滤/provider fence 回归 **32 passed**，覆盖同步/异步及两类流、成功/原始调用失败、共享与自有模型、目标迁移/删除/提供方变化/操作占用、上下文恢复和原异常保留。与现有调用取消、Root 状态授权、手动探测测试合跑为 **70 passed / 12 failed**；同一现有选择在纯 HEAD 归档为 **38 passed / 相同 12 failed**。12 项均为旧 `test_assistant_management_scope.py` 夹具未接模型默认 runtime/提供方读取等问题，无新增失败。

Ruff、架构守卫、diff check 通过；独立 `/sdd-code-review` 七维度结论 **PASS**。未部署本轮代码到 116，未修改现场模型状态或配置；真实自动优化仍需部署后验收。

## 后续修复：自动优化的计费准入跨事件循环

基线 `19e00d1c2c`，分支 `codex/fix-assistant-optimization-loop-20261203`，工作区 `/private/tmp/bisheng-assistant-optimization-loop-20261203`。

116 的 trace `b930197cae854ed2b5f78d2e4ae2fdd0` 显示：提示词异步阶段之后，开场白通过 `asyncio.to_thread → generate_guide → chain.invoke → account_sync_stream → run_async_safe` 把计费准入送到后台循环。在 `chat_credits.start:122 → require_model_operator → CurrentIdentityRecords.get → UserDao.aget_user` 读取用户身份时，aiomysql 复用了请求循环的连接，抛 `Future attached to a different loop`。异常经 `to_llm_invoke_error` 包装为 10028，因而页面显示模型异常；这不是该阶段模型服务返回的错误。

用户确认自动优化全链路采用原生异步，不在异步与同步模型调用之间切换。最终实现：

- 直接 await 异步开场白生成与工具/工作流选择，辅助链使用 `ainvoke`，保留原提示词 `astream`。
- 助手和工具候选均用异步数据库读取；工具查询转入已有 `SavedToolRepository`，删除已无调用方的旧同步 DAO 和助手优化入口。
- 计费身份校验、准入、用量观察、终态结算与请求保持同一事件循环和租户 69。未放宽、跳过或吞掉计费准入错误。
- 本次不改健康状态回写的非关键语义、不新增错误码、不调整整个数据库连接池或同步调用桥；公共 HTTP/SSE 形状、工具安全解析及开场白格式重试保留。

修前，新增完整 SSE 回归沿真实 `chat_credits.start` 在同一 `:122` 触发与现场一致的原生 Future 跨循环错误。最终回归使用真实 `AssistantAgent`、LangChain 异步链及计费准入/结算代码，模型响应和底层存储为测试替身；模型同步生成入口一旦被调用就抛错。覆盖超管/普通用户四阶段成功与 4 笔独立结算，三个后续阶段的额度拒绝仍阻止对应模型调用。另用真实异步 SQLite 验证候选查询租户隔离、预置/本人筛选及稳定分页。

验证：新增 **6 passed**；相关模型错误、工具解析安全、计费、同步桥、工具查询及前轮健康状态合跑 **169 passed / 2 failed**。纯 HEAD 归档的相同既有选择为 **128 passed / 相同 2 failed**，失败均为旧 `test_saved_tool_name_lookup.py::test_repository_restores_ambient_tenant_context` 用裸 admin token 假设管理视图的夹具问题，无新增失败。工作流建议不返回执行图的针对性检查 **1 passed**。所有修改的 Python 文件通过 Ruff、架构守卫及 diff check；按 `/sdd-code-review` 七维度自审 **PASS**。

| 维度 | High / Medium / Low | 结论与依据 |
| --- | --- | --- |
| 边界条件 | 0 / 0 / 0 | PASS：空页与越界页返回空列表，工具安全解析及开场白重试保留 |
| 权限与认证 | 0 / 0 / 0 | PASS：助手编辑鉴权及工作流 visible 检查保留，普通身份/超管及三租户候选范围已覆盖 |
| 并发安全 | 0 / 0 / 0 | PASS：准入与结算保持请求循环，每阶段独立 request_id，未新增事务或后台任务 |
| 信息泄漏 | 0 / 0 / 0 | PASS：SSE 字段保持原样，工作流图与内联凭据不返回，未新增敏感配置 |
| 测试覆盖 | 0 / 0 / 0 | PASS：真实异步链与计费代码覆盖四阶段成功及后续三阶段额度拒绝，新增 SQL 查询隔离回归 |
| 代码风格 | 0 / 0 / 0 | PASS：复用既有 Repository 与异步模型接口，旧入口无调用方后删除，Ruff/架构守卫通过 |
| 文档同步 | 0 / 0 / 0 | PASS：F023 设计同步原生异步调用链、跨循环原因与修订历史 |

未修改 116 业务数据或模型配置，未将本轮代码部署到 116；真实模型与现场页面验收需更新后端后执行。

## 后续修复：已删除助手的审计会话详情弹错

基线 `7ed800477e`，分支 `codex/fix-deleted-assistant-audit-20261203`，工作区 `/private/tmp/bisheng-deleted-assistant-audit-20261203`。

审计 `AppChatDetail` 的助手分支为读取名称、头像而额外请求 `/api/v1/assistant/info/{fid}`。该接口依赖当前助手及编辑权限，已删除助手会正常拒绝；历史消息仍显示，额外请求却触发全局「助手不存在」提示。

助手与工作流分支统一使用既有 `getDeleteFlowApi(cid)`，读取 `/api/v1/chat/info?chat_id=...` 的会话名称与头像，与标注页一致。复用 `require_session_read` 的会话读取鉴权，不改变后端权限或当前助手编辑接口。空元数据使用原默认图标，真实读取错误继续共享处理；旧会话响应受卸载标记保护。消息、分页及 Provider 隔离保持原样，删除重复头像 hook，ESLint 通过工具将该文件的 hooks 抑制项由 2 减为 1。

验证：新增 5 项回归在修前为 3 failed / 2 passed；修后 5 passed。与审计列表、标注页合跑 **3 suites / 21 passed**，覆盖实际 API URL、名称头像、消息与分页调用、空元数据、真实读取失败和路由切换。平台 typecheck 通过；lint 有 1 项未修改的 `BatchTagDraftDialog.tsx` 旧注释警告，无错误。测试复用已安装依赖，工作区包指向本分支，Node 进程禁用本机未编译的可选 canvas；未修改依赖清单或锁文件。

按 hotfix 流程执行 Ponytail Review 自审：**Ship**。已核对所有当前助手详情与会话元数据调用方、会话鉴权及只读消息呈现；无新增接口、权限放宽、依赖或用户文案。设计、架构守卫与 diff check 已同步。

未部署本轮前端到 116，未用现场登录态完成审计详情页面验收；部署前端后应从审计打开已删除助手的会话，确认消息、名称、头像及分页正常，且不再发起 `/assistant/info` 请求。

## 后续修复：Root 超管管理预览的模型目录 503

基线 `c3d3158875`，分支 `codex/fix-vibe-super-admin-models-20261203`，工作区 `/private/tmp/bisheng-vibe-super-admin-models-20261203`。

116 预览 `82fee4bc97974a82a2c6726f76d0bfd9` 属于租户 69、应用 `25146940193148da81de96031c5d2a44`、版本 `655fd5d0c43243e2a8692e802fe753d3`，用途 management，凭据引用 569。只读查询确认观看者 191 的当前归属是 Root，仍为全局超管。入口允许其访问；`19:50:13` 的模型列表 trace `d26aee3020814a368509cf1227ff610a`、`19:50:16` 的 `cff61e3648ba4fb7ad61370c9c649d6a` 均记录事务因 `Permission denied` 回滚，随后 `/api/v2/model/v1/models` 返回 503。

模型声明读取经 `HostedAppReferenceSourceOwner._qualification` 再次执行 management edit 检查。此时身份已是 hosted_app，执行 actor 刻意不携带观看者的全局超管标志；直接拿它重新判定，会失去入口已验证的 Root 超管资格，异常被包装为 26516。修复只在 hosted_app 的 management 分支复用现有 `resolve_preview_context`：读取实时会话、凭据及运行绑定，按原观看者当前资格重新鉴权，再精确匹配租户、应用、版本、会话、用途及能力主体。外围原 OpenApiPrincipal/PermissionActor 完整恢复，调用 actor 不获得全局超管标志；应用声明与租户模型目录的交集不变。普通管理请求、正式应用及 approval 原分支保持既有判断。

验证：新 9 项回归在纯 HEAD 归档上 **9 failed**，修复后 **9 passed**。通过真实预览资格校验、应用授权服务、SourceOwner 资格方法及 ModelGateway 列表/范围逻辑验证身份恢复、Root/子租户管理资格、实时撤权/回收、会话/版本变化与未声明模型排除；存储、当前人员事实、F048 判定端口、签名验证及模型目录为测试协作者，没有真实模型调用。相关 source owner、只读身份、模型绑定、管理/审批预览、模型协议与计费合跑 **88 passed / 19 failed**；纯 HEAD 的相同既有选择为 **79 passed / 相同 19 failed**，用例 ID 集合一致，无新增失败。旧失败来自模型网关夹具接口参数及绑定未同步，未修改业务来兼容旧夹具。

按 hotfix 的 `/sdd-code-review` 七维度自审 **PASS**：边界与绑定失配拒绝；仍复用当前 edit/任务及凭据资格；不新增写入或缓存；新重复读取均为无锁查询，不在持锁事务外引入第二把写锁；无身份材料输出或新依赖；新增回归及旧失败集合对比；F114 D5、已知坑及修订历史已同步。未部署本轮后端到 116，未完成真实登录预览及模型调用验收。

## 后续修复：免登录运行身份禁止跨租户超管

基线 `6955ba7777`，分支 `codex/fix-guest-operator-tenant-boundary-20261203`，工作区 `/private/tmp/bisheng-guest-operator-tenant-boundary-20261203`。

原候选列表会强行补回系统默认和历史已选账号，最后的补回还可包含已删除人员；保存相同账号及恢复默认会跳过新账号校验。保存和执行只检查旧 `UserTenant` 行的 status，历史行仍为 active 时可能借用已转到其它租户的身份。

候选、启用保存及执行复用既有人员应用层的当前身份记录，要求账号有效且唯一当前租户与应用一致。保留项不绕过归属；启用时复核实际账号（含未变更、继承/恢复默认），允许关闭无效旧配置。本租户有效管理员、成员及 Root 同租户既有默认保持原能力；新增全局超管仍禁止。页面对无效人员使用占位提示，默认不在本租户时禁用恢复，沿用现有三语提示键，未新增接口字段。

验证：真实异步 SQLite 的 User/Tenant/UserTenant 回归修前 **14 failed / 3 passed**，修后 **17 passed**，覆盖跨租户 Root 的 active 历史行、候选和关键词、重复保存/恢复默认/启用、两类应用的执行拒绝、本租户管理员/成员、关闭无效配置及 Root 同租户默认。页面 **3 passed**。完整 public_endpoints 为 **168 passed / 15 failed**，纯 HEAD 为 **149 passed / 17 failed**；失败 ID 无新增，两个旧身份夹具已随当前人员/角色读取端口同步后通过。其余旧失败涉及过期 use 动作、探测夹具参数和语音夹具的免登录配置存储，未改产品来迁就。平台 lint 0 error（同一项旧警告）、1491 个严格类型文件和 i18n 检查通过；测试进程禁用本机未编译可选 canvas，未改依赖清单或锁文件。

按 hotfix 的 `/sdd-code-review` 七维度自审 **PASS**：

| 维度 | High / Medium / Low | 结论与依据 |
| --- | --- | --- |
| 边界条件 | 0 / 0 / 0 | PASS：空默认、失效或跨租户账号拒绝启用，关闭无效旧配置仍允许 |
| 权限与认证 | 0 / 0 / 0 | PASS：原 share 授权和新增超管限制保留；默认、历史保留项与执行均核对当前归属 |
| 并发安全 | 0 / 0 / 0 | PASS：复用无缓存的只读人员端口，不新增写入或锁；每次执行重新核验 |
| 信息泄漏 | 0 / 0 / 0 | PASS：候选不补回跨租户账号，响应字段和日志形状不变，无新凭据或租户信息 |
| 测试覆盖 | 0 / 0 / 0 | PASS：17 项真实 SQL 回归与 3 项页面交互通过，完整后端套件无新增失败 ID |
| 代码风格 | 0 / 0 / 0 | PASS：复用人员应用端口及现有 Select，无新依赖；Ruff、架构守卫与 diff check 通过 |
| 文档同步 | 0 / 0 / 0 | PASS：F001 决策、模块职责、已知坑、依赖及修订历史同步 |

未部署本轮代码到 116；更新前后端后，存量不合规运行身份需重新选择本租户人员。
