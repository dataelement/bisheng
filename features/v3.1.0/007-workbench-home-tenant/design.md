# Design: 工作台按主属租户使用

> 本文是现状快照和关键决策。需求口径见 [spec.md](./spec.md)，任务流水见 tasks.md。
> 基线：`feat/3.1.0` @ `de0428079a`（2026-12-07）。

---

## 1. 目标与非目标

**目标**：超管在工作台（client）的所有请求都按账号主属租户执行，管理端（platform）继续按页签的管理视图执行；超管在工作台能看到发给本人的全部站内信。

**非目标**：不新增后端请求范围类型，不改路由的范围声明，不改管理端，不迁移数据，不改审批中心。

---

## 2. 关键约束

| 约束 | 来源 | 对本设计的影响 |
|---|---|---|
| 租户隔离由 ContextVar 自动注入（读按 `visible_tenant_ids` 过滤，写自动填 `tenant_id`） | constitution C3 | 执行租户由请求进入时绑定的上下文决定，业务代码不传租户 |
| 超管的租户业务请求必须带经验证的管理目标，缺失时不回落 Root | F009 AC-50、AC-70 | 工作台不能靠"不带请求头"来表达主属租户，必须显式带主属租户 |
| 管理选择按页签保存，管理端和工作台在同一页签里跳转时保留，退出时清除 | F004 AC-02 | 工作台不能写入这份选择，但退出时仍要清除它 |
| 管理目标不能改变账号主属、资源归属、授权和计费 | INV-BMT-1、F004 AC-08 | 本设计是这条不变量在工作台上的落实 |
| 工作台个人使用按主属租户执行 | INV-HOME-1（本 feature 新增） | — |

---

## 3. 方案对比与选定

### 决策 1：在哪一层决定"工作台用主属租户"

**备选 A（选定）：工作台前端固定发送主属租户。** client 的请求层不再读取页签里保存的管理选择，启动时向服务端确认本人默认范围（即主属租户），之后所有请求都带这个租户。后端不改。

**备选 B：后端新增 `RequestScope.HOME`。** 把约 80 个只由工作台调用的路由标成 HOME，后端忽略请求头、强制使用主属租户；前后台共用的路由再加 `purpose=manage` 之类的查询参数区分调用方。

**选 A 的原因**：

1. 后端无法可靠地区分请求来自前台还是后台。B 方案的共用路由仍要靠调用方自报，强制能力只覆盖仅前台调用的那部分路由。
2. 超管本来就有权访问任意有效租户。B 方案的强制拒绝挡不住越权，只能防止超管手工构造请求把记录写进子租户。spec 已据此删除对应的验收条目。
3. A 方案的改动集中在一个文件，新增的工作台接口自动继承正确行为；B 方案要求每个新路由都分类正确。

**A 方案的代价**：这条规则由前端遵守，后端不强制。超管手工构造请求，仍可让工作台接口在子租户执行。

**何时推翻**：如果出现非超管也能选择管理租户的场景，或者审计要求后端证明工作台记录一定在主属租户，再改为 B。

### 决策 2：工作台如何拿到主属租户

**选定**：复用现有的 `BrowserScopeSession`，加一个构造选项（下称"主属模式"）。主属模式下：

- `ensure()` 只调用一次 `/api/v1/admin/request-scope/bootstrap`，且不带请求头。服务端对超管返回本人默认范围，也就是主属租户（F004 AC-04）。
- 不读取页签里保存的选择。
- `accept()` 不写回页签存储。
- `reset()`（登录或退出时）仍清除页签存储里的选择，满足 F004 AC-02 的"退出清除"。

**被否方案**：在 client 里直接用 `/user/info` 返回的 `tenant_id` 拼请求头。被否的原因是，这会绕开服务端对范围的确认，也就绕开了暂停、重新确认和独立凭据（`source=credential`）这三条既有逻辑。

**何时推翻**：`bootstrap` 不带请求头时，如果不再返回主属租户（例如服务端开始保存账号级的默认视图），主属模式要改为显式带上 `home_tenant_id` 再确认一次。

### 决策 3：站内信怎么跨租户展示

站内信按发送时所在的业务租户落库（`inbox_message.tenant_id` 由写入时的上下文自动填充）。读取时，查询被当前租户自动过滤。所以工作台改用主属租户以后，超管就看不到子租户发来的通知，比如审批异常通知。审批异常通知按设计发给全部超管加租户管理员。

