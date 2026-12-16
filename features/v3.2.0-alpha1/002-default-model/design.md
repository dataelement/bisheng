# Design: 默认模型

> 只记录今天的实现和关键决策（含为什么不用其他方案、已知坑）。需求与验收见 [spec.md](./spec.md)。
> 架构法则引用 `docs/constitution.md`，不在此复制。前后端字段以项目侧《默认模型-接口约定》（2026-12-15）为准。

## 1. 总览

```
管理后台「用户可选模型」页 ──(现有 POST /llm/workbench)──> linsight_llm.chat_default_model_id（公司默认，按租户）
网页 / 客户端 ──GET/PUT /api/v1/dsh/me/default-model──> dsh_user_default_model（员工设置，按租户+员工）
客户端 ──GET /api/v1/dsh/models（顶层 default_model）
服务端按「员工设置 → 公司默认 → last」算到 last 为止；last 及最后兜底由调用方本地算
```

## 2. 数据（C2 / C3）

- 新表 `dsh_user_default_model`：`id, tenant_id, user_id, mode(varchar16: model|last), model_id(bigint null), version(bigint), create_time, update_time`，唯一键 `(tenant_id, user_id)`，`tenant_id` 索引。
- 无记录或 `mode` 为空 = 跟随公司；选「跟随公司」时保留记录、把 `mode` 置空，不删行。`version` 每次保存加一、只增不回退：PUT 带上读到的版本时，版本落后（例如客户端超时后才到达的旧请求）拒绝为 26130；不带版本的调用方（旧桌面端）保持后写覆盖。读写在 `SELECT … FOR UPDATE` 下进行。
- SQLModel 定义（`dsh/domain/models/user_default_model.py`）+ Alembic 修订 `v320_dsh_user_default_model`（`table_exists` 守卫，`update_time_server_default(conn)`，无 MySQL 专属表选项），两条建表路径一致，双库通用。
  - **未发布前合并修订**：`version` 列是评审中追加的，直接改在这个修订里，没有另开迁移。追加列时尚未推送，也没有在任何库上执行过。12月16日在独立临时 MySQL 8 实例上验证了升级和回滚；分支一旦推送或在共享库上执行过，之后的表结构改动必须新开修订。本地若已按旧修订建过表，先 `alembic downgrade v320_dev_credential_session_ref` 再升级。
- 表登记到 `core/database/tenant_filter._TENANT_AWARE_MODEL_MODULES`，读走自动租户过滤；仓库读写另包 `strict_tenant_filter()`，`require_tenant()` 拒绝无租户 / bypass 上下文。员工换租户后旧行自然不可见（AC-11）。
- 两端同时首次保存可能触发唯一键冲突或数据库死锁。唯一键冲突返回 `DshOperationConflictError`。对于项目识别的 MySQL、达梦临时写冲突，`_save_personal` 在原事务回滚后由 `retry_on_transient_db_conflict` 重开事务，并用请求携带的原版本重新校验。若另一端已成功，旧请求收到 26130，不会覆盖新值。

## 3. 取值（`dsh/domain/services/default_model.py`）

- `resolve_default_model(mode, model_id, tenant_model_id, visible)` 是纯函数，全部分支在这里，单测覆盖。
- **可见集合** = `model_catalog.visible_workbench_models(user_id)`：租户在线对话模型 ∩ 可见范围（模型管理员看全部），与网页模型列表、`/dsh/usage` 的授权检查同源。不用 `policy.allowed_model_ids`：那是计费开关下的另一条路径，但同样以可见范围为准，结果一致。
- **公司默认** = 当前租户 `linsight_llm` 配置原文里的 `chat_default_model_id`（与 `pricing.default_base_model_id` 同一读法）；可见性另算。每个租户只读自己的配置：子租户挂载时复制根租户的设置（`child_model_snapshot`），之后各管各的，运行时不再回退到根租户（`model_default_repository._resolve`）；子租户没有配置即公司没设。公司默认是根租户共享来的模型而共享被取消时，对员工不可见 → 当作没设。
- PUT：`mode=model` 时先校验在可见集合内，否则抛 **26177 `DshDefaultModelUnavailableError`**（261 段，HTTP 400，三语文案在 `packages/locales/src/api_errors`）；选中的就是公司默认时改存为「跟随公司」（保留记录、`mode` 置空，版本照常加一），以后公司改默认员工跟着变。

## 4. 接口

