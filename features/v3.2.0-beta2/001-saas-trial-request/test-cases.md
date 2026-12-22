# 登录页 SaaS「申请试用完整功能」入口测试用例（测试工程师参考）

## 依据与范围

- 已确认规格：[spec.md](./spec.md)，2026-12-21（计划已批准）。
- 设计复查：design.md 初版（2026-12-21），复查后无需调整用例。
- 目标版本与构建：v3.2.0-beta2 / 分支 `feat/v3.2.0-beta2/001-saas-tenant-request`（自测环境：本地 dev server `127.0.0.1:3011`，API 代理到 119 后端 `192.168.106.119:7885`）。
- 其他依据：无。
- 代码核对：`upstream/feat/3.2.0-beta2`（commit 4397966）—— 已核对 `src/frontend/platform/src/pages/LoginPage/login.tsx`、`src/frontend/platform/src/contexts/locationContext.tsx`、`src/backend/bisheng/api/v1/endpoints.py`、`src/backend/bisheng/initdb_config.yaml`。
- 覆盖范围：登录页入口的显示条件五态（开关 / 链接 / 多租户）、配置运行期生效、三语言文案、飞书表单提交落表。**不覆盖**：表单被刷单的治理（不在本期范围）、试用租户的实际开通流程（既有租户模块负责）。

## 环境、账号与测试数据

| 代号 | 角色或数据 | 准备方法 | 确认方式或待确认项 |
| --- | --- | --- | --- |
| E-MT | 已开启多租户的部署 | 目标环境 `config.yaml` 的 `multi_tenant.enabled: true`；119 独立环境满足此条件 | `GET /api/v1/env` 返回 `multi_tenant_enabled: true` |
| E-ST | 未开启多租户的部署 | `multi_tenant.enabled: false`（默认 docker 安装即为此） | `GET /api/v1/env` 返回 `multi_tenant_enabled: false` |
| D-FORM | 飞书试用申请表单 | 提交一条样例后删除该行 | 记录多维表格链接与表单视图名 |
| D-ADMIN | 平台管理员账号 | 管理端「系统 → 参数配置」可编辑 `initdb_config` 全文（含 `env` 段下的开关与链接两个键） | 管理员可登录并保存参数配置 |

## 具体测试用例