**选定**：仅当登录用户是全局超管时，站内信的读接口在 `bypass_tenant_filter()` 下按收件人查询。这些读接口包括列表、未读数、全部标为已读，以及按 id 查找后校验收件人。收件人条件（`JSON_CONTAINS receiver`）本身就是授权条件。这与分享链接的 `bypass_tenant_filter_if` 是同一种模式：只放宽读取，授权检查照常执行。

`handle_approval` 执行审批处理器时，在 `tenant_execution_scope(message.tenant_id)` 内运行，让业务动作落在通知所属的租户。

**被否方案**：对所有用户都按收件人跨租户读取。被否的原因是，普通用户切换过所属租户后，旧租户的通知会重新出现，违反 AC-06。

**何时推翻**：如果站内信改为按收件人所属租户落库，或者超管不再接收子租户的通知，就去掉这个放宽。

### 决策 4：审批中心不改

`approval_user.py` 的待办和申请查询都显式带 `tenant_id=login_user.tenant_id`，即主属租户。`approver_resolver.py` 有意不把超管解析为子租户的审批人。所以工作台改用主属租户后，审批中心的结果与超管在根租户视图下看到的一致，不需要改。

改动前，超管在子租户视图下打开审批中心看到的是空列表，因为显式的主属租户条件和自动的视图租户过滤叠加在一起。这次改动顺带修正了这个问题。

---

## 4. 系统现状（接手必读）

### 4.1 数据流

```mermaid
flowchart LR
  subgraph tab[同一浏览器页签]
    S[(sessionStorage<br/>bs:management-tenant:用户id)]
  end
  P[管理端 platform<br/>BrowserScopeSession 普通模式] -- 读写 --> S
  C[工作台 client<br/>BrowserScopeSession 主属模式] -. 只在退出时清除 .-> S
  P -- X-Management-Tenant=视图租户 --> B[后端 admit / AdminScopeMiddleware]
  C -- X-Management-Tenant=主属租户 --> B
  B --> T[tenant_execution_scope + management_tenant_scope<br/>按请求头租户绑定]
```

图意：两个前端共用同一份页签存储，只有管理端读写它；后端只看请求头，不区分来源。

- client 的请求拦截器 `prepareBrowserHeaders`（`src/frontend/client/src/api/request.ts`）给所有同源业务请求加 `X-Management-Tenant`。WebSocket 和 EventSource 通过 `managementStreamUrl` 加 `management_tenant_id` 查询参数。两者都取自同一个 `browserScope.tenant`。
- client 的知识空间写操作（`knowledgeDeletion.ts`、`knowledgeBatch.ts`、`knowledge.ts` 移动、`knowledgeProcessing.ts`）显式钉住 `X-Management-Tenant`，值也来自 `browserScope.tenant`。主属模式下，这个值自动就是主属租户。
- 后端 `admit()`（`bisheng/admin/application/request_admission.py`）对超管的 TENANT/PERSONAL 请求校验请求头指向有效租户，然后在该租户内执行。`AdminScopeMiddleware` 对 `MANAGEMENT_API_PREFIXES` 下的路径做同样的校验。主属租户永远有效，所以两处都不用改。

### 4.2 改动点

| 位置 | 改动 |
|---|---|
| `src/frontend/packages/api-client/src/browserScope.ts` | `BrowserScopeSession` 增加主属模式选项：`ensure()` 不读存储，`accept()` 不写存储，`reset()` 照常清除 |
| `src/frontend/client/src/api/request.ts` | 用主属模式构造 `browserScope` |
| `src/backend/bisheng/message/domain/services/message_service.py` | 超管的站内信操作在 `bypass_tenant_filter()` 下执行；`handle_approval` 和 `delete_message` 在通知所属的租户内执行业务动作 |
| `src/backend/bisheng/message/domain/services/message_service.py`（同上） | 已读记录（`inbox_message_read`）的读写处在同一个放宽范围内，否则跨租户通知的已读状态会错；仓储层不改 |

### 4.3 关键模块职责

