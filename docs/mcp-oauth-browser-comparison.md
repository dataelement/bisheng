# Chrome 与 WebKit 授权回调对照

## 本地结论

已在 Chrome 159.0.8154.113 与 Playwright WebKit 26.0（Windows）复现：旧成功页从 HTTPS 页面用隐藏 iframe 加载本机 HTTP 回调时，Chrome 发出了回调请求，WebKit 阻止该请求。WebKit 控制台明确记录 `requested insecure content` 和 `This content was blocked`。

普通用户的全局 `UserProvider` 还会把页面带到工作台。重要区别不是 Chrome 没有跳工作台，而是本地 Chrome 在跳走之前已经交付了回调；WebKit 未交付回调就被带走。这能解释“Chrome 能连接、Safari 停留授权中”的组合现象，但现场是否命中此机制仍须对齐实际 callback 类型。

| 实际前端整页入口 | Chrome | Windows WebKit |
| --- | --- | --- |
| 旧代码，普通用户 | iframe 回调 1 次，随后进入工作台 | 回调 0 次，进入工作台，控制台报 mixed content 阻止 |
| 旧代码，管理员 | iframe 回调 1 次，留在成功页 | 回调 0 次，留在成功页；手动点击后顶层回调 1 次 |
| 修复后，普通用户 | 顶层回调 1 次，无工作台跳转，无用户资料请求 | 顶层回调 1 次，无工作台跳转，无用户资料请求 |
| 修复后，管理员 | 顶层回调 1 次，无工作台跳转，无用户资料请求 | 顶层回调 1 次，无工作台跳转，无用户资料请求 |

原 15 项实际组件浏览器对照符合预期。其中旧实现的失败行为是对照预期，不是将其认作可用。统一完成出口后，新增 Chrome / WebKit 各两项实际 Java 内置页对照：自动顶层回环与禁用 JavaScript 后点击静态链接，共 19 项通过。最新前端 66 项、网关 184 项和生成脚本 19 项结果见 [联合修复说明](mcp-oauth-safari.md)。未部署。

## 如何复现

在前端仓库根目录执行：

```powershell
node scripts/tests/build-safari-fixtures.cjs
python -I scripts/tests/safari-callback-browser.py
```

若还需验证网关独立内置页，先在配套网关执行 `scripts/test-mcp-success-page.ps1`，再运行：

```powershell
python -I scripts/tests/safari-callback-browser.py --gateway-fixtures ../gateway-safari-combined/target/mcp-success-page-tests
```

依赖已有前端 node_modules、Python Playwright、Chrome、WebKit 测试内核及 OpenSSL。脚本仅启动本机 HTTPS 测试站点和 HTTP 回调接收器，完成后关闭服务和浏览器，不使用个人浏览器配置、不访问生产、不唤起桌面千问。

默认产物位于 `.scratch-backup/browser-investigation/`：

- `browser-results.json`：15 项结果、版本、逐请求时间线、控制台错误。
- `source-manifest.json`：源码基线、组件来源与模拟边界。
- 各测试截图、旧版与修复版前端 bundle。
- 临时自签证书和私钥仅用于本机测试，不应作为项目交付物发布。

`full` 模式执行实际 `ContextWrapper`、`App`、`UserProvider` 和成功页组件；用户接口、旁支 UI 和非目标路由为测试替身。旧版成功页与入口包装器来自本地 Git HEAD，修复版来自隔离目录的当前文件。

`mounted` 模式把实际成功页直接放在实际 `UserProvider` 内，以可控用户接口延迟复现“成功页已挂载，随后全局权限判断跳走”。它是时序对照，不能取代整页结果。首次脚本采用固定等待，未等待到 WebKit 工作台导航；现已改为等待真实 URL 变化，不通过延长或关闭安全规则来制造预期结果。

HTTPS 证书异常仅在独立测试上下文中接受；未关闭 mixed-content 检查。测试 state、授权码和用户资料全部为合成值。回调接收次数表示本机测试监听器收到 HTTP 请求，不代表真实千问换取令牌或 MCP 调用已成功。

## 现场结论的边界

现场操作、截图脱敏与验收记录按 [Safari 真机授权验证步骤（现场版）](Safari真机授权验证步骤-现场版.md) 执行；该指南不包含部署或更改生产配置的操作。

1. 本次直接验证的是 HTTPS 成功页到 `http://127.0.0.1` 的回环回调。若现场是 `qwenwork-cn://mcp-oauth`，需要另行确认应用深链的自动唤起行为，不能套用 iframe mixed-content 结论。
2. 生产日志摘要没有给出 callback 协议、Safari 版本、成功页响应的实际前端版本和控制台错误；因此这是已复现且与现象吻合的机制，尚不宣称生产根因完全闭环。
3. Windows WebKit 不是 macOS Safari。Safari 的平台行为和真实千问接管仍需真机验收；现有修复在本机两个浏览器的 HTTP 回环路径中有效。

官方机制依据：[WebKit 回环 mixed-content 问题](https://bugs.webkit.org/show_bug.cgi?id=171934)、[WebKit localhost 信任处理不一致](https://bugs.webkit.org/show_bug.cgi?id=281149)。测试平台限制见 [Playwright 浏览器说明](https://playwright.dev/docs/browsers#webkit)。

105 适配补充：新增版本化静态页后，通过 `--static-page src/frontend/platform/public/mcp-authorized.html` 可与网关 HTML 一起验证。最新联合运行 21 项浏览器对照通过（原 19 项加两种浏览器各一项静态页顶层交付），静态页另有 17 项脚本验证。105 当前仅完成旧版协议基线，尚未部署候选。
