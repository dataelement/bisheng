# F010 设计：托管应用分享正式入口

**版本**：v3.2.0-beta2 · **更新**：2026-12-22 · [已确认规格](spec.md) · [版本契约](../release-contract.md)

## 1. 目标与非目标

分享人按该托管应用的 `share` 权限复制正式入口，接收人按自己的 `visible` 权限访问。两处卡片共用同一判断和链接格式。**分享权限控制的是卡片操作，不是对地址保密。**

应用代理只修复未登录导航与平台登录页的地址交接。不签发票据，不改接收人的授权、访客通道、发布页、管理权限或工作流与助手的链接。云端工作台不在应用广场列表内。

## 2. 关键约束与架构检查

遵守[架构宪章](../../../docs/constitution.md) C1–C8 和版本契约 INV-APP-01。

| 条款 | 本次约束 |
|---|---|
| C1、C2、C8 | 端点只传参并调用服务。复用现有权限目录（Catalog）发布和持久化流程，不新增 SQL、表、Alembic 迁移、节点本地状态或运行依赖。 |
| C3、C4 | 可见性检查先于分享判断。复用 `F048AppPermissionAdapter` 和 `permission.application` 的单查、批查；不在业务代码直接查 OpenFGA。保持数据范围、管理员、租户边界和现有授权模型判定顺序。 |
| C5、C6、C7 | 不新增错误码或凭据。客户端经 `~/api` 调用；前端状态不做授权，不引入新 Recoil 状态。 |

广场沿用游标分页。默认扫描只问 `visible`。不可为了分享在所有候选行预取额外动作，或在触屏上为每张卡发起 HTTP 请求。分享权不可用时可隐藏操作，**不能将可见性检查失败当作允许**。

## 3. 选定方案与依据

| 决策 | 选定及依据 | 不采用的做法与重新考虑条件 |
|---|---|---|
| D1：沿用 `share`，不增加管理资格（AC-01 至 AC-04） | `catalog_policy.ACTION_RESOURCE_SCOPES` 与 `authorization_model_f048.RESOURCE_ACTION_SCOPES` 同步加入 `share → app`。`build_initial_action_release` 及 `derive_permission_models` 已按等级推导初始动作，`share` 默认 3 级。管理后台 `ActionLevelBoard.tsx` 按目录返回的适用范围显示。 | 不从可见、可编辑或角色名推断。若将来必须独立于其他资源配置等级或启停，才需要另一个动作。 |
| D2：存量只发布一次目录增量（AC-03） | `authorization_model_f048.py::_resource_type` 已为所有动作生成关系，`app.can_share` 已存在。变化的是目录内容，不是 OpenFGA 模型。复用文件及文件夹编辑权升级器的预览、确认、校验和恢复逻辑。 | `publish_authorization_model_change.py::_target_actions` 只补从未出现的资源类型，无法补已存在的 `app`。不改其通用规则，也不在启动时自动扩权。仅当物理模型确有变化时才走模型发布。 |
| D3：按设备取权（AC-05、AC-06） | 鼠标悬停才查单张；无悬停设备请求当页权限。`AgentCard` 的窄屏「更多」仅在有操作时出现，不能等打开菜单后才查。最近使用本来就按页计算。 | 全设备预取会增加桌面首屏开销。若将来所有卡片都有常驻的菜单触发器，再考虑统一按打开菜单查权。 |
| D4：分享应用根地址（AC-07 至 AC-11） | `pages/share.tsx` 把 `app_…` 导向对话；托管应用没有对话。复制发布页同款、带尾斜杠的正式入口，保留浏览器当前协议、域名和端口。 | 不用聊天路由、预览地址或免登录链接。只有正式入口改为独立域名或部署前缀变化时再改链接构造。 |
| D5：按平台现行协议交接登录地址（AC-08） | 未登录的浏览器导航由代理页读取完整地址，跳转到平台登录落地页 `/`，用唯一的 `return_to` 保留路径、查询和片段。平台启动时已为 SSO 在本标签页保存返回地址。 | 不写跨标签页共享的 `localStorage`，不用服务端拼接地址（取不到片段）。只有登录协议变更时才调整。 |

## 4. 数据流与模块职责

两页都把分享回调传给 `AgentCard`。类型 5、10 保留对话链接，类型 35 使用正式站点入口。后端路径相对 `src/backend/bisheng/`，客户端路径相对 `src/frontend/client/src/`。应用代理与登录页的交接遵循 [F003 登录返回地址协议](../../v3.1.0-alpha1/003-platform-auth-session/design.md)，见 §5。

### 4.1 复制和访问是两次独立判断

