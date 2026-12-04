# 浏览器独立管理租户设计

## 1. 目标与现状

已确认方案见 [spec.md](./spec.md)。基线 `5273b3fff7`：`TenantScopeService` 使用 `admin_scope:{user_id}`；`request_admission` 冻结服务器选择，X-Management-Tenant 只作匹配校验。两套前端通过 bootstrap 获取服务器选择，并使用 localStorage 事件跨页签刷新。原生 WebSocket 不带目标，服务账号另有管理选择接口。

## 2. 约束与 Constitution Check

遵守 [宪章](../../../docs/constitution.md) C1–C8。目标只由现有领域仓储核对有效租户；每个请求保留真实身份和 home_tenant_id，统一准入绑定目标；F048 动作检查、资源归属和后台任务持久目标均不被替代。数据库结构无改动，兼容 MySQL/DM8。无新增服务、依赖、密钥或错误码。

## 3. 关键决策

1. 前端 sessionStorage 按已认证 user_id 保存目标，由共享 api-client 管理；保存的值只是请求参数，重新加载时必须由服务端校验。源为 credential 的设备会话不恢复浏览器偏好。认证退出清除选择，管理切换不发送跨页签通知。
2. 租户业务和个人业务保留既有路由分类；超管 HTTP 从 X-Management-Tenant 解析目标，原生 WebSocket/EventSource 的 GET 连接从 management_tenant_id 查询参数解析；冲突或重复参数拒绝。普通人员、独立凭据与 share-token 仍使用其原身份边界。无目标仅允许显式 bootstrap 返回本人租户，不创建后台偏好。
3. 切换接口校验目标并写原审计，响应后前端提交本页签选择；审计失败保留旧选择。服务账号选择复用同一页签目标，避免第二套状态。
4. 保留暂停恢复、请求快照、过期响应拒绝以及 ASGI 完整流生命周期。异步任务继续恢复持久任务的 tenant_id，不读取页面状态。Gateway 既有证明接口接收原请求头并验证该目标，避免强制修改 Java。
5. 退役 Redis 选择的读写、续期、退出清理与定时清理。旧 Redis 键自然过期，不执行生产清理；旧配置仅为部署兼容保留，不影响准入。旧页面缺少显式目标时要求重新选择，配套发布前后端。
6. 知识空间标签库、报表编辑、工作流附件和看板数据集使用已准入的业务目标，身份始终保留真实 Home。报表保存通过服务器签发的编辑授权恢复该目标，并实时重验编辑者身份及跨租户超管资格；不把目标租户伪装成编辑者主属。不选择缓存超管布尔值作为回调授权；如以后引入新的跨租户编辑身份，须重审其延迟授权协议。

不选择按登录会话继续保存 Redis：这仍保留后台偏好依赖，无法支持同一会话中不同页签独立管理。

## 4. 系统现状（接手必读）

### 4.1 数据流

前端 bootstrap（携带可选的本账号已存目标）→ 服务端身份、租户有效性证明 → 页面内确认 → HTTP 头或原生连接参数 → request_admission → 冻结 AdmittedRequest → 原业务权限及 SQL → 完整响应结束恢复上下文。

接口沿用 GET /admin/request-scope、POST /admin/request-scope/bootstrap、POST /admin/tenant-scope 和服务账号现有管理接口。响应 scope_tenant_id/source 保持，expires_at 为 null；证明增加/保留 user_id/home_tenant_id 用于账号绑定，can_select_tenant 指明当前部署和凭据是否允许恢复管理偏好。GET 证明要求超管提供目标，bootstrap 缺少目标才取得本人租户。切换的旧视图仅作审计来源，不作为授权依据。

WebSocket/EventSource 的 management_tenant_id 是非秘密的正整数，仍先认证并检查目标及资源归属。v2/v3 和独立 share-token 不采用浏览器偏好。后台材料工具显式要求调用方提供管理租户。

原生 WebSocket 入口包括管理端助手/工作流/表单调试、工作台应用聊天与灵思任务消息，以及两套页面的实时语音识别。它们均在已有页面 HTTP 取得确认范围后使用同一传输助手附加目标；匿名分享的批量语音不建立该连接。原生 EventSource 的构建流、助手自动优化和描述生成同样冻结目标到 URL；后端 GET 准入按与请求头相同的身份和租户规则校验查询参数，非 GET HTTP 仍要求请求头。知识空间退出状态仅监听本页签切换，移除旧跨页签 storage 通知。