- `BrowserScopeSession`：保存当前页签的确认范围，负责暂停、重新确认，以及对迟到响应的保护。主属模式只改变"选哪个租户"，不改变这些保护逻辑。
- `MessageService`：站内信的读写和审批动作。收件人校验已经存在（`login_user.user_id in message.receiver`），跨租户读取复用这条校验。它不负责审批业务本身的授权，审批处理器仍各自校验。
- 管理端的 `BrowserScopeSession`（`platform/src/controllers/managementScope.ts`）：继续读写页签存储，本 feature 不改。

---

## 5. 已知坑 / 反直觉事实

1. **管理端和工作台共用页签存储。** 两个 SPA 同源，`sessionStorage` 的键是 `bs:management-tenant:<用户id>`。如果主属模式写回存储，超管从工作台回到管理端时，视图会被改成主属租户，违反 F004 AC-02。
2. **服务端默认范围就是主属租户。** `bootstrap` 不带请求头时，`TenantScopeService.get_scope(initialize=True)` 返回本人租户。页签恢复选择的逻辑在前端 `ensure()` 里：读到存储后，再带请求头调一次。主属模式只要跳过这一步。
3. **站内信的已读记录也按租户过滤。** 只放宽 `inbox_message` 而不放宽 `inbox_message_read`，跨租户通知会一直显示为未读，"全部已读"也清不掉它们。
4. **审批处理器依赖执行上下文的租户。** 如果在主属租户上下文里执行子租户通知的审批动作，业务对象查不到，会报"不存在"，而不是越权写入。所以必须切到通知所属的租户执行。
5. **放宽是在 service 层按操作整体包住的。** `MessageService` 的公开方法只是一层包装：超管时进入 `bypass_tenant_filter_if(True)`，再调用同名的 `_` 前缀实现。在放宽状态下，`before_flush` 不自动填充租户，所以超管新写入的已读记录 `tenant_id` 取数据库默认值 1。已读记录只按 `user_id` 查询，而且超管的查询同样处于放宽状态，所以这个值不影响结果。如果以后要按租户统计已读记录，需要先处理这一点。处理位置：`message_service.py` 的包装方法。

---

## 6. 对外契约与依赖

### 6.1 提供给别人的

- INV-HOME-1：工作台个人使用按主属租户执行。新增工作台接口时不需要做任何声明，自动继承。
- 站内信对超管按收件人跨租户展示。

### 6.2 依赖别人的

- F004 的 `BrowserScopeSession` 和 `request-scope/bootstrap` 契约：不带请求头时返回本人默认范围。
- F009 的 `admit()` 对超管校验请求头并按其执行。
- 审批人解析规则：超管不作为子租户审批人（`approver_resolver.py`）。如果以后改为让超管审批子租户，需要重新评估审批中心。

---

## 7. 测试与可观测

| 层 | 内容 | 覆盖 AC |
|---|---|---|
| 前端单测（`browserScope.test.ts`） | 主属模式：有存储选择时仍确认主属租户；不写存储；`reset()` 清除存储；普通模式行为不变 | AC-01、AC-02、AC-05、AC-06 |
| 后端单测（message） | 超管能看到其他租户发给本人的通知，看不到发给别人的；未读数和全部已读覆盖跨租户通知；普通用户仍按租户过滤；审批动作在通知所属租户执行 | AC-06、AC-08 |
| 116 环境端到端 | 超管在管理端选子租户 → 在工作台发起对话、深度研究、建知识空间 → 记录的 `tenant_id` 为 1；切回管理端时视图仍是子租户；在子租户视图下调试助手，仍在子租户执行；子租户会话日志和用量统计中没有超管的记录；用非管理员账号复测工作台行为不变 | AC-01～AC-07、AC-09、AC-10 |

手动验证入口：test 环境 `http://192.168.106.116:3001/`，超管账号和子租户账号见 `.claude/docs/dev-environments.md`。打开浏览器开发者工具，确认工作台请求的 `X-Management-Tenant` 是主属租户，管理端请求的是当前视图租户。

AC-09 的用量和额度归属依赖计费链路读取执行租户，目前还没有逐条核实，端到端测试里单独检查。

---

## 8. 后续改进 / 不打算做的事

- 不做"以子租户身份体验工作台"的代入模式。如果需要，在主属模式之外另加显式开关，并加持续提示。
- 不做后端强制（备选 B），触发条件见决策 1。

---

## 修订历史

| 日期 | 内容 |
|---|---|
| 2026-12-07 | 初稿 |
