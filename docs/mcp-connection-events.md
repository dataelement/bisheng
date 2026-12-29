# 授权成功页连接诊断（本地候选）

范围：React 独立成功页与 `public/mcp-authorized.html`。未提交、未推送、未部署。主设计为评审文档仓《专家套件-连接诊断埋点设计.md》。本仓不实现网关编号签发、事件采集服务或 Nginx 路由。

## 页面契约

网关在成功页 URL 的现有 `callback` 参数同级提供 `attempt_id`，仅接受一个、严格 32 位小写 hex。不得往 callback 内追加编号；页面的原生链接和单次 300ms 顶层跳转仍使用原始 callback 字符串，白名单不变。合法编号以纯文本显示，缺失、重复或非法编号不显示、不上报，不影响回跳。

仅用同源 `POST /mcp-connection-events`，Content-Type 为 `text/plain`，JSON 仅含 `{attempt_id,event,source}`。React source 为 `react_page`，静态页为 `static_page`；事件为 `page_ready`、`auto_navigation_attempted`、`manual_return_clicked`。未实现可选的 page_hidden。

fetch 使用 keepalive、credentials omit、referrerPolicy no-referrer、mode cors、redirect error 和 cache no-store。不使用带认证的通用请求封装；不记录 callback、code、state、Cookie、用户或完整 URL。每类事件每页面挂载只尝试一次，不自动重试。React ref 在 StrictMode effect 重放时去重，清理会取消计时器；手动点击先取消自动跳转，不阻止原生默认行为。上报不 await，同步抛错、Promise 拒绝或长时间 pending 均不挡手动链接和计时。采集失败仍表示未知，不能解释为客户端未接管或已连接。

## 实际本地证据

- RED：静态页在合法编号显示断言失败；React 成功页 48 PASS / 1 FAIL，失败为合法编号未显示。生产实现随后补齐。
- 静态脚本：17 项原行为回归及 10 项诊断场景通过（合法/非法/重复/换行编号、原 callback、事件去重、异常及手动取消）。
- React 与独立入口/路由共 75 项通过，定向 TSX ESLint 与 diff 检查通过；最终结果见 ignored `.scratch-backup/connection-diagnostics/unit-results.json`。
- 浏览器：使用真实 React 组件、实际静态资产及合成同源采集端，Chrome 与 Windows WebKit 共 45 场景，39 PASS / 6 FAIL。原入口/样式/回跳回归通过；新增 Chrome 8 场景通过，WebKit 非法编号 2 场景通过，另 6 场景在 Cookie 缺失断言失败。不能称浏览器全绿。
- WebKit 的失败：事件、回跳、手动续接及 referrer 检查正常，但采集端观察到合成 Cookie。纯浏览器独立对照 `cookie-omit-control.json` 显示，Chrome 159 的 keepalive 开/关均无 Cookie；Windows WebKit 26.0 在 Request.credentials 明确为 omit、keepalive 开/关两种情况下仍发 Cookie。并非本页特有现象，保持 omit 配置及失败断言，未改用带凭据上报。此项是无 Cookie 传输验收未通过，不能仅靠静态 fetch 选项关闭。
- “自动未交还后点手动”由本地回环接收端先返回 204 保持原页，再手动原生链接返回 200 模拟；没有启动桌面协议处理器，不能当作真实千问接管成功。
- 报告和截图均为 ignored 本地合成产物，不含真实账号凭据。没有 macOS Safari；Windows WebKit 不是 Safari 真机。未验证真实 OAuth、105 同源采集端、网关编号关联、换码/MCP 就绪和正式环境。

复现（从仓库根，复用已装依赖，不安装）：

```powershell
node scripts/tests/mcp-static-success.cjs
node scripts/tests/build-safari-fixtures.cjs .scratch-backup/connection-diagnostics
python -B -X utf8 scripts/tests/safari-callback-browser.py --artifacts .scratch-backup/connection-diagnostics --static-page src/frontend/platform/public/mcp-authorized.html
```