| 接口 | 实现 |
| --- | --- |
| `GET/PUT /api/v1/dsh/me/default-model` | `dsh/api/endpoints/default_model.py`，返回标准信封 `{status_code, status_message, data: DefaultModelState}`；业务错误同样走信封（`status_code=26177`） |
| `GET /api/v1/dsh/models` | 在端点层把 `read_default_model` 的结果挂到返回体顶层 `default_model`；它是可选扩展，限时 3 秒，超时或出错只记日志并省略字段，原有 `data` 照常返回（滚动升级、迁移异常时旧客户端不受影响）。列表无论是否开积分都按模型 id 升序，与后台表格、网页一致（开积分时原先按策略行顺序） |
| `GET /api/v1/dsh/config` | 能力声明加 `default_model: {version: 1}` |

**双凭证（决策）**：
- 中间件：两条路由登记进 `DSH_CREDENTIAL_ROUTES`。只有桌面凭证由端点自己认证（`dsh_session.is_desktop_bearer`：旧版 `typ=bisheng-dsh-access+jwt`，或新版桌面登录签发的 `typ=bisheng-platform-access+jwt` 且 `client_id=bisheng-desktop`；未验签，只用来选验证器，随后由 `desktop_principal` 验证，过期 / 撤销按桌面约定返回 `session_expired` / `session_revoked`）；其余一律走中间件的常规浏览器凭证选择（`access_credential()`：新版平台 Cookie `platform_session_hint` + `platform_access_{sid}`、平台 Bearer，冲突即拒；其次旧 Cookie、Bearer），与端点里 `get_login_user` 用的是同一套选择。不沿用市场接口那段只认旧 Cookie / Bearer 的分支：新版网页登录只有平台 Cookie，那样会建不起租户上下文，混合凭证时身份和租户还可能来自两份凭证。
- 端点按已验证身份的租户进入 `employee_tenant_scope`（与桌面 `principal_scope` 同一实现：本租户 + 根租户共享、清掉继承的管理员 / 绕过标志），不使用请求里另一份凭证带来的租户。
- 端点依赖 `employee()`：桌面令牌 → `desktop_principal` 后在 `principal_scope` 里执行；否则 `UserPayload.get_login_user`。桌面认证失败按市场的形状转成 `HTTPException(HttpStatus, {error, code})`，客户端据 `code` 处理重新登录。
- 路由挂 `RequestScope.CREDENTIAL`（端点自管认证，与 `/dsh/models`、市场一致）；`requestScopeRoutes.json` 已重新生成。
- 不用 `DshRoute`：它把错误转成 OpenAI 形状的真实 HTTP 状态，网页的统一请求层读不了；而桌面端调这些「平台型」接口本就按信封解析（参照 `/dsh/apps`）。
- **为什么不直接用 `get_login_user`**：桌面令牌不是平台令牌，中间件不为它建立租户上下文，`get_login_user` 也认不出它；只认浏览器会让客户端调不通。
- **为什么不只用 `desktop_principal`**：网页在未开启桌面模块的部署也要能用默认模型，`get_runtime` 在桌面模块关闭时直接拒绝。

## 5. 公司默认不可见时置空（AC-15）

`model_catalog.project_workbench_config`：`chat_default_model_id` 不在本人可见列表时置 `None`；`linsight_default_model_id` 仍按旧逻辑换成可见的第一个（深度研究不在范围）。调用方核对：
- `GET /llm/workbench` 仍返回员工可见列表。新日常会话按默认模型接口取值。历史会话和侧栏继续使用工作台配置中的可见默认，字段为空时按该响应的可见列表取首项，详见第 7 节。
- 深度研究 `agent_factory._resolve_model` / `workbench_impl._get_workbench_config` 只读 `linsight_default_model_id`，不受影响。
- 积分基准模型 `pricing.default_base_model_id` 直接读配置原文，不经过投影，不受影响。
- 管理后台编辑读 `/llm/workbench/settings`（原文），不会把置空的值保存回去。
- 平台 `useWorkbenchRuntimeConfig` 的使用方都不读 `chat_default_model_id`。

## 6. 管理后台

