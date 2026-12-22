# Design: 登录页 SaaS「申请试用」入口

> **本文档定位 — 现状快照（Why this How）**

**关联**: [spec.md](./spec.md) · [tasks.md](./tasks.md) · [plan.md](./plan.md)
**版本**: v3.2.0-beta2
**最后更新**: 2026-12-21

---

## 1. 目标与非目标

- **目标**：在毕昇登录页提供一个指向外部试用申请表单的入口，链接存放在数据库 `config` 表的独立配置行、运维改一条 SQL 即可生效；表单提交自动汇总进飞书多维表格供商务跟进。
- **非目标**：不做自助开户、不做试用生命周期管理、不在毕昇内建申请表、不暴露部署细节给访客、不做表单防刷。

---

## 2. 关键约束

- **单租户部署不得出现「租户」字样**（`src/frontend/AGENTS.md` 硬规则，与 INV-3 同源）。虽然对外文案已定为「申请试用」，入口仍以 `appConfig.multiTenantEnabled` 为显示门槛，双保险。
- **配置只落数据库，不做管理界面**：链接存 `config` 表的独立一行（键名 `saas_tenant_request_form_url`），运维改一条 SQL；本期不做 GUI，也不占用「系统 → 系统配置」页面的字段位。
- **后端只加取数与补行**：响应仍是 `GET /api/v1/env`，但本键改为从独立配置行读取，且每次请求直读数据库（不走 Redis 缓存），保证改完立即生效。
- **无新增错误码 / 无新增模块**：本 Feature 不引入后端异常路径，不占 MMMEE 编码段。
- **前端硬规则**（`src/frontend/AGENTS.md`）：TS only、函数式 + 具名导出、不直接 `axios`、英文注释、≤600 行/文件、新文案必须三语言同 PR。
- **「系统 → 系统配置」写的是整份 YAML**：`POST /api/v1/settings/save` 覆盖 `initdb_config` 全量内容；本 Feature 的链接**不走这条路径**，该页面仍可编辑其它配置项。

---

## 3. 方案对比与选定

### 决策 1：入口放在登录页哪里

- **备选**：
  - A. 底部栏（版本号所在行）文字链 — 优点：位置低干扰，不与登录动作抢注意力；底部栏本就是外链区（GitHub / 文档）；缺点：曝光度低，需要用户主动找。
  - B. 登录表单内「没有账号？注册」旁 — 优点：曝光高；缺点：与注册语义相邻，访客容易误点成注册；且该区域受 `register` / `shouldUseLdap` 控制，多一层耦合。
  - C. 底部栏图标按钮（与 GitHub / 文档同组） — 优点：视觉一致；缺点：图标不可自解释，访客不知道那是什么，转化率最低。
  - D. 独立落地页 — 优点：可承载完整营销内容；缺点：需要新路由与站点内容，超出本期范围。
- **选定**：A（底部栏文字链，版本号左侧、图标组外侧）
- **原因**：诉求是商业线索入口且访客零背景，必须可自解释；底部栏已是外链区，不挤占登录动作；文字链沿用文件内既有样式惯例（`text-blue-500 text-sm hover:underline`）。放在图标组**外侧**是因为图标组受 `!appConfig.noFace`（即 `show_github_and_help`）控制，放组内会被一起隐藏。
- **何时该重新考虑**：若上线后线索量明显不足（入口曝光不足），升级到 D（独立落地页）或在登录表单上方加一条横幅；届时需要产品与设计确认。

### 决策 2：链接怎么下发

- **备选**：
  - A. `initdb_config` YAML 的 `env` 段（`env.saas_tenant_request_form_url`）— 优点：零后端代码；缺点：管理员改它要在「系统 → 系统配置」里编辑整份 YAML，改一个键有误删整段的风险；本期要求「不做 GUI、改数据库即可」，该路径不满足。
  - B. 数据库 `config` 表的**独立配置行**（键名 `saas_tenant_request_form_url`）— 优点：运维一条 SQL 改值，不需要管理界面；每个环境一行，互不影响；沿用仓库既有范式（`web_config` / `jwt_secret` / `sandbox_endpoint` 都是独立行）。
  - C. 前端硬编码常量 — 优点：最省事；缺点：换表单要重新构建发版；每个环境都要改代码。
  - D. 新增专用后端接口 — 优点：契约清晰；缺点：为一个字符串新增路由 + 服务 + 权限，违反「最小完整改动」。
