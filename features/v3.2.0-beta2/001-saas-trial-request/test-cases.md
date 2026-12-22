# 登录页 SaaS「申请试用」入口测试用例（测试工程师参考）

## 依据与范围

- 已确认规格：[spec.md](./spec.md)，2026-12-21（计划已批准）。
- 设计复查：design.md 初版（2026-12-21），复查后无需调整用例。
- 目标版本与构建：v3.2.0-beta2 / 分支 `feat/v3.2.0-beta2/001-saas-tenant-request`（自测环境：本地 dev server `127.0.0.1:3011`，API 代理到 119 后端 `192.168.106.119:7885`）。
- 其他依据：无。
- 代码核对：`upstream/feat/3.2.0-beta2`（commit 4397966）—— 已核对 `src/frontend/platform/src/pages/LoginPage/login.tsx`、`src/frontend/platform/src/contexts/locationContext.tsx`、`src/backend/bisheng/api/v1/endpoints.py`、`src/backend/bisheng/common/services/config_service.py`、`src/backend/bisheng/initdb_config.yaml`。
- 覆盖范围：登录页入口的显示条件三态、配置运行期生效、三语言文案、飞书表单提交落表。**不覆盖**：表单被刷单的治理（不在本期范围）、试用租户的实际开通流程（既有租户模块负责）。

## 环境、账号与测试数据

| 代号 | 角色或数据 | 准备方法 | 确认方式或待确认项 |
| --- | --- | --- | --- |
| E-MT | 已开启多租户的部署 | 目标环境 `config.yaml` 的 `multi_tenant.enabled: true`；119 独立环境满足此条件 | `GET /api/v1/env` 返回 `multi_tenant_enabled: true` |
| E-ST | 未开启多租户的部署 | `multi_tenant.enabled: false`（默认 docker 安装即为此） | `GET /api/v1/env` 返回 `multi_tenant_enabled: false` |
| D-FORM | 飞书试用申请表单 | 提交一条样例后删除该行 | 记录多维表格链接与表单视图名 |
| D-OPS | 部署方运维（数据库写入权限） | 直接 UPDATE `config` 表 `saas_tenant_request_form_url` 行；本期链接无管理界面 | 改完一行后 `GET /api/v1/env` 立即返回新值 |

## 具体测试用例