- `WorkbenchModel.tsx` 新增 `ChatDefaultModelField`（复用同文件的 `ModelSelect` 与 `handleDefaultModelChange`，随页面「保存」一起提交，不新增接口），作为插槽 `defaultModel` 传给 `UserSelectableModels`，渲染在标题下、表格上方；下拉选项按 `form.models` 里配置的显示名重命名后再传给 `ModelSelect`（只影响这个下拉，共用组件和深度研究下拉不变）；底部折叠区删除「日常模式默认模型」，深度研究默认保留。
- 默认模型下拉在页面保存期间禁用，避免保存后的刷新盖掉保存中途的新选择。
- 表格按模型 id 升序排列，与员工模型列表（`aget_online_chat_models` 按 id 排序）一致，表格第一行就是新会话最后兜底用的「可见的第一个」（需求 E3 / T35）。原来按提供方和更新时间倒序，和员工端顺序不同。
- 橙色提示：用现有 `GET /api/v1/dsh/admin/models/{id}/visibility` 的 `everyone`；关闭可见范围弹窗时失效 `['model-visibility']` 重新判断。只提示不拦保存。
- 文案不含租户字样（单租户部署同样适用）。
- 为什么作为插槽而不是在 `UserSelectableModels` 里直接用 `ModelSelect`：`WorkbenchModel` 已引入 `UserSelectableModels`，反向引用会形成循环依赖。

## 7. 网页（含客户端对话模式）

- **最小改动方案（2026-12-16 第八轮审查后定）**：网页只改三处——新日常会话的取值顺序、设置页「默认模型」、升级一次性提示；其余（已有会话、深度研究、知识 / 文章问答交接、手机宿主、侧栏 AI、发送流程）保持 `feat/3.2.0-alpha1` 原样。第四到第七轮加过的「新草稿决定并冻结」「发送门禁」「会话记录写入时机」「交接 / 宿主等待」都已撤掉：它们本身成了新问题的来源。因此 AC-19 末句「模型确定前不能发送」不再用门禁实现，新会话和基线一样在模型解析后即可发送。
- `hooks/useDefaultModel.ts`：一个 react-query 查询（`['dsh-default-model', userId]`）供对话、升级提示、设置页共用；刷新策略同模型列表（`modelConfigRefresh`：30 秒轮询、聚焦 / 重连重读）。读写都设 15 秒超时，且不触发服务可用性探测、不做 403 跳转、不弹全局错误（`skipMaintenance` / `skip403Redirect` / `showError: false`），失败由对话降级和设置页提示各自处理：断网时后台轮询失败若触发探测，会弹全屏维护页、卸载聊天页丢掉未发送草稿。读取用 React Query 默认的在线策略，离线时暂停，和模型列表一致；保存设 `networkMode: 'always'`，离线时立即失败（E9），不会排队到联网后自动提交。并发：读取和保存按用户共用「应答序号」，开始时领号，比已采用的应答更早的应答一律丢弃、保留缓存里更新的值，慢的旧读取不会盖掉保存或更新的读取（不用取消查询：被取消的读取会异步回滚缓存）；保存带上读到的 `personal.version`，服务端版本已更新时拒绝（26130），超时后才到达的旧保存不会覆盖之后成功的保存；保存应答写缓存前比较 `personal.version`，比缓存里低的（别处已保存更新的版本、本页已读到）不写；查询不使用中止信号，页面卸载时 React Query 不会取消读取并回滚缓存，旧应答由应答序号丢弃；保存失败立即提示，重读在后台进行；保存期间锁住下拉。服务端没有该接口（报错）时 `state` 为空，设置入口和提示隐藏，取模型完全按旧逻辑；之前读成功、之后读取一直失败时 `state` 同样为空（不沿用 React Query 保留的旧数据），新会话降级到原有取值，以免旧的公司默认压过已刷新的工作台公司默认。
- **新日常会话与设置页共用选模规则**。`newChatDefaults` 给出优先模型和兜底条件，由 `resolveChatModel` 解析。员工手选优先，其次为服务端返回的有效个人或公司默认，再查本地上一次选择。员工主动选「不设置」且上次不可用时，取默认模型接口返回的可见公司默认。最后使用可选列表的第一项。默认模型接口不可用时回到原来的工作台配置和位置兜底。
- **列表刷新失败**。新日常会话和设置页都用 `usableChatModels` 去掉已知不可见的个人和公司模型。若工作站只剩缓存列表且工作台配置刷新成功，再与工作台可见列表取交集。设置页的「当前」和失效提示显示上述解析得到的模型。即使新公司默认还没出现在候选列表，也不会显示一个无法用于新会话的名字。
- **历史会话和侧栏**。保留已有的会话记录、侧栏独立选择和上次选择的优先级。`readAdminDefaultModelId` 在日常模式工作台默认字段为空时取同一次工作台响应中的第一个可见模型。若工作台配置本身缺失，按原逻辑选列表最后一项。直接使用旧工作站列表的第一项可能选中已撤销的模型。任务模式继续读 `linsight_default_model_id`。
- **草稿与首轮**。默认模型数据晚到时可以替换自动套用的选项，保留本次会话的手选。每次明确的「新建对话」（`draftIdentity`）重新走一遍取值，已套用的默认在默认改变（设置页保存、别处修改）时跟着换，草稿里的手选保留。首轮日常消息被受理、拿到真实会话 ID 时（`onTurnCreated`），用发送时捕获的用户、草稿和实际模型把它写成新会话的记录（`pinFirstTurnModel`，不改「上次」），不依赖页面是否还停在原草稿；否则第二条消息会按「上次」解析而换模型。日常新草稿的手选记录按 `draftIdentity` 分开存（`convModel:daily:new:{draftIdentity}`，sessionStorage，只在本标签页），不再共用 `new`，别的草稿不会继承；直接打开的页面路由键一律是 `default`，这时用本页生成、页面存续期间不变的键，不把 `default` 当草稿标识；基线改写网址时迁移 `new` 记录，目标会话已有记录时不覆盖。会话记录另有内存层，只在浏览器存储写失败时启用（写成功即清掉，别的标签页改了同一记录时按 storage 事件失效），本页仍能命中，又不会挡住别的标签页存的新值。会话里切模型照旧写「上次」和会话记录，不改默认（AC-20）。
- 模型选择器保持原样（Callum 2026-12-15 定）：不加「默认」「（公司默认）」标记、不加「设为默认」、不在选择器旁提示设置不可用；默认模型只在设置页设。曾实现过「选择器旁设为默认」，因此决定已移除。
- 升级一次性提示（`DefaultModelNotice`，包住落地页输入框的选择器）：新会话里，员工没设过、生效的是公司默认、本地记录的「上次」存在且不同于当前模型（上次的模型已下架也算）、未点过「知道了」时，在模型按钮下方右对齐弹出（Radix 在下方放不下时自动翻到上方），不挡输入框，文案引导去设置里设置默认模型，或选「不设置」沿用上次使用的模型；点「知道了」写 `bs:{uid}:defaultModelNotice`。弹出时不抢输入框焦点。没有「上次」的新员工不提示。
- 设置页：第一项叫「不设置」（mode=last），只有它是当前值时显示成「不设置（沿用上次使用的模型）」/「不设置（当前：XX）」；模型项为「显示名 · 倍率」+「（公司默认）」。没存过设置、显示为「不设置（当前：XX）」时再点「不设置」会明确保存 mode=last，之后公司设了默认也不跟随；首次展示不写库。`GeneralSection` 加 `DefaultModelSetting`（共用 `SettingSelect`，已拆到独立文件以免循环依赖）。选项、选中项、灰字原因、失败恢复（下拉读的是缓存，失败不写缓存即恢复）按 spec AC-22。