报表 `office_token` 保留已准入目标和管理标记，先验证当前报表或模板会话以及工作流 `edit`，再生成源文件和编辑授权。普通报表的 Redis 授权绑定 report/key/flow/user、目标 `tenant_id` 和真实 `home_tenant_id`，TTL 沿用 24 小时。保存回调验证文档服务器签名后，读取这一授权，在目标范围内核对报表，按真实 Home 检查用户有效性并重新解析当前角色和超管资格，再通过统一动作入口重验父工作流归属与 `edit`；跨租户人员失去超管资格即拒绝。缺少 Home 字段的旧授权按 Home=target 解释，与旧签发行为一致。回调不继承浏览器 cookie 的权限 actor，结束后恢复环境上下文；保存仍使用原不可变对象与行锁/key 校验。

公共标签库按请求目标创建，私有自动标签库按已授权空间的实际 `tenant_id` 写入；更新已有私有库拒绝租户不一致，不能借编辑迁移归属。标签写入先 flush/refresh 再 commit，使刷新失败可以回滚。工作流附件仍先检查 `visible` 或 `edit`，对象名、所有权和预览凭证使用目标租户及真实 user_id。看板数据集允许经权限模块确认的完整范围超管管理子租户，枚举仍按目标租户有效用户过滤；普通用户、租户管理员和受限身份保留原有门禁。

### 4.2 关键字段

| 字段 | 约定 | 消费者 |
|---|---|---|
| X-Management-Tenant | 正整数；普通人员必须等于本人租户，超管须为有效租户 | HTTP 准入、Gateway 证明 |
| management_tenant_id | WebSocket 或原生 EventSource 的 GET 正整数查询参数；重复或与头冲突拒绝 | 浏览器流式连接 |
| scope_tenant_id/source/expires_at | 经后端验证的请求目标与来源；expires_at 固定 null | 两套前端、服务账号页面 |
| user_id/home_tenant_id/can_select_tenant | 身份绑定与恢复偏好资格；设备会话资格为 false | 首次自举、页签恢复 |
| bs:management-tenant:<user_id> | 页签 sessionStorage 中的目标编号；只作为待校验输入 | 共享 BrowserScopeSession |
| BISHENG_MANAGEMENT_TENANT_ID | 辅助材料工具显式目标；与后端回传目标须一致 | runtime_materials.py |
| report:editor:grant:* 的 tenant_id / home_tenant_id | 服务器绑定的报表目标 / 编辑者真实主属；旧授权无 Home 时等于 target，不持久化超管资格 | 报表签发及保存回调 |

### 4.3 模块职责

| 模块 | 职责 | 边界 |
|---|---|---|
| admin/domain/services/tenant_scope.py | 验证目标、本人租户及切换审计 | 不存 Redis 选择，不授予权限 |
| admin/application/request_admission.py | 认证、冻结目标、完整 ASGI 生命周期绑定 | 不替代业务资源检查 |
| api-client/browserScope.ts | 按账号保存本页签偏好、确认、暂停和迟到响应保护 | 偏好不作为权限证明 |
| 两套前端 request.ts | HTTP、流、原生 WS 目标传递，认证事件清理 | 不同步其他页签选择 |
| service_account_scope_service.py | 复用已准入目标及显式请求目标 | 不维护第二份服务器选择 |
| api/services/report_editor_security.py / report_repository.py | 签发与恢复编辑授权，核对 Home 与目标租户均有效、实时身份及父工作流授权 | 不将资源目标写入身份，不继承回调 cookie 的权限 |
| knowledge_space_tag_library_service.py / knowledge_space_service.py | 公共库目标与私有库空间归属 | 不因操作者 Home 改变标签库租户 |
| api/v1/endpoints.py / telemetry_search/domain/services/dashboard.py | 工作流附件与看板元数据的管理目标接线 | 保留资源动作、凭证归属及数据集枚举过滤 |

## 5. 已知坑