- **选定**：B
- **原因**：用户明确要求「链接配置不用做 GUI，改数据库即可」。独立配置行把「谁改」这件事收敛到运维一条 SQL，同时仍由既有的 `GET /api/v1/env` 下发给前端，前端契约与实现零改动；读取每次直读数据库、不走 Redis 缓存，因此改完下一次打开登录页即生效，无需重启。
- **何时该重新考虑**：若未来要在入口上做统计（点击埋点、来源渠道），那时才需要一个接口承载行为，而不再只是取值。

### 决策 3：入口的显示门槛

- **备选**：
  - A. 仅「链接非空」 — 优点：最简单；缺点：未开多租户的私有化部署也会出现试用申请入口，指向一个没有租户概念的 SaaS 表单，文案与产品不符。
  - B. 「链接非空」且「已开启多租户」 — 优点：未开多租户的部署完全不出现入口，与单租户不出现租户概念的硬规则一致。
- **选定**：B
- **原因**：`multi_tenant.enabled=false` 的部署本来就不提供定制租户，给它一个试用申请入口只会产生无效线索；平台侧读 `useContext(locationContext).appConfig.multiTenantEnabled` 即可判断，无需新接口。
- **何时该重新考虑**：若产品改为「未开多租户也允许收集试用线索」，则放宽为 A，并把文案改为与租户无关的说法。
- **补充（2026-12-21 实现阶段评审）**：门槛再加一条「链接必须是绝对 http(s) 地址」。配置值经 `normalizeTrialRequestUrl` 归一化：用 `new URL()` 解析后只接受 `http:` / `https:`，相对路径、畸形 URL、`javascript:` 等一律按「未配置」处理。理由：链接虽然只由运维配置，但它是直接进 DOM 的 `href`，一次误填就可能变成可点击的脚本链接；归一化函数是纯函数，单独可测。域名不做白名单（运维配置的外链域名不受限，属运营自由度），如需收敛可在同一函数加域名参数。
- **补充（2026-12-21 双轮评审后）**：前端归一化之外，**服务端也做同一道校验**（`ConfigService.normalize_http_url`：用 `urlsplit` 解析，要求 scheme 为 `http`/`https`、有 netloc 与 hostname、端口可解析、不含空白与控制字符），不合格的值直接丢弃并只告警，不进 `/api/v1/env` 的响应体。理由：这个接口是匿名接口，服务端不校验就等于把任意字符串交给调用方；前后端双重过滤，即使有人绕过前端也拿不到可点击的危险链接。

### 决策 4：对外怎么说这个词

- **备选**：
  - A. 「定制租户申请」 — 优点：与内部对象一致；缺点：「租户」是内部架构词，外部访客不理解，承诺强度也高于本链路实际做的事（人工开通）。
  - B. 「申请试用」 — 优点：访客零学习成本；承诺强度与「填表 → 人工开通 → 回访」的真实链路匹配；点击率更高。
- **选定**：B
- **原因**：本入口只收集申请并排队，不承诺自助开通；文案的承诺强度必须等于链路实际能做到的事。定制诉求不丢：表单保留「试用用途 / 定制需求」一列承接。
- **何时该重新考虑**：若入口将来要直接跳到「自助开通」，文案改回与开通动作一致的说法。

### 决策 5：试用申请数据落在哪

- **备选**：
  - A. 毕昇内建申请表 + 后端接收接口 — 优点：数据在自家系统里；缺点：要建表、迁移、租户隔离、脱敏、导出，工作量与合规成本都远超一个线索收集入口。
  - B. 飞书专用多维表格 + 表单视图 — 优点：表单视图的提交天然写入该表，零同步代码；商务已用飞书协作，跟进链路现成。
- **选定**：B
- **原因**：需求方（商务/PM）的工作方式就是飞书多维表格；且飞书表单即「表单类型视图」（`form_id == view_id`），每次提交自动新增一行，**不需要任何同步任务**。
- **何时该重新考虑**：若线索量级大到需要分析、权限分级或与 CRM 打通，则评估把表单提交改为写入毕昇开放接口再同步到 CRM。