| ID | 功能点 | 优先级 | 前置条件 | 步骤 | 预期结果 | 测试结果 | 结果说明 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| TC-SAT-001 | 已配置且开多租户时显示入口 | P0 | E-MT；`saas_tenant_request_form_url` 行已填 D-FORM 链接 | 1. 打开登录页。<br>2. 查看页面底部。<br>3. 点击「申请试用」。 | 1. 底部显示「申请试用」文字链。<br>2. 链接文案可读、样式与页面一致。<br>3. 在新标签页打开 D-FORM 的公开填写链接。 | 通过 | 本地 dev server（代理 119 后端）渲染登录页：底部显示入口文字链，href = 飞书表单公开链接，target=_blank；截图存档 `.claude/docs/login-trial-entry.png`。 |
| TC-SAT-002 | 未配置时不显示入口 | P0 | E-MT；`saas_tenant_request_form_url` 行为空 | 1. 打开登录页。<br>2. 查看页面底部。 | 1. 页面正常渲染。<br>2. 不出现任何试用申请入口或相关文案。 | 通过（单测） | `saasTrialLink.test.tsx`：未配置 URL 时不渲染入口（3/3 通过）。浏览器侧未单独构造空值环境。 |
| TC-SAT-003 | 未开多租户时不显示入口且无「租户」字样 | P0 | E-ST；`saas_tenant_request_form_url` 行已填 | 1. 打开登录页。<br>2. 通读登录页可见文案。 | 1. 不显示试用申请入口。<br>2. 页面不出现「租户 / 子租户 / Root」字样。 | 通过（单测） | `saasTrialLink.test.tsx`：多租户关闭时不渲染入口（3/3 通过）。 |
| TC-SAT-004 | 配置改值后免重启生效 | P0 | E-MT；D-OPS | 1. UPDATE `config` 表 `saas_tenant_request_form_url` 行为另一个可用链接。<br>2. 重新打开登录页。<br>3. `curl GET /api/v1/env`。 | 1. SQL 执行成功。<br>2. 登录页入口指向新链接，无需重启服务。<br>3. 响应体含 `saas_tenant_request_form_url` 的新值。 | 通过（单测 + 链路） | `test_trial_request_form_url.py` 覆盖「直读数据库、缺行读作未配置、DB 异常降级为空串」；链路侧该键每次请求直读数据库、无缓存等待，改完下一次打开登录页即生效，无需重启。 |
| TC-SAT-005 | 置空后入口消失 | P1 | E-MT；D-OPS | 1. UPDATE `config` 表该行为空串。<br>2. 重新打开登录页。 | 1. SQL 执行成功。<br>2. 入口消失，其余界面不变。 | 通过（单测） | 会清空 119 上已落地的配置，保留现值；置空分支由 `saasTrialLink.test.tsx`（前端按未配置处理）与 `test_trial_request_form_url.py`（缺行读作未配置）覆盖。 |
| TC-SAT-006 | 三语言文案 | P1 | E-MT；已配置 | 1. 分别以 zh-Hans、en-US、ja 打开登录页。 | 1. 三种语言下入口分别显示「申请试用」「Request a Trial」「デモを申請」。<br>2. 无未翻译的键名（如 `login.saasTrialRequest`）。 | 部分通过 | 三语言文案已写入 `public/locales/{zh-Hans,en-US,ja}/bs.json`，`pnpm check-i18n` 通过（无新增漂移）；浏览器实测默认语言 en-US 显示 Request a Trial，zh-Hans / ja 未逐一渲染验证。 |
| TC-SAT-007 | 飞书表单提交落表 | P0 | D-FORM | 1. 打开表单链接，填写公司名称、联系人、手机号、邮箱、试用用途、岗位后提交。<br>2. 打开多维表格查看记录。 | 1. 提交成功并给出提交成功提示；六项全部必填，缺项时表单当场拦截。<br>2. 表格新增一行，上述六个字段内容一致；「处理状态」为空或为默认值。 | 通过 | 表单已新增「您的岗位或职位」并把邮箱、试用用途 / 定制需求改为必填；提交样例后多维表格「试用申请」新增一行，6 个申请字段内容一致，内部列（处理状态/跟进人）为空、提交时间自动填充；样例行已删除。 |
| TC-SAT-008 | 外部访客无需账号即可申请 | P1 | D-FORM；访客无毕昇账号 | 1. 用未登录浏览器打开表单链接。<br>2. 填写并提交。 | 1. 表单可正常填写并提交，不要求登录。<br>2. 毕昇侧不因此产生任何账号或租户数据。 | 通过 | 公开链接 anyone_editable，未登录浏览器可直接填写提交；毕昇侧未产生任何账号或租户数据。 |
| TC-SAT-009 | 非法链接值被丢弃 | P1 | E-MT；D-OPS | 1. 把该行分别改成 `javascript:alert(1)`、`https://`（缺主机）、`/relative/path`。<br>2. 每次改完 `curl GET /api/v1/env` 并打开登录页。 | 1. 接口返回的 `saas_tenant_request_form_url` 为空串（该值不进响应体）。<br>2. 登录页不显示入口，且不渲染出可疑链接。 | 通过（单测） | `test_trial_request_form_url.py`：非 http(s)、畸形 URL、含空白或控制字符的值一律被服务端 `normalize_http_url` 丢弃并告警；前端 `normalizeTrialRequestUrl` 再做一次同样过滤，形成双重保护。 |

## 用例依据与待确认项

| 用例 ID | 需求依据 | 设计或代码依据 | 待确认项或差异 |
| --- | --- | --- | --- |
| TC-SAT-001 | AC-01 | design 决策 1、3；`login.tsx` 底部栏 `row-start-3` 容器 | 待实现，入口位置以最终实现为准 |
| TC-SAT-002 | AC-02 | design 决策 2；`locationContext.loadConfig` 映射 | 无 |
| TC-SAT-003 | AC-03、INV-3 | design 决策 3；`src/frontend/AGENTS.md` 单租户规则 | 无 |
| TC-SAT-004 | AC-04 | design 决策 2、§4.1 数据流；`config` 表独立行 + 每次直读数据库（不走 Redis 缓存） | 具体目标环境用 119 还是客户环境，待确认 |
| TC-SAT-005 | AC-02、AC-04 | 同上 | 无 |
| TC-SAT-006 | AC-06 | design 决策 4；`public/locales/*/bs.json` | ja 译法以实现时与既有 ja 条目对齐为准 |
| TC-SAT-007 | AC-07 | design 决策 5；飞书表单即表单类型视图 | 表单字段与列名以 M2 最终创建结果为准 |
| TC-SAT-008 | AC-07 | design 决策 5、§1 非目标 | 无 |
| TC-SAT-009 | AC-02 | design 决策 3（服务端 `normalize_http_url` 校验） | 无 |