| 事实 | 后果 | 处理 |
|---|---|---|
| 管理视角不是账号主属 | 覆盖 LoginUser.tenant_id 会污染身份和计费 | 保留 home 身份，只绑定请求上下文 |
| 原生 WebSocket/EventSource 不能加自定义头 | 删除 Redis 后流式连接无法确定目标 | 建立连接前取得已确认目标并加查询参数 |
| 页面切换后旧响应可能才完成 | 旧租户数据覆盖新页面 | 保留请求快照及迟到响应拒绝 |
| 服务账号有独立选择接口 | 仍可能写回共享状态 | 复用统一前端选择并调整旧接口语义 |
| 报表签发内部重置到 Home 会清除管理标记 | Root 打不开子租户报表，且父工作流归属检查失效 | 保留准入范围；回调单独绑定目标并实时重验真实身份 |
| 标签库显式写操作者 Home，且先提交再刷新 | 标签库移入 Root、请求报错但错租户数据已提交 | 使用业务目标/空间归属；拒绝改租户，刷新成功后提交 |
| 已有错误标签记录不会因新代码自动复原 | 静默迁移会猜错空间绑定并污染其他数据 | 部署后另做只读一致性核查，有证据和授权后再修复存量 |

## 6. 对外契约与依赖

### 6.1 Outgoing

现有 HTTP 接口路径保持；缺少目标的超管严格 GET 和业务请求返回 19703，目标冲突返回 19704，无效/失效目标返回 19702，基础设施或审计不可用返回 19705。首次 bootstrap 取得本人租户不写选择或切换审计。`TenantScopeService.get_scope(..., requested_tenant=...)` 是内部验证入口，`current_admin_scope` 优先使用已准入的租户业务事实。旧 TTL 配置仅为 YAML 兼容保留。

### 6.2 Incoming

依赖当前平台会话/DSH 凭据认证、TenantScopeRepository 的权威租户状态和真实主属、AuditLogDao、F048 的业务动作校验与持久后台任务租户。凭据或角色不可验证时沿原链路拒绝。Gateway 增强分支的证明调用已透传请求头，可复用现有字段；未声称任何现场版本完成联合验收。无新增系统二进制依赖。

报表回调复用 `UserPayload.init_login_user(..., require_current_super=True)` 解析当前身份，Home 以授权原值校验；身份基础设施异常仍失败并可重试，不转成放行。不修改模型配置、积分归属、个人审批或旧知识库创建的 Home 合同。

## 7. 测试与可观测

服务/API 回归覆盖同账号并发隔离、角色拒绝、禁用租户、bootstrap、审计失败、流/WS 冻结。前端覆盖账号绑定、刷新保存、页签隔离、退出清理、迟到响应与特殊通道。执行 E2E 技能检查并记录实际环境边界。前后端一起发布；部署和生产数据修改另行处理。

实际结果见 [verification.md](./verification.md)，部署后页面验收见 [e2e-checklist.md](./e2e-checklist.md)。管理请求仍回传 X-Management-Tenant 及私有禁缓存头，切换保留 admin.scope_switch 审计。手动在两个浏览器登录同一超管，分别打开 `/model/management`、`/sys`，选择不同有效租户并对照数据和审计；再测试 `/workspace`、助手工作流调试和重试。

## 8. 后续边界

不保留服务器共享选择作为旧页面兼容回退，旧前端必须配套升级。若未来需要跨页签同步，由明确产品需求重新决定；若登录协议直接提供可靠账号元数据，可减少当前“先确认账号、再验证偏好”的一次初始化请求。身份、JWT、组织挂载、成员与业务授权无需迁移。

决策重审条件：需要让浏览器会话以外的客户端恢复管理偏好，或增加被授权的跨租户身份类型时，重新评审该通道的目标协议；不能借用当前页签状态。

## 修订历史

| 日期 | 改动 | 原因 |
|---|---|---|
| 2026-12-02 | 依据用户批准方案建立规格、设计和实施任务 | 同账号登录端互相覆盖管理租户 |
| 2026-12-04 | 补齐标签库、报表打开及保存、工作流附件、看板元数据的目标租户接线；保留身份 Home 并重验回调授权 | 用户确认排查出的五处租户修复，回归及验证边界见 [修复报告](../../../docs/reviews/tenant-five-fixes-20261204.md) |