---

## 4. 系统现状（接手必读）

### 4.1 数据流

数据库 `config` 表的独立行 `saas_tenant_request_form_url` → `ConfigService.get_trial_request_form_url()`（`src/backend/bisheng/common/services/config_service.py`，每次直读数据库）→ `GET /api/v1/env`（`src/backend/bisheng/api/v1/endpoints.py: get_env` 单独塞进 `env` 字典）→ `locationContext.appConfig`（`src/frontend/platform/src/contexts/locationContext.tsx: loadConfig`）→ 登录页底部栏（`src/frontend/platform/src/pages/LoginPage/login.tsx` 底部 `row-start-3` 容器）。

每一步：

1. **写**：运维直接改数据库——`UPDATE config SET value='<表单链接>' WHERE key='saas_tenant_request_form_url';`。本期不做管理界面，也不再往 `initdb_config` YAML 里塞这个键。
2. **存**：配置存 DB `config` 表的**独立一行**（键 `saas_tenant_request_form_url`），不与其它配置共用一整份 YAML 原文；读取不走 Redis 缓存，因此改完立即生效。
3. **下发**：`get_env()` 读这一行并放进响应的 `env` 字典；数据库读失败时降级为空串（入口不显示），不打断 `/api/v1/env`。
4. **取**：`locationContext.loadConfig()` 把 `res.saas_tenant_request_form_url` 映射为 `appConfig.saasTenantRequestUrl`（前端契约不变）。
5. **渲染**：`login.tsx` 底部栏按「链接非空 + `multiTenantEnabled`」渲染文字链。

### 4.2 关键数据结构 / 字段约定

| 字段 / 结构 | 类型 / 格式 | 说明 | 谁会消费 |
|---|---|---|---|
| `config` 表独立行 `saas_tenant_request_form_url` | string（可空） | 试用申请表单链接，空值 = 不显示入口；运维一条 SQL UPDATE 维护 | `GET /api/v1/env` → platform 登录页 |
| `appConfig.saasTenantRequestUrl` | string | 前端侧映射名（camelCase，与既有 `noFace` / `register` 一致） | `login.tsx` |
| `env.multi_tenant_enabled` | boolean | 多租户开关 | `login.tsx` 的显示门槛 |

### 4.3 关键模块职责

| 模块 / 文件 | 职责 | 不做什么 |
|---|---|---|
| `src/backend/bisheng/common/models/config.py` | 配置键枚举（`ConfigKeyEnum.SAAS_TENANT_REQUEST_FORM_URL`） | 不含业务逻辑 |
| `src/backend/bisheng/api/v1/endpoints.py: get_env` | 匿名可读的环境信息聚合 | 只把该键塞进响应，不做校验 |
| `src/backend/bisheng/common/services/config_service.py` | 读该配置行（直读 DB）、启动时补齐空行 | 不改其它配置的语义与缓存 |
| `src/frontend/platform/src/contexts/locationContext.tsx` | 把 `/api/v1/env` 映射成 `appConfig` | 不做业务判断 |
| `src/frontend/platform/src/pages/LoginPage/login.tsx` | 登录页渲染 | 不新增请求、不新增状态 |

---

## 5. 已知坑 / 反直觉事实