```text
广场 ── 可见卡片 ── 鼠标悬停单查 / 触屏按页批查 ──┐
最近使用 ── 可见卡片 ── 复用已有按页批查 ─────────┴→ 有 share 且已上线、入口有效 → 复制正式入口

接收人打开正式入口 → 平台登录 → 本人 visible + 应用状态 → 应用或原有提示页
```

### 4.2 两处卡片共享同一入口规则

| 模块 | 职责与边界 |
|---|---|
| `api/v1/chat.py::get_online_chat`、`workstation/api/endpoints/apps.py::get_uncategorized_chat` | 在现有严格租户范围内，仅对显式请求的游标结果调用服务补权。不改 `sort_by=update_time` 原有分支和分页结果。 |
| `api/services/workflow.py::WorkFlowService` | `_scan_visible_apps_cursor` 保持 `additional_actions=()`；`_attach_hosted_app_entry_fields` 已为两条广场路径及最近使用提供 `slug` 和 `app_state`。在返回页上筛出可分享的托管应用，复用 `aenrich_apps_can_share`。最近使用不重复取权。 |
| `permission/application/business_authorization.py::batch_check_business_actions` | 按类型和 ID 取当前用户的 `share`，不按其他动作补权。分享计算结果只写回同类型、同 ID 的行，避免合并混合类型时仅按 ID 互相覆盖。保留 `_legal_actions_for` 对其他非法动作的过滤。 |
| `pages/apps/explore.tsx`、`api/apps.ts` | 复用与卡片一致的 `(hover: hover) and (pointer: fine)` 判断，非悬停设备在类型筛选、标签筛选、未分类和搜索时逐页传参。广场可同时按类型和标签筛选。开始搜索时重置类型并忽略标签；搜索中切换类型保留关键词，选择标签则结束搜索。设备能力切换时沿用请求序号丢弃过时响应，重新加载。 |
| `pages/apps/hooks/useLazyAppSharePermission.ts`、`api/permission.ts` | `HOSTED_APP_FLOW_TYPE` 映射为 `app`，只对提供分享回调、已上线且入口有效、没有预取结论的卡片按需查询。预取布尔值优先，明确拒绝不补查。托管应用单查用 `showError: false`，不改变其他调用的提示策略。 |
| `pages/apps/components/AgentCard.tsx`、`pages/apps/appUtils.ts` | 共用可用入口判断和 `getAppShareUrl`。按钮与菜单仅在明确允许时展示，处理器再次检查并隔离点击事件。调用方 `explore.tsx`、`hooks/useAppCenter.ts` 传入 `slug`，沿用 `copyText` 和已有三语提示，不调用 `recordUsedAppApi`。`useAppSidebar.ts` 原两参调用仍适用。 |
| `app_runtime/domain/services/entry_authz_service.py::authorize_entry` | 在每次访问时按接收人的登录、租户、`visible` 和状态决定是否进入；不查分享人身份，不要求接收人有分享权限。 |
| `src/app-proxy/app_proxy/login_handoff.py::render_login_handoff` | 仅对未登录的浏览器导航生成交接页。Platform 的 `getLoginReturnTo()` 校验并读取返回目标，登录后重新访问原入口。 |

beta2 切换类型时按应用 ID 保留卡片和位置动画。桌面托管应用按卡片和列表请求序号隔离查权结果；刷新首页时先隐藏旧卡的分享操作。新卡片首次悬停须拿到本次判定，重复悬停可复用同卡有效结果；刷新列表或切换账号后不继承旧允许。重查中或失败时不以旧数据放行。无悬停时只认本页明确的 `can_share`。不改工作流和助手现有缓存策略。

### 4.3 存量升级只改 `share` 的一个适用范围

`permission/application/knowledge_edit_scope_upgrade.py` 的 `KnowledgeEditScopeUpgrade` 与 `HostedAppShareUpgrade` 共用 `_ActionScopeUpgrade`，两处调用固定声明动作、目标资源和幂等前缀，不允许从命令行自由指定动作。保留 `scripts/upgrade_knowledge_edit_scopes.py` 的参数、输出、原有幂等键和已预览任务。新增 `src/backend/scripts/upgrade_hosted_app_share.py`，共用原有客户端初始化和关闭流程，独立前缀 `hosted-app-share-v1:`。

