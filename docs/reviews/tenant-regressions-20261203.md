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