| # | 反直觉事实 | 如果不知道会怎样 | 在哪处理 |
|---|---|---|---|
| 1 | `config` 表的独立配置行在存量安装里不存在，运维 `UPDATE` 会命中 0 行 | 以为功能没做、以为要写迁移脚本或重新初始化数据库 | 启动时 `ensure_trial_request_form_url_row()` 补一行空值（不覆盖已有值）；`merge_missing_config` 的两级合并只管 `initdb_config` 段，管不到独立行 |
| 2 | `initdb_config.yaml` 移除 `env` 段里的链接键会让 `checks.json` 里指向 `initdb_config.yaml:252-265` 的 `code_refs` 行号前移 2 行 | 自检项的代码定位指错位置，排查时找不到对应块 | 同一次提交里把两份 `checks.json` 的行号一起改掉（版本目录 + `src/backend/bisheng/selfcheck/` 副本） |
| 3 | 「系统 → 系统配置」保存的是**整份** `initdb_config` YAML，不是单个键 | 改一个键时误删整段配置，把线上打挂 | 本 Feature 的链接**不走这条路径**（独立配置行），该页面的其它配置项行为不变 |
| 4 | `GET /api/v1/settings`（参数配置页读的接口）返回的是 `initdb_config` 全文，**看不到**本 Feature 的链接 | 在参数配置页里找不到入口，以为功能没做 | 本 Feature 的链接在 `config` 表独立行里，运维用 SQL 维护 |
| 5 | 飞书 `bitable field list` 只返回前 20 列，且 base/v3 建字段的请求体带 `property` 键会失败 | 以为字段没建而重复建，或建列直接报错 | 飞书操作脚本按 `page_size=100` 读、用 `{"field_name","type"}` 建 |
| 6 | 飞书表单是**表单类型视图**（`form_id == view_id`），提交自动写入该表；而 `bitable/v1/.../forms` 的 GET 会 404 | 以为要写同步任务；或读不到分享链接 | `form patch` 拿 `shared_url`；读回用 `form get`（base/v3） |
| 7 | 平台登录页是唯一可用的登录面：客户端 SPA 的登录布局 `src/frontend/client/src/routes/Layouts/Login.tsx` 直接 `return null` | 在客户端应用里加登录页入口，做了不生效 | — |
| 8 | 飞书表单的「问题」与多维表格的「列」是**同一个对象**：删掉一个问题会连带删掉那一列；而表单问题定好之后再补建的列**不会**自动变成问题 | 先建列再设问题 → 问题里混进内部列（处理状态 / 跟进人）暴露给外部填表人；或删问题时把列一起删掉 | 建表顺序固定为「先加 5 个申请问题 → 再用 `field create` 补内部列」 |
| 9 | 119 独立环境的管理员登录被验证码拦截（`use_captcha: true`），走不了管理端「系统 → 系统配置」的保存路径 | 想在目标环境验证「参数配置改值免重启生效」时卡在登录这一步 | 本 Feature 已改为改数据库独立行，不再依赖管理端登录；改前备份该行，数据库口令不落任何文档 |
| 10 | beta2 基线的前端测试本身就有 **29 个文件 / 86 个用例失败**（mock 缺导出、缺 Router 上下文、网络不可用、`dashboard.json` 缺 `stat_date` 键） | 把「测试全红」误判成自己改坏了 | 判定基线的办法：stash 掉本次改动后重跑同一批文件，失败集合一致即与本次改动无关 |
| 11 | 独立配置行在存量部署里可能不存在 | 运维 `UPDATE` 影响 0 行却没有任何提示，以为改配置没生效 | 启动时 `ensure_trial_request_form_url_row()` 补一行空值（不覆盖已有值）；补行失败记 **error** 级日志（唯一键冲突属多副本竞态，记 info）；运维也可先 `SELECT key,value FROM config WHERE key='saas_tenant_request_form_url'` 确认行存在再 `UPDATE` |
| 12 | 该键每次请求直读数据库、不进 Redis 缓存 | 以为要等缓存 TTL 才生效，或反过来担心性能 | 有意为之：改完立即生效是本 Feature 的验收项；单行主键查询开销可忽略，且读失败降级为空串不影响 `/api/v1/env` |

---

## 6. 对外契约与依赖

### 6.1 我提供给别人的（Outgoing）

| 契约 | 形式 | 谁在用 |
|---|---|---|
| `GET /api/v1/env` 响应新增可选键 `saas_tenant_request_form_url`（string，可缺省） | HTTP API（匿名可读） | platform 登录页；任何读 `/api/v1/env` 的脚本 |
| 登录页「申请试用」外链 | DOM | 外部访客 → 飞书表单 |

### 6.2 我依赖别人的（Incoming）

| 依赖 | 形式 | 风险点 |
|---|---|---|
| `GET /api/v1/env` 的 `env` 段整段下发 | 隐式数据契约 | 若后端改为白名单下发该段，前端会静默拿不到值（入口不显示，不报错） |
| 飞书多维表格 + 表单视图 | 外部系统 | 表单被删 / 分享关闭 → 入口 404；链接本身不在毕昇侧校验 |
| `multi_tenant.enabled` 配置 | 部署配置 | 关掉多租户后入口自动隐藏（INV-1 / INV-3） |