## 8. 已知坑 / 限制

- **不可见模型的名字**：`personal.display_name` / `tenant.display_name` 由服务端补上（约定 12-15 补充）。可见的取员工模型列表里的显示名；不可见的走 `LLMService.get_dsh_model_metadata_snapshot`（校验租户归属和根租户共享），显示名优先用「用户可选模型」里配置的名称，否则用模型名；模型已删除或共享已取消时为 null，网页退回通用文案「你设置的默认模型暂不可用」。名字只用于展示，读取出错降级为 null；PUT 在写库前先取名字，写库后不会再因取名失败报保存失败。
- 商业版 Java 网关需要放行新路由 `/api/v1/dsh/me/default-model`（GET / PUT），不在本仓库。
- 客户端 jest：`pnpm install` 会装上未编译的 `canvas`，整套用例起不来；按 `client/AGENTS.md` 把 `node_modules/.pnpm` 下 canvas 软链改名即可。
- `test/dsh/test_foundation.py`、`test_model_audit_contract_api.py::test_config_declares_optional_fields_without_tenant_mode` 在基线上就失败（`DshSettings` 已无 `enabled` 字段），所以能力声明另写了 `test_config_declares_the_default_model_capability`。
- 请求范围清单：`scripts/export_request_scopes.py` 本机直接跑会因写 `/app` 失败，用测试环境调 `route_inventory(app.routes)` 生成。

- 审查时确认的基线问题（不在本需求范围，未修）：关闭积分计费时桌面模型列表 `runtime.read_visible_models` 用字典方式读 `WSModel`（`int(item["id"])`）会报错，`/dsh/usage` 的同类写法同样。

## 修订记录

- 12月16日复审。历史会话与侧栏恢复原来的选模顺序，新会话和设置页共用可见模型解析。独立 MySQL 8 实测确认并发首写存在死锁，补充整笔事务重试及版本复核。