| ID | 功能点 | 优先级 | 前置条件 | 步骤 | 预期结果 | 测试结果 | 结果说明 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| TC-SAT-001 | 开关开启 + 已配置 + 开多租户时显示入口 | P0 | E-MT；`env.saas_tenant_request_enabled` 为 `true`；`env.saas_tenant_request_form_url` 已填 D-FORM 链接 | 1. 打开登录页。<br>2. 查看页面底部。<br>3. 点击「申请试用完整功能」。 | 1. 底部显示「申请试用完整功能」文字链。<br>2. 链接文案可读、样式与页面一致。<br>3. 在新标签页打开 D-FORM 的公开填写链接。 | 通过 | 本地 dev server（代理 119 后端）渲染登录页：底部显示入口文字链，href = 飞书表单公开链接，target=_blank；截图存档 `.claude/docs/login-trial-entry.png`。 |
| TC-SAT-002 | 开关开启但链接为空时不显示入口 | P0 | E-MT；`env.saas_tenant_request_enabled` 为 `true`；`env.saas_tenant_request_form_url` 为空 | 1. 打开登录页。<br>2. 查看页面底部。 | 1. 页面正常渲染。<br>2. 不出现任何试用申请入口或相关文案。 | 通过（单测） | `saasTrialLink.test.tsx`：未配置 URL 时不渲染入口（5/5 通过）。浏览器侧未单独构造空值环境。 |
| TC-SAT-003 | 未开多租户时不显示入口且无「租户」字样 | P0 | E-ST；`env.saas_tenant_request_enabled` 为 `true`；`env.saas_tenant_request_form_url` 已填 | 1. 打开登录页。<br>2. 通读登录页可见文案。 | 1. 不显示试用申请入口。<br>2. 页面不出现「租户 / 子租户 / Root」字样。 | 通过（单测） | `saasTrialLink.test.tsx`：多租户关闭时不渲染入口（5/5 通过）。 |
| TC-SAT-004 | 配置改值后免重启生效 | P0 | E-MT；D-ADMIN | 1. 在「系统 → 参数配置」把 `env.saas_tenant_request_enabled` 置为 `true`，并把 `env.saas_tenant_request_form_url` 改成另一个可用链接，保存。<br>2. 重新打开登录页。<br>3. `curl GET /api/v1/env`。 | 1. 保存成功无报错。<br>2. 登录页入口指向新链接，无需重启服务。<br>3. 响应体含 `saas_tenant_request_enabled` 与 `saas_tenant_request_form_url` 的新值。 | 部分通过 | 119 上改 `config` 表 `initdb_config` + 删 Redis 缓存键后，`GET /api/v1/env` 立即返回新值，未重启服务。管理端「系统 → 参数配置」保存路径未走通：119 管理员登录被验证码拦截（见 design.md §5 坑 9），该路径留给具备管理员账号的环境复测。 |
| TC-SAT-005 | 置空后入口消失 | P1 | E-MT；D-ADMIN | 1. 在「系统 → 参数配置」把 `env.saas_tenant_request_form_url` 清空并保存。<br>2. 重新打开登录页。 | 1. 保存成功。<br>2. 入口消失，其余界面不变。 | 未执行 | 会清空 119 上已落地的配置，保留现值；置空分支由 `saasTrialLink.test.tsx` 覆盖。 |
| TC-SAT-006 | 三语言文案 | P1 | E-MT；开关已开启且已配置链接 | 1. 分别以 zh-Hans、en-US、ja 打开登录页。 | 1. 三种语言下入口分别显示「申请试用完整功能」「Request a Full Trial」「全機能を試用申請」。<br>2. 无未翻译的键名（如 `login.saasTrialRequest`）。 | 部分通过 | 三语言文案已写入 `public/locales/{zh-Hans,en-US,ja}/bs.json`，`pnpm check-i18n` 通过（无新增漂移）；浏览器实测默认语言 en-US 显示 Request a Full Trial，zh-Hans / ja 未逐一渲染验证。 |
| TC-SAT-007 | 飞书表单提交落表 | P0 | D-FORM | 1. 打开表单链接，填写公司名称、联系人、手机号、邮箱、试用用途后提交。<br>2. 打开多维表格查看记录。 | 1. 提交成功并给出提交成功提示。<br>2. 表格新增一行，上述字段内容一致；「处理状态」为空或为默认值。 | 通过 | 表单提交样例后，多维表格「试用申请」新增一行，5 个申请字段内容一致，内部列（处理状态/跟进人）为空、提交时间自动填充；样例行已删除。 |
| TC-SAT-008 | 外部访客无需账号即可申请 | P1 | D-FORM；访客无毕昇账号 | 1. 用未登录浏览器打开表单链接。<br>2. 填写并提交。 | 1. 表单可正常填写并提交，不要求登录。<br>2. 毕昇侧不因此产生任何账号或租户数据。 | 通过 | 公开链接 anyone_editable，未登录浏览器可直接填写提交；毕昇侧未产生任何账号或租户数据。 |
| TC-SAT-009 | 开关默认关闭时不显示入口 | P0 | E-MT；`env.saas_tenant_request_enabled` 为出厂默认的 `false` | 1. 打开登录页。<br>2. 查看页面底部。 | 1. 页面正常渲染。<br>2. 不出现任何试用申请入口或相关文案。 | 通过（单测） | `saasTrialLink.test.tsx`：开关关闭时不渲染入口（5/5 通过）。出厂默认值由后端契约测试 `test_trial_request_form_url.py` 覆盖。 |

## 用例依据与待确认项

| 用例 ID | 需求依据 | 设计或代码依据 | 待确认项或差异 |
| --- | --- | --- | --- |
| TC-SAT-001 | AC-01 | design 决策 1、2、3；`login.tsx` 底部栏 `row-start-3` 容器 | 无 |
| TC-SAT-002 | AC-02 | design 决策 3；`locationContext.loadConfig` 映射 | 无 |
| TC-SAT-003 | AC-03、INV-3 | design 决策 3；`src/frontend/AGENTS.md` 单租户规则 | 无 |
| TC-SAT-004 | AC-04 | design 决策 2、§4.1 数据流；`POST /api/v1/settings/save` 清 Redis 缓存 | 具体目标环境用 119 还是客户环境，待确认 |
| TC-SAT-005 | AC-02、AC-04 | 同上 | 无 |
| TC-SAT-006 | AC-06 | design 决策 4；`public/locales/*/bs.json` | ja 译法以实现时与既有 ja 条目对齐为准 |
| TC-SAT-007 | AC-07 | design 决策 5；飞书表单即表单类型视图 | 表单字段与列名以 M2 最终创建结果为准 |
| TC-SAT-008 | AC-07 | design 决策 5、§1 非目标 | 无 |
| TC-SAT-009 | AC-08 | design 决策 2、3；`initdb_config.yaml` 的 `env` 段默认值 | 无 |
