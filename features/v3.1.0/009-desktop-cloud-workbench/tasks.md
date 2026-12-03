# Tasks: 云端工作台 —— 客户端（F009）

## 状态

- 分支：客户端 `feat/v140-cloud-workbench`（worktree `bisheng-desktop-v140/`，基于 `origin/V1.4.0` cfe01fad）。
- 2026-11-27 04:20：立项；依赖安装中。
- 2026-11-27 12:50：A1 通道完成（本地提交，未推送）。删除嵌入页 / 票据 `launch` 的工作挪到 B1（它们和「云端工作台」标签页是同一块界面，一起改才不会留下半截）。

## Tasks

- [x] A1 `workbenchCloud` 通道（企业插件服务 + 主进程转发 + 审计 + 失效）。覆盖 AC-01
  - 主进程：`desktop/workbench-cloud.ts`（信封校验、`/apps/{slug}` 路径守卫、按包名分页查员工端列表取 `cloud.slug`、slug 缓存）；`EnterpriseService.workbenchCloud()` 复用 `EnterpriseAuthTransport`（新增 `access().headers` 与 `limits`），附 `web-session` Cookie + Bearer，缓存到期前 15 秒换新，入口 401 再换一次；退出 / 切换账号时 `invalidateAuthSession` 一并切断流。
  - 代理：`/v1/workbench-cloud`（仅 owner 能力；流式回传同 `/v1/auth/request`）。
  - Harness：`workbench-cloud.js` `ctx.provide('workbenchCloud')`，按调用方 fiber 的 Loader 条目名 → `pluginManager.listBundles()` 前缀匹配 → 企业安装记录（`enterprise-installs.json`，revoked 拒绝）；`enterprise-auth.js` 抽出 `createBrokerStreamSender` / `encodeBrokerRequest`，新增 `createWorkbenchCloudTransport`。
  - 测试：`test/enterprise-workbench-cloud.test.ts`（8，含真实 mock 登录 + 真实 broker：转发 / 审计 / 401 重换 / SSE + 退出切断 / 越界路径 / 未绑定包 / 账号不符 / 非 owner）、`test/enterprise-workbench-cloud-sdk.test.mjs`（5）。
  - 未验：真实 app-proxy 对 Cookie / Bearer 的接受方式（本机无 app-proxy）；`x-bisheng-access-level` 真实值。
- [x] B1a 工作台页标签与 F130 下线（客户端提交 2，11-27 05:10）：「来自企业」→「企业工作台」、删「云端工作台」标签页；企业目录带 `source` / `cloud` / `disabled`，卡片「云端」标签；删除 `cloud-workbench-view.ts`、`cloud-workbench.ts`、`cloud-confirmation.ts`、`cloud-browse` / `cloud-membership` / `cloud-session-store` / `cloud-tools` / `cloud-collection-client`，IPC `enterprise-cloud:*`、preload 接口、代理 `/v1/cloud`、`desktopCloud` 提供；保留 `legacy-cloud-state.adoptLegacyCloudState`（1.3.0 升级时剥离旧条目）。测试：删 7 个旧文件，改 8 个，加云端标签用例；全量 vitest 与基线对比新增失败 0。覆盖 AC-02
- [ ] B1b 制作入口与指令：删 `submit` 页（三步说明、投稿表单、PR 进度查询、投稿指令），「制作我的工作台」直接 `createWorkbench(developmentPrompt)` + 复制 `completeDevelopmentPrompt` 到剪贴板并提示；指令按 §4.9.3 / §4.9.5 由客户端按「登录 / 服务器 / 运行时 / 权限」生成（企业插件提供 `/api/enterprise.workbenches/development-context`，服务端新增 `GET /api/v1/dsh/workbench-cloud/context` 返回 runtime_enabled / cloud_allowed / can_apply / pending_application）。覆盖 AC-03
- [ ] C1 发布工具 `bisheng_cloud_workbench`（guide / try / publish / status / apply）+ 提问卡片确认 + 打包提交 + 进度文件 + 菜单权限申请。覆盖 AC-04 / AC-06 / AC-09
- [ ] D1 `bisheng://workbench/*` 链接 + 原生确认框。覆盖 AC-05
- [ ] E1 本机试用（拉起服务、回环转发 + 身份头、开发凭据）+ 上线后换企业版本。覆盖 AC-07 / AC-08
- [ ] F1 进度轮询、系统通知、重启恢复。覆盖 AC-10
- [ ] G1 测试、typecheck、真实客户端走查。