1. **预览**：校验当前模型绑定，读取完整 CURRENT 快照，仅将 `app` 并入 `share.resource_types`。保留其他范围、启停、等级、标准及自定义模型选择、同级授权策略与历史仅可见来源。重新推导模型。`SqlCatalogImpact.analyze_draft` 按批统计受影响的授权，不枚举用户与应用的笛卡尔积。输出缺失范围、影响计数和绑定当前基线的摘要。已完成时返回无变化。
2. **执行**：核验摘要、操作者和幂等键。复用 `CatalogService.build_draft/publish` 的持久草稿、影响复核、投影台账、原子切换和 SQL 确认。基线或影响变化则拒绝旧计划；不改应用授权记录，不补无关权限，不发新 OpenFGA 模型。
3. **恢复与验证**：原操作者用同一键恢复。仅允许继续相同增量，按已暂存或已切换状态继续发布或 `reconcile`。核对 SQL 当前目录、OpenFGA 活跃指针、模型校验和及持久化范围。已停用或未分级的 `share` 不自动开启。旧命令与新命令不能交叉恢复。

**上线顺序**：新装无需执行。存量先备份业务库、OpenFGA 和配置，在维护窗口暂停权限变更，确保所有 API、各类 worker 和 Beat 均换成兼容版本，再预览、人工核对影响、执行、验证。同步更新 Client 并刷新旧页面后再开放访问，避免旧客户端收到最近使用的 `can_share=true` 后拼出对话链接。升级前旧目录仍可读，普通用户不能分享。发布后旧代码不能加载新范围；不可只回滚程序。异常先按同一操作恢复，必要时在停写状态下一致恢复备份；已有新数据时须先确定保留方案。操作细节落在特性 `upgrade.md` 和 `src/backend/scripts/README.md`。

## 5. 已知坑与防护

| 事实 | 忽略时的后果 | 处理位置 |
|---|---|---|
| `APP_ACTIONS` 用于管理端，`MANAGEMENT_ACTIONS` 仅减去 `visible`。 | 加入 `share` 会让只有分享权的人看到构建管理信息。 | 不扩 `app_runtime/domain/schemas/app_authorization.py`，用管理列表与详情拒绝用例保护。 |
| 单查遇旧目录或停用动作会返回业务码 25001；管理员可能提前放行。批查已把该错误视为无此动作。 | 普通用户每次悬停弹错，或只用管理员验收而漏掉未升级。 | `useLazyAppSharePermission` 查询失败隐藏；普通账号测单查及批查。管理员保持 C4 顺序。 |
| 分享是附加信息，可见性才是列出应用的前提。 | 附加检查异常会清空广场，反之忽略可见性异常会泄露卡片。 | `WorkFlowService` 将托管应用分享批查与其他类型隔离；仅在附加检查处捕获权限服务不可用、目录未就绪或投影失败等明确异常，记录日志并置否。可见性失败仍拒绝。 |
| 运行时有效动作不含停用项。 | 用它判断升级是否完成，会把主动停用误报为迁移失败。 | 升级器 `verify` 读取完整已发布快照；不用管理员能否看见按钮代替。 |
| 仅勾选 `share` 的标准模型在增加 `app` 范围后会改变「仅可见」派生字段。 | 如果只在发布时把变动模型的授权引用纳入摘要，即使没有并发修改，发布器也会拒绝预览。 | `_HostedAppShareImpact` 复用 `SqlCatalogImpact.analyze_draft`，变动模型另按页校验全部授权引用。预览、草稿和两次发布复核使用同一摘要；保存草稿前先拒绝变化，避免之后通过恢复发布未确认的影响。旧命令和公共发布器不变。 |
| 自 `3901f8e605` 起，Platform 不在 `/admin` 消费登录地址，也不读 `localStorage.LOGIN_PATHNAME`。 | 只测试旧键写入会漏掉登录后返回默认工作台的问题。 | `app_proxy/login_handoff.py::render_login_handoff` 只向同源登录落地页传递 `return_to`，由 Platform 在启动时保存本标签页的 SSO 备用地址。回到入口仍须重新鉴权。跨组件检查见 [E2E](e2e-checklist.md)。 |
| 客户端 `BASE_URL` 是 `/workspace`，应用代理却在站点根下。 | 加客户端前缀会进入错误路由。缺少标识也不能回退到对话链接。 | `getAppShareUrl` 按 `src/app-proxy/app_proxy/authz.py::SLUG_PATTERN` 验证入口段，非合法值不复制；正常入口按单一路径段编码。 |

## 6. 对外契约与依赖

### 6.1 提供给调用方

| 契约 | 内容及使用者 |
|---|---|
| `GET /api/v1/chat/online`、`GET /api/v1/workstation/app/uncategorized` | 新增可选布尔查询参数 `include_hosted_can_share=false`。默认游标响应仍省略 `can_share`。传 `true` 时，只为当页托管应用返回布尔 `can_share`；不可分享时为 `false`。其余类型、游标、排序和结果总量不变。 |
| `GET /api/v1/workstation/app/used` | 沿用原有 `list`、`total` 与 `can_share` 字段；托管应用不再固定为假。`aenrich_apps_can_share(user, data)` 保留原调用方式。 |
| 权限目录、卡片 | 现有 `share.resource_types` 包含 `app`。`AppItem` 使用 `id: string`、`flow_type: 35`、`app_state: 'online' \| 'stopped'`、`slug?: string`、`can_share?: boolean`；未提供权限结果不等于允许。 |
| 剪贴板 | 托管应用为 `https://<当前站点>/apps/<slug>/`（协议和端口取当前站点）；其他应用仍为 `<origin><BASE_URL>/share/app_<id>_<flowType>`。 |

