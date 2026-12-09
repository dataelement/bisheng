# Design: 云端工作台 —— 客户端（F009）

## 1. 目标与非目标

- 目标：按方案 §4.8 把客户端从「F130 的票据 / 工程编号 / 源码 checkout」模式换成「网页登录通道 + 发布工具 + 链接唤起 + 本机试用」模式。
- 非目标：Harness 本体改动；Windows 实测。

## 2. 关键约束（客户端 AGENTS.md）

- 主进程 / preload / 共享契约三层边界；特权 IPC 校验来源；路径按白名单；不拼 shell。
- 宿主插件 `client.js` 保持 `__ModuleLoader__` 协议，文案走 `ctx.locale`；中英同批。
- `src/` 新代码 TypeScript strict；企业代码现在在 `packages/dsh-desktop-enterprise/desktop/*.ts`。
- 不主动上传文档到客户端仓库（SDD 放服务端仓库）。

## 3. 现状（V1.4.0，接手必读）

| 位置 | 现状 | 本特性 |
| --- | --- | --- |
| `desktop/cloud-workbench.ts` `CloudWorkbenchService` | F130：`guide / list / create / checkout / resume / launch(票据) / publish(工程) / progress / limits` | 收掉 `launch` / `checkout` / `resume` / `create` / 工程注册；`publish` 改为按项目目录 + `kind: workbench`；新增 `try` / `status` / `apply` / 进度文件 |
| `desktop/cloud-workbench-view.ts` | 嵌入云端工作台页面的 BrowserView | 删除（云端工作台在客户端里就是普通工作台） |
| `desktop/cloud-confirmation.ts` | `dialog.showMessageBox` 原生确认 | 保留并扩展为 try / publish / apply 三种（链接路径用） |
| `cloud-tools.js` `registerCloudTools` | Agent 工具 `cloud_workbench` 八种操作 + pre-step 注入 | 换成 `bisheng_cloud_workbench`（§4.9.4），确认用 `ctx.userQuestions.ask()` |
| `deep-link.js` | `bisheng://` 登录链接解析 | 加 `workbench/{try,publish,status,apply}?path=` 解析 |
| `enterprise-service.ts` `webSession` / `cloudRequest` | 已有网页登录换取与带 Bearer 的 fetch | 通道复用 `webSession`（缓存、401 再换） |
| `packages/dsh-desktop-workbenches/client.js` | 工作台页 `Market`（含 `submit` 页、`createWorkbench`、`developmentWorkbenchAgentPrompt`） | 改名、`cloud` 标签、删 `submit` 页、按钮直开会话 + 复制 |
| `src/main/desktop-notification.ts` | 系统通知桥 | 复用 |

## 4. 分波

- **A 通道**：`workbenchCloud` 服务（企业插件 → 工作台插件，按调用方实例授权、按包名解析 slug、网页登录转发、SSE、审计、账号变化失效）；主进程 fetch 复用 `cloudRequest` 的 fetch 封装；删除 `cloud-workbench-view.ts` 与票据 `launch`。
- **B 工作台页与制作入口**：改名、标签、删 `submit` 页、按钮直开会话 + 剪贴板；指令生成按 §4.9（登录 / 服务器 / 运行时 / 权限）。
- **C 发布工具与确认卡片**：`bisheng_cloud_workbench`；`ctx.userQuestions.ask()`；项目目录校验；打包与 `/dsh/apps/deploy`；进度文件；`apply` 走菜单权限申请。
- **D 链接唤起**：`bisheng://workbench/*`；原生确认框；复用 C 的执行。
- **E 本机试用**：拉起本机云端服务、`cloudDevUrl` 回环转发 + 身份头、开发凭据注入；`try` 装开发版、上线后换企业版本。
- **F 进度与通知**：轮询、系统通知、重启恢复。

## 5. 决策

- 通道的「只放行自己的 slug」：按工作台插件包名查员工端列表 `/api/v1/dsh/market/workbenches`（F005 带 `cloud.slug`），缓存在账号会话内；本地 `cloudDevUrl` 工作台走 E 的转发。
- 项目目录校验与打包规则：复用现有 `PRIVATE` 排除与 `.bishengignore`，再加 `.local/`，并要求 `bisheng-app.yaml` 的 `kind: workbench` 与 `workbench.package / service` 目录在项目内。
- 确认内容只从项目读：清单 `name` / `slug`、工作台包 `package.json` 版本、`service/` 文件数与大小、`notes`；审批人由服务端返回（提交后的进度接口）。

## 6. 测试

- 单元（vitest）：deep link 解析；项目目录校验与打包排除；进度文件读写与状态机；通道的路径白名单与账号变化失效；提示词生成按条件。
- 真实客户端：开发版起本机服务端（`tools/f002-local`），走 TC-01 / 03 / 05 / 06 / 07 / 16 的客户端部分。