---

## 7. 测试与可观测

- **单元测试**：`src/frontend/platform/src/pages/LoginPage/saasTrialLink.test.tsx` 覆盖入口三态（有链接且开多租户 / 无链接 / 未开多租户）。
- **静态检查**：`pnpm --filter platform lint`、`pnpm --filter platform typecheck`、`pnpm check-i18n`、`pnpm --filter platform test`。
- **后端链路手动验证**：在任一部署直接 UPDATE `config` 表 `saas_tenant_request_form_url` 行后，`curl /api/v1/env` 应立刻返回该值（每次请求直读数据库，无缓存等待）。
- **运维落地步骤**：先 `SELECT key, value FROM config WHERE key = 'saas_tenant_request_form_url';` 确认行存在（存量部署由启动流程补齐），再 `UPDATE config SET value = '<表单链接>' WHERE key = 'saas_tenant_request_form_url';`；写完 `curl /api/v1/env` 复核返回值。若写的是非 http(s) 值，接口会返回空串并记一条告警日志。
- **前端手动验证**：本地 `pnpm --filter platform dev --port 3011`（3001 被本机常驻容器占用），`VITE_API_PROXY_TARGET` 指向目标后端，浏览器打开 `/login` 看底部入口与跳转。
- **无新增日志 / 指标**：入口是纯展示，不产生服务端行为。

实测记录（2026-12-21）：

- 单元测试：`saasTrialLink.test.tsx` 3/3 通过；`pnpm check-i18n` 无新增漂移；`lint` / `typecheck` 全绿。
- 全量 `pnpm --filter bisheng test`：471 个文件通过、29 个文件失败（基线即失败，见 §5 坑 10）；本次新增用例在失败集合之外且通过。
- 后端链路：119 环境写入配置后 `GET /api/v1/env` 立即返回 `saas_tenant_request_form_url` 与 `multi_tenant_enabled: true`，未重启服务。
- 前端可见性：本地 dev server（3011，API 代理 119）渲染登录页，底部显示入口文字链，href 为飞书表单公开链接、`target=_blank`；截图存档于 `.claude/docs/login-trial-entry.png`（不入库）。
- 双轮评审（2026-12-21）：① `mcp__zen__codereview` 工作流走完 15 个文件、提出 4 个问题（协议白名单缺失 / 注释语言违规 / 入口被 `noFace` 连带隐藏 / spec 与实现矛盾），均已修复；其外部专家模型两轮返回 503 未给出独立评分。② `mcp__zen__clink` → codex CLI 深度评审：**48/50**（质量 10 / 安全 9 / 性能 10 / 架构 10 / 文档 9），结论「可以提交」；其提出的「URL 只看协议前缀、建议解析校验」已落地为 `new URL()` 解析。

---

## 8. 后续改进 / 不打算做的事

- **点击埋点**：当前只知道入口存在，不知道点了几次、转化如何。若要做，需在决策 2 的「何时该重新考虑」处开口子（新增一个接口记录点击）。
- **试用转正式订单的衔接**：本期只到「处理状态」列的人工流转。
- **多表单分流**（不同地区 / 产品线不同表单）：本期只有一个配置键；需要时再加一个按条件选择的键。

---

## 修订历史

| 日期 | 改动 | 触发原因 |
|---|---|---|
| 2026-12-21 | 初版 | feature 设计确认 |
| 2026-12-21 | 补充 §5 坑 8-10、§7 实测记录 | 实现与验证阶段实测到的飞书表单耦合、119 验证码拦截、基线测试失败三件事 |
| 2026-12-21 | 决策 3 补充 URL 解析校验；§7 补双轮评审结论 | codex CLI 评审提出「只看协议前缀」，改为 `new URL()` 解析后校验 protocol |
| 2026-12-21 | 链接配置改为数据库 `config` 表独立行（不做管理界面）：改写 §1 目标、§2 约束、决策 2、§4 数据流与字段表、§5 坑 3/4/9/11/12、§7 验证方式 | 用户要求「链接配置不用做 GUI，改数据库即可」 |