### 6.2 依赖及失效方式

- `POST /api/v1/permissions/check` 请求 `{resource_type: 'app', resource_id: '<id>', action: 'share'}`；仅 `allowed === true` 表示允许。没有权限目录增量时，普通账号可能收到 25001。
- 正式入口依赖站点 `/apps/` 路由与 `src/app-proxy/app_proxy/{config,login_handoff}.py`。`APP_PROXY_LOGIN_PATH` 默认 `/`，同源旧配置的 `/admin` 后缀转为 `/`，保留部署前缀。浏览器用 `URL.searchParams.set` 写入唯一的 `return_to`。Platform 在登录落地页读取并校验，SSO 丢失参数时使用本标签页十分钟内的备用地址。直接配置跨域身份服务时，代理页只写本标签页 `sessionStorage` 的 `bisheng:login-return`（`target`、`at`），不向外部 URL 附加应用地址。禁用存储时直连外部登录不能恢复该地址。XHR 和 WebSocket 不经过这段逻辑。
- 目录发布依赖既有 MySQL 或 DM8、OpenFGA、Redis 和线上相同的配置；绑定不一致、中断未恢复或影响变化均阻断发布。无新增二进制依赖。

## 7. 验证与可观测性

**自动验证**：权限层使用真实 SQL 目录夹具和模型求值器，对比新装和升级前后，验证自定义模型、拒绝、同键重试和中断恢复。比较 N、2N 下各阶段的 SQL、远端调用、扫描量、事务、内存与耗时。服务测试覆盖两种广场分页、混合列表及附加检查失败。客户端 Jest 覆盖真实卡片与 Hook、剪贴板失败、事件隔离和菜单。入口依赖用 `src/app-proxy/tests/test_login_handoff.py` 和后端 `test/app_runtime/test_entry_authz_service.py` 回归。离线测试不代替真实数据库和浏览器验收。

**隔离环境手验**：在 `src/backend/` 运行 `python scripts/upgrade_hosted_app_share.py plan`，确认只新增 `share → app`。经授权执行升级后用同一命令的 `verify` 核验。准备一个已上线测试应用，分别用有分享权、只有访问权、无访问权的普通账号访问 `/workspace/square?type=apps` 和 `/workspace/apps`。用鼠标、触屏分别复制，检查链接内容和「进入应用」操作。换浏览器打开链接，测试登录回跳、撤销分享与访问、跨租户、下线和重新上线。无管理权者还须验证管理列表和详情。

**定位问题**：先看升级输出的目录版本、`missing_scopes` 和 `impact`，再看浏览器单查的 `allowed` 或列表的 `can_share`。后端使用既有 `chat.online.total`、`apps.cursor.scan` 日志和分享附加检查失败日志。接收人无法打开时查应用代理的访问判定，不记录凭据。用 `docs/deploy-checklist/validate.py --affected` 复核 IAM-021、APP-023、APP-031 等自检项，目录增量以升级命令校验，不让自检写全局授权。

## 8. 不在本次解决的问题

不追踪谁转发了普通网页地址，不把用户浏览器中的地址当作凭证。已打开的页面不做权限变动实时推送；重新加载后重新判断，接收人每次访问仍受当前权限限制。只有产品要求可撤销的独立邀请或授权时，才需重新设计分享对象和生命周期。

## 修订历史

| 日期 | 改动 | 原因 |
|---|---|---|
| 2026-12-21 | 初版，用户已确认 | 规格确认：沿用「分享」和存量授权，不改变正式入口访问条件。 |
| 2026-12-21 | 实施 §4.2、§4.3；补记 §5 的摘要与登录回跳边界 | 单卡权限按挂载隔离；分享结果按类型写回，两端都校验入口。升级器以相同口径复核影响。 |
| 2026-12-21 | 用户确认修复代理登录回跳，补 D5、§5、§6.2 | 旧代理与当前平台登录协议不兼容。只更新地址交接，不改变登录、访问与管理权限的判定。 |
| 2026-12-22 | 迁入 beta2，按类型筛选和列表请求序号更新 §4.2 | 切换类型会保留同一张卡片。`ExplorePlaza` 和 `BishengApps` 刷新时暂停分享，防止复用上次允许的结果，同时保留位置动画。 |
