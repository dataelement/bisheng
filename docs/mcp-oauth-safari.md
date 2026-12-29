# MCP 授权页面与登录恢复修复

本次联合修复已提交候选分支，尚未部署。前端工作目录为 `bisheng-safari-combined`，网关为 `gateway-safari-combined`，均使用分支 `fix/oauth-safari-combined`。候选已衔接各自客户线，不覆盖原工作目录。

105 基线补充：其实际 `/mcp-authorized` 由 Nginx alias 提供旧静态页，不加载 React。因此新增 `src/frontend/platform/public/mcp-authorized.html` 作为版本化兼容资产，并通过 17 项脚本测试。部署前必须核对实际路由，不能把 React 构建成功当作该静态入口已经更新。105 当前两类 callback 的授权、换码和只读 tools/list 已通过；这不是候选修复的部署后验收。

## 问题与对应处理

| 问题 | 处理 |
| --- | --- |
| 已授权、访问成功页后却进入工作台 | `ContextWrapper` 在挂载 `UserProvider`、`App` 之前独立渲染 `/mcp-authorized`；从后台私有路由移除该页。普通用户入口分流和登录后返回逻辑不再接管。支持 `BASE_URL` 和末尾斜杠，其他页面仍执行原权限校验。 |
| 自动回调未完成，手动点击可连接 | 两种成功页均立即提供原生返回链接，300ms 后尝试一次顶层导航。点击取消待执行的自动尝试，不再将导航或 iframe 加载视为客户端连接成功。 |
| 已登录但原页一直等待 | 区分 Cookie 缺失、会话失效、后端检测失败；不将后端错误当成尚未登录。提供“已登录，继续检测”按钮。 |
| 网络异常静默、请求重叠、429 后持续请求 | 请求结束后才安排下一次，单次检测 60 秒超时；错误按 5/10/20/30 秒退避，429 遵循 `Retry-After`。焦点恢复和手动按钮仍服从退避，授权等待期届满停止。 |
| 同出口用户互相占用较小配额 | 有效 pending 分别计数，另保留 IP 总量保护；无效 pending 不创建独立计数器。 |

独立交付页只转交已生成的授权结果，不签发令牌、不读取用户资料、不授予后台权限。回调白名单、授权码一次性消费、state、PKCE、确认授权和服务端回调注册校验保持原有边界。

## 配套与配置

- 前端入口：`src/frontend/platform/src/contexts/index.tsx`；交付组件：`src/frontend/platform/src/pages/McpAuthorized/index.tsx`。
- 网关：`mcpoauth/McpAuthorizeController.java`、`OAuthContext.java`、`McpOAuthProperties.java`，以及随 JAR 打包的 `src/main/resources/mcp-oauth-wait.js`。
- 配置 `success-url` 时委派前端；未配置时使用网关内置页。两种路径都需要验证。
- `authorize-per-min` 仍控制授权请求，并作为每个有效 pending 的轮询配额，默认每分钟 60。
- 新增 `authorize-status-ip-per-min`：轮询的 IP 总量配额，默认每分钟 600，必须为正数；现场按共用出口并发量评估。本次未修改生产配置。
- SSO 回调和授权入口须使用正确的同域登录链路；同源请求不会让浏览器跨主机共享 Cookie。

## 本地验证

最新联合结果：前端 66 项通过，网关 MCP 相关 189 项通过，实际生成页面脚本 19 项通过。另有 21 项 Chrome / Windows WebKit 浏览器对照通过，及 17 项 105 静态兼容页脚本通过。独立交付入口和成功页组件此前测得行、分支覆盖率均为 100%，不是全项目覆盖率。改动文件 ESLint 和两仓 `git diff --check` 通过。

网关已进一步统一完成出口：没有 `success-url` 的已登录自动授权和确认允许也返回内置交付页，响应 HTML 自带原生链接；等待页与其共用交付脚本。有配置时继续委派前端，不更改拒绝和无效请求的错误处理。

全量严格类型检查仍报 3 处错误：`eplusDebug.ts`、`assistant/robotDebug/index.tsx` 的 `ImportMeta.env`，以及 `PersonalToken/index.tsx` 的可选布尔值。使用同一依赖对 Git HEAD 基线快照重跑，3 条诊断完全相同；未修改这三个文件，也不将全量类型检查宣称通过。

前端以实际 `ContextWrapper`、`App` 和 `UserProvider` 作为整页入口，模拟用户接口、旁支 UI 及非目标路由。覆盖普通用户、管理员、遗留登录返回地址、非法回调、部署前缀，以及非交付页面仍按权限进入工作台。没有使用真实员工账号或连接生产环境。

在 `src/frontend/platform` 执行：

```powershell
pnpm exec vitest run src/test/mcpAuthorizedEntry.test.tsx src/test/mcpAuthorized.test.tsx src/test/userContextPlatformEntry.test.ts src/test/resolveRoutePermissions.test.ts src/test/routeFilterPurity.test.ts
```

在网关根目录执行：

```powershell
mvn -o '-Dtest=com.dataelem.gateway.mcpoauth.*Test' test
./scripts/test-mcp-success-page.ps1
```

第二条命令从实际 Java 控制器生成 HTML，再执行其中的脚本，覆盖成功页交付、相对确认跳转、串行检测、限流退避、异常恢复、超时、过期和成功后停止。它不是 Safari 真机测试。

开发环境通过隔离目录中的 `node_modules` 目录联接复用已有 pnpm 依赖，未新增或升级依赖。网关使用本机 JDK 17、Maven 3.9.9 和离线缓存。

## 验收边界

浏览器对照共 19 项通过：原 15 项实际组件对照，以及 4 项实际 Java 内置页回环交付对照。机制、逐项结果、复现方式和 Safari 真机边界见 [浏览器对照报告](mcp-oauth-browser-comparison.md)。这不改变下述真机待验收状态。

- Safari 和 Chrome 真机验收待执行，须分别使用普通用户和管理员，覆盖回环 HTTP、应用深链，以及网关内置和前端委派两种配置。
- 回环顶层导航可能展示客户端响应页或本机端口错误页；应用深链可能仍需用户确认打开。以客户端连接状态及令牌交换结果为准。
- 自动尝试后仍可手动重试，刷新、后退也可能重复交付。已消费授权码继续拒绝重用，不放宽一次性校验。
- 原授权标签已关闭、登录在另一个浏览器或 Cookie 域名配置错误时，需回客户端重新发起授权。
- 此侧会话不使用子代理，未进行新增改动的两轮独立模型审查。不得将本地通过视为已发布或 Safari 验收通过。
