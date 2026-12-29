# 授权成功页连接诊断（本地候选）

范围包括 React 独立成功页、`public/mcp-authorized.html` 和测试前端的可选 Nginx 采集路由。主设计为评审文档仓《专家套件-连接诊断埋点设计.md》。网关负责签发编号及采集事件。

## 测试前端的同源采集路由

授权成功页将事件提交到当前站点根路径 `/mcp-connection-events`。测试前端的 Nginx 将这一路请求转发给同环境的诊断网关。网关内置成功页由网关自身接收采集请求。

1. 从测试前端取当前生效的 `default.conf`。如果已启用 `compose.frontend-strip.override.yml`，以它实际挂载的配置为输入。
2. 从网关 [#36](https://github.com/dataelement/bisheng-gateway/pull/36) 对应检出目录提供 `docker/mcp-diagnostic-ingress`。确认测试成功页的外部 Origin 与网关的 `public-url` 或绝对 `success-url` 同源，并确认前端容器可以到达该测试采集网关。

   ```sh
   python3 docker/managed-mcp-105/render_frontend_diagnostics.py \
     --base-conf '<测试前端当前生效的 default.conf>' \
     --gateway-fragments '<已检出的网关目录>/docker/mcp-diagnostic-ingress' \
     --gateway-origin '<测试采集网关的 HTTP(S) 源地址，不带路径>' \
     --out-dir '<新建的测试配置目录绝对路径>'
   ```

   默认定位唯一的 `listen 3001;` 行。测试站点使用其他监听声明时，用 `--listen-directive` 指定该行。HTTPS 上游使用前端容器的系统信任链校验证书。HTTP 上游仅用于获准的隔离测试网络。
3. 将 `MCP_FRONTEND_DIAGNOSTICS_CONF_DIR` 指向生成目录，把 `docker/managed-mcp-105/compose.frontend-diagnostics.override.yml` 追加到测试前端现有 Compose 文件列表末尾。用实际前端镜像和网络先检查 Compose 解析结果及 `nginx -t`，再按测试环境发布流程更新 `frontend`。如果外层入口还按路径分流，确认它把该根路径送到提供成功页的前端。
4. 在测试成功页触发一次回跳，核对浏览器请求、Nginx 响应的 `X-Bisheng-Edge-Request-Id` 和网关诊断记录能关联。转发保留浏览器的 Origin，剥离 Cookie、Referer、SSO 令牌和内部身份头。回滚时从测试前端的 Compose 文件列表移除这一份覆盖并恢复此前配置。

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

## df7a84c7 本地review缺口补齐（测试与说明，未提交）

工作树：bisheng-1207-mcp-success-diagnostics；固定HEAD为 `df7a84c7d03699951a8a914360bb51a1d1c16a90`。本轮不改生产React、静态HTML、发送器、字段或路径，不签发编号、不模拟编号过期业务；网关仅向页面透传合法未过期attempt的约定由主侧负责。

### 新增场景与实际结果

| 场景 | 本地夹具与断言 | 证据界限 |
| --- | --- | --- |
| 返回未接管后再次点击 | 合成回环接收端让自动跳转和第一次原生点击各得到204，页面保留；第二次原生点击得到200。每次href与原callback逐字一致，自动仅一次、人工两次，manual事件仍仅一次 | 真实浏览器操作原生链接，但不是macOS或千问协议接管 |
| collector404/429 | 同源合成采集端实际写出指定状态；浏览器观察到HTTP失败或network failure后，手动链接仍返回，事件不重试 | Chrome可观察HTTP状态；本机Windows WebKit仅有requestfailed、未观察到原生fetch Promise回执。服务端写出不冒称客户端收到状态 |
| collector网络中断 | 只关闭采集端当前自有回环连接；浏览器实际观察到该请求失败；自动尝试后仍可手动返回 | 不断共享网络、代理或其他服务；不是远程故障注入 |

Chrome与Windows WebKit、React与静态页各覆盖四场景，共16个浏览器新用例，另有4类严格Origin负例；最终 **20 PASS/0 FAIL**。React成功页54项、真实入口6项共 **60 PASS**；静态原回归17项+诊断10项共 **27 PASS**；metadata/夹具策略 **5 PASS**。定向TSX ESLint、Python语法和diff检查通过。没有发现需要修改生产发送器的缺陷。

本轮RED为缺少新夹具策略的离线断言，1 FAIL/4 PASS；最小补齐测试夹具后5 PASS，不称产品缺陷RED。初始浏览器报告有4个WebKit观察层失败，保存在ignored `browser-results-initial.json`；增加Content-Length仍失败，另存 `browser-results-content-length-control.json`；原生Promise观察对照保存在 `browser-results-native-promise-control.json`。最终分离“服务端写出”“浏览器HTTP/网络观察”“JS回执”三层证据，不再错误地要求JS先读到状态才能测试手动返回。没有放宽Origin、无Referer、载荷固定字段或Chromium无Cookie要求。

最新产物：ignored `.scratch-backup/review-gaps-local/browser-results.json`、`unit-results.json` 与 `candidate-summary.json`。记录仅含合成编号、固定枚举、状态/计数和Cookie存在性布尔，不记录Cookie值、真实账号凭据或外部地址。Windows WebKit原始Cookie仍按前述已知差异保留观察，网关/反代剥离不由本夹具证明。

复现命令（仓库根；复用现有依赖，不安装；只本地回环）：

```powershell
python -I -B -X utf8 -m unittest discover -s scripts/tests -p test_connection_event_metadata.py -v
node scripts/tests/mcp-static-success.cjs
$env:GIT_NO_LAZY_FETCH='1'
node scripts/tests/build-safari-fixtures.cjs .scratch-backup/review-gaps-local
python -I -B -X utf8 scripts/tests/safari-callback-browser.py --review-gaps-only --artifacts .scratch-backup/review-gaps-local --static-page src/frontend/platform/public/mcp-authorized.html
```

`--review-gaps-only`不跑旧版对照、样式或网关模板；默认完整运行会同时包含新增场景。React测试为既有Vitest目标 `mcpAuthorized.test.tsx` 与 `mcpAuthorizedEntry.test.tsx`。本工作树缺少依赖，测试仅创建ignored node_modules junction复用既有本地安装；未安装/升级依赖，Vitest使用cache=false，不修改历史工作树依赖。

### 真实环境人工验收清单（本轮均未执行）

- [ ] **真实macOS Safari及真实千问**：同一合法编号、原callback完成页面展示；自动接管被浏览器/系统阻止时，第一次及再次原生点击可操作，提示选择打开应用；按受控服务端证据分别确认换码、首次MCP和列工具，不凭页面隐藏或点击认定成功。
- [ ] **重复返回**：第一次未交还、第二次点击保持同一callback及编号，不生成额外授权；若原授权码已消费，按已有一次性语义处理，不盲目重发写操作。manual事件按协议每类最多一次，并非每次点击都单列。
- [ ] **真实collector失败**：在获批隔离条件下验证404、429、断网或采集不可用不挡回跳；上报缺失记录为未知，不能据此断定客户端未发请求。
- [ ] **真实入口与代理**：主侧已报告Nginx与固定路径核对通过，本人未访问/复跑。对根部署与实际子路径部署，确认页面最终使用根 `/mcp-connection-events`，没有前缀重复或落到SPA；原callback不追加attempt。此Python夹具不是前端代理/Nginx/Java网关端到端证明。
- [ ] **传输隐私**：所有浏览器Origin严格完整同源、无Referer，载荷仅attempt_id/event/source；观察而不记录原始Cookie。确认真实采集专用网关及反代在进入采集器和日志前剥离Cookie/认证信息；Windows WebKit原始Cookie差异不能被测试豁免解释为剥离已生效。
- [ ] **编号边界**：由网关验证缺失、非法、过期attempt不进入成功页或采集关联；前端不新增本地TTL猜测、不通过改时间模拟合法关联。截图仅诊断编号与页面现象，不含地址栏查询、二维码或个人信息。

本轮未访问105/正式，未运行真实IAM/千问应用，未合并、提交、推送、部署。人工项交主侧安排，不将其与本地合成测试混计。