React 测试在 `src/frontend/platform` 使用既有 vitest，目标为 `src/test/mcpAuthorized.test.tsx`、`mcpAuthorizedEntry.test.tsx`、`resolveRoutePermissions.test.ts`、`routeFilterPurity.test.ts`。独立审查和真实 Safari/采集端验收仍待主线程安排。部署必须来自审查合并后的资产，不能直接改运行容器。

## Origin 兼容性增量

用户实测发现 Windows WebKit 在 mode same-origin 下可发送 Origin:null，导致严格采集端拒绝。React和静态页现明确使用 mode cors；目标仍为固定根路径，redirect error、防凭据和no-referrer选项保留，未放宽采集端。

此增量先将测试预期切为cors：静态选项断言及React StrictMode选项断言均RED失败；替换实现后React成功页及真实入口58项、静态17+10项GREEN。浏览器采集夹具仅接受单一且逐字匹配页面HTTPS origin的原始Origin；缺失、null、异源、重复Origin四类实际回环请求均403。

最新报告为ignored `.scratch-backup/connection-diagnostics-cors/browser-results.json`：20个定向场景14 PASS/6 FAIL。Chrome及Windows WebKit的合法事件均收到原始完整Origin且无Referer；6项FAIL仍是Windows WebKit合成Cookie缺失断言，不是Origin问题，继续保留。前轮45场景报告为历史证据，不覆盖本次mode改动。新命令可在原浏览器脚本加 `--telemetry-only`，并使用 `.scratch-backup/connection-diagnostics-cors` 作为新的构建和产物目录。

## 原始Cookie观察与采集入口隔离（最新验收口径）

已用独立HTTPS回环探针对照Playwright注入、document.cookie及服务端Set-Cookie三种Cookie来源：Chromium的omit均无Cookie、include阳性对照有Cookie；Windows WebKit26.0的omit与include均带Cookie。只输出存在性布尔，不保存Cookie值。证据为ignored `connection-diagnostics-cors/cookie-source-control.json`。同批实际事件的Content-Type均为text/plain、Origin完整、Referer缺失、事件数量齐全；并非本次charset或导航回执丢失。

用户确认采集专用网关分支及反代剥离Cookie，因此最新浏览器fixture保留cookie_present，Chromium仍强制false；WebKit true只标记 `known_browser_difference=webkit_raw_cookie_despite_omit`。不豁免Origin、Referer、载荷精确字段和实际回跳检查，也不宣称原始请求无Cookie或网关剥离已验证。生产fetch仍为credentials omit。

fixture的Content-Type检查兼容text/plain及唯一UTF-8 charset（含带引号写法），拒绝其他类型、非UTF-8、重复/冲突参数；Origin仍要求单一、完整、逐字同源。具名metadata_checks和failure_check明确区分各项失败。新增纯离线负例先2FAIL，最小实现后4PASS，包含WebKit Cookie例外不能豁免Origin/Referer与额外请求体字段拒绝。

此前39/6及14/6报告保留为旧验收口径下的真实历史结果；最终结果将在本节补充，不倒改历史报告。没有macOS Safari、真实千问协议接管或105采集入口/反代验证。

最终全量浏览器运行：49 PASS / 0 FAIL（Chrome与Windows WebKit，含4类Origin拒绝检查及16个诊断场景）；报告 `.scratch-backup/connection-diagnostics-final/browser-results.json`。此通过采用上述已确认Cookie观察口径，绝不表示WebKit原始请求无Cookie或网关剥离已验证。React最终相关58项、静态27场景及metadata4项通过；前轮独立入口/路由75项报告另保留。运行中出现一次本地回环响应写入被浏览器关闭连接的异常输出，相关页面/事件断言通过；不视为产品错误或真实客户端成功证据。

隔离运行兼容：已复现 `python -I ... --help` 因脚本目录不在sys.path而导入失败；现通过importlib从__file__旁精确路径加载metadata helper，不扩展cwd/user模块搜索路径。修后同一-I帮助命令exit0、-I下metadata4项通过；含网关模板的整合浏览器由主线程另跑，不冒称本仓已执行该组合。
