# 「云端工作台」规范

版本：2026-11-27（v1）

这份规范讲**带云端能力的 BISHENG 工作台**怎么做：一个工作台包（装在每个同事的 BISHENG 客户端里）加一个云端服务（跑在公司服务器上），两部分怎么接、怎么本机试用、怎么发布。工作台包本身的包格式、界面、会话归属和本地自测仍以《工作台开发规范》为准；云端服务的运行契约以托管应用技能包「部署纳管」为准，调平台模型、知识库以「平台能力接线」为准。本规范只讲两部分**怎么接**；它和《工作台开发规范》冲突时以本规范为准。

本规范是自给自足的：接法、样例、链接、进度文件格式都写在这里。不要去翻 BISHENG 客户端的安装目录或源码找接口。

## 1. 什么时候需要云端能力

只有两种情况需要云端能力：

1. **多人要看到、修改同一份数据**：团队共享的台账、预约、名单、看板。
2. **关掉电脑也要继续运行的任务**：定时汇总、接收外部系统推送。

只给自己用、数据放在本机就够的，做成普通本地工作台；不要因为「以后可能共享」就默认做成云端版。先用一两句业务语言说出判断和理由，让用户确认，再按对应方式开发。

## 2. 项目结构和 `bisheng-app.yaml`

一个项目目录放三样东西：

```
customer-visits/
├── bisheng-app.yaml      # 应用清单（kind: workbench）
├── workbench/            # 工作台包：按《工作台开发规范》第 3 节
│   ├── package.json      # dsh 字段、版本号；包名就是工作台在客户端里的身份
│   ├── cordis.patch.yml
│   ├── server.js         # 工作台服务端入口（本机 Harness 里跑）
│   └── client.js         # 工作台界面
├── service/              # 云端服务：按「部署纳管」的运行契约
│   ├── main.py           # 或任何运行时的入口
│   └── requirements.txt
├── .local/               # 本机试用的数据库、日志（不进发布包）
└── .bisheng/             # BISHENG 客户端写的试用 / 发布记录（不进发布包，只读）
```

`bisheng-app.yaml` 完整样例：

```yaml
manifest_version: 2         # kind: workbench 要求 v2（bundle 交付）
kind: workbench            # 必填：这是一个云端工作台，不是普通托管应用
name: 客户回访台账          # 1–64 字，显示名
slug: customer-visits      # 小写字母、数字、短横线；云端服务地址 /apps/<slug>/
description: 销售团队共享的客户回访记录
runtime: python3.11        # 云端服务的运行时（python3.11 / node20）
port: 8000                 # 云端服务监听端口；平台也会用环境变量 PORT 告知
workbench:
  package: workbench       # 工作台包目录（项目内相对路径）
  service: service         # 云端服务目录（项目内相对路径）
capabilities:              # 只声明真正用到的平台能力；没有就不写
  models:
    - name: Qwen3-32B
  knowledge_bases: []
database:
  tables:
    - name: visits
      columns:
        - { name: id, type: integer }
        - { name: customer, type: text }
        - { name: note, type: text }
        - { name: author_id, type: integer }
```

硬性规则：

- `kind` 必须是 `workbench`；`workbench.package` 和 `workbench.service` 必须是项目内的目录（不能是 `..`、绝对路径或软链接到项目外）。
- `slug` 一旦发布就不要改：它是同事客户端里工作台包访问云端服务的地址。
- 本机数据和日志放 `.local/`；不要动 `.bisheng/`（客户端写的记录）；两者都不进发布包。
- 发布包还会自动排除 `.git`、`node_modules`、`.venv` / `venv`、`__pycache__`、`.env*`、密钥文件（`*.pem`、`*.key`、`*.p12`、`*.pfx`）、数据库文件（`*.db`、`*.sqlite*`）和 `data/`、`logs/`、`sessions/` 目录；更多排除项写在项目根目录的 `.bishengignore`（gitignore 语法）。
- 接口改动要向后兼容至少一个版本：同事的客户端可能还在用旧的工作台包。

## 3. 工作台包怎么访问云端服务：`ctx.workbenchCloud`

工作台包的**服务端入口**（`server.js`，在本机 Harness 里跑）通过客户端提供的 `workbenchCloud` 服务访问自己的云端服务。界面（`client.js`）只和本机的工作台服务端入口通信，和本地工作台一样；给 Agent 的工具也写在服务端入口里。

```js
// workbench/server.js
export const name = 'customer-visits'
export const inject = ['connection', 'tools', 'workbenchCloud']

export function apply(ctx) {
  // 面板用：读台账
  ctx.connection.fetch.register({ path: '/api/customer-visits/list', methods: ['GET'], requestBody: 'buffered', async fetch() {
    const response = await ctx.workbenchCloud.request('/api/visits')           // 路径相对云端服务根
    return new Response(await response.text(), { status: response.status, headers: { 'content-type': 'application/json' } })
  } })
  // Agent 用：新增一条
  ctx.tools.register(defineTool({
    name: 'customer_visits_add',
    description: '新增一条客户回访记录。',
    parameters: { customer: { type: 'string', required: true }, note: { type: 'string', required: true } },
    async execute(args) {
      const response = await ctx.workbenchCloud.request('/api/visits', {
        method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(args)
      })
      if (!response.ok) throw new Error(await response.text())     // 云端拒绝的原因原样交给用户
      return await response.json()
    }
  }))
}
```

路由注册必须写 `requestBody: 'buffered'`（没有它，GET 请求会被 Harness 的路由层拒绝成 400）。

`ctx.workbenchCloud.request(path, init?)`：

| 项 | 说明 |
| --- | --- |
| `path` | 相对云端服务根（`/apps/<slug>`）的路径，必须以 `/` 开头，可带查询串；不能有 `..`、`//`、`%2e`、`%2f`。 |
| `init.method` | GET / HEAD / POST / PUT / PATCH / DELETE；默认 GET。 |
| `init.headers` | 普通请求头；不能带 `authorization`、`cookie`、`host` 等受保护头，客户端会拒绝。 |
| `init.body` | 字符串或 `Uint8Array` / `ArrayBuffer`，最大 1 MiB。 |
| `init.signal` | `AbortSignal`，可中止。 |
| 返回 | 标准 `Response`：状态码、过滤后的响应头（含 `x-bisheng-access-level`）和流式响应体；`text/event-stream` 直接可读，可用于订阅。 |
| 超时 | 响应头 15 秒、空闲 2 分钟、总时长 30 分钟；响应体累计上限 32 MiB。 |

错误（`EnterpriseAuthError`，`errorCode` 字段）：

| `errorCode` | 含义 | 工作台该怎么做 |
| --- | --- | --- |
| `not_connected` | 客户端没登录企业账号 | 面板内提示「请先登录企业账号」 |
| `session_changed` | 请求期间账号切换或退出 | 重新读取身份后再试 |
| `workbench_unbound` | 这个工作台包没有对应的云端服务（没发布、已停用、或不是云端工作台） | 提示「云端服务不可用」 |
| `authorization_denied` | 调用方不是从企业目录安装的工作台包 | 本机开发版见第 8 节的 `cloudDevUrl` |
| `request_failed` / `request_timeout` | 网络或服务故障 | 页面内报错，稍后重试 |

`ctx.workbenchCloud.getState()` 同步返回 `{ connected, userId?, enterpriseId? }`。**不要自己处理登录**：不要保存、索要或在代码里写任何令牌、密钥、密码。凭据只在客户端主进程里。

订阅推送：云端服务可以提供一个 SSE 接口（`text/event-stream`），工作台订阅它，收到「数据变了」事件就重新读取；没有 SSE 时用定时刷新（30 秒一次即可）。请在服务端每 15–30 秒发一条心跳注释（`: ping`），避免被空闲超时切断。

## 4. 云端服务的运行契约

云端服务按托管应用的「部署纳管」契约运行，再加上下面几条云端工作台特有的要求：

1. **监听 `PORT`**：从环境变量读端口；本机试用和线上用同一套环境变量（`PORT`、`BISHENG_APP_DB_PATH` 等）。
2. **根路径 `/` 是健康检查**：不带身份也要返回 200 和一句说明，例如「这是『客户回访台账』的云端服务，请在 BISHENG 客户端的工作台里使用」。别人直接打开时不会只看到一行 JSON。
3. **身份从请求头读**，不信任请求体里的用户字段：

   | 请求头 | 含义 |
   | --- | --- |
   | `X-BiSheng-User-Id` | 当前用户 id |
   | `X-BiSheng-User-Name` | 用户名（URL 编码） |
   | `X-BiSheng-Tenant-Id` | 租户 id |
   | `X-BiSheng-Subject-Kind` | `human`（员工）或 `app`（应用自己） |
   | `X-BiSheng-Access-Level` | 这个人在本工作台上的等级：`viewer` / `manager` / `owner` |
   | `X-BiSheng-Request-Id` | 请求 id，写日志用 |

   `viewer` 是普通使用者，按业务规则读写（例如只能改、删自己写的）；`manager` 和 `owner` 能删、改任何人的。「只能改自己的」这类规则在云端服务里判断，不靠工具。
4. **请求体两种格式都要能读**：线上入口代理转发时去掉 `Content-Length`、改用分块传输（chunked）；本机试用入口也按分块转发。Python 标准库这类不自动解分块的写法，上线后会读到空内容——用 FastAPI / Flask / Express 等框架，或自己处理 `Transfer-Encoding: chunked`。
5. **数据库**：用 `BISHENG_APP_DB_PATH` 指向的 SQLite 文件（线上在 `/data/app.db`，本机在 `.local/`）；表结构写进清单 `database.tables`。删表、删列这类不可恢复的变化，发布时会要求用户在确认框里单独勾选。
6. **日志**写标准输出；本机试用时客户端把它收到 `.local/logs/`。
7. **调平台模型、知识库**：在清单 `capabilities` 里声明真正用到的，代码里按「平台能力接线」读环境变量调用；不要写模型地址或密钥。线上注入的是应用运行凭据，本机试用注入的是开发凭据，代码不用区分。

## 5. 调平台模型和知识库

见「平台能力接线」技能包（`bisheng skills sync` 可取；本机试用时客户端会把同一套环境变量注入云端服务进程）。要点：

- 只声明用到的 `capabilities.models` / `capabilities.knowledge_bases`；没声明的调用会被平台拒绝。
- 用环境变量里的地址和凭据，不要硬编码。
- 每个请求都带当前访问者身份（透传 `X-BiSheng-User-Id` 等），平台会按人计费和审计。

## 6. 给 AI 的工具怎么写

工作台包里给 Agent 的工具（写在 `server.js`，通过 `ctx.tools.register`）：

- **覆盖核心操作**：用户会说到的查、增、改、删都要有；做不到的操作在工具说明里写明「不支持，请在界面里操作」，不要让模型用别的工具绕。
- **写入防重复**：新增前先按业务键查重，或由云端服务做幂等；不要让「再试一次」变成重复数据。
- **删除先确认**：先列出要删的内容，得到用户同意再调删除接口。
- **拒绝原因如实转达**：云端服务按等级拒绝（例如查看者不能删别人的）时，工具把原因用业务语言告诉用户，不换别的工具绕过。
- **参数用业务语言**描述；不要暴露内部字段名让用户确认。

## 7. 面板写法

- 报错用页面内提示，不用会挡住整个面板的弹窗。
- 多人共享的数据用订阅推送（第 3 节 SSE）或定时刷新保持最新。
- 监听 `window` 的 `dsh-desktop:enterprise-account-changed` 事件（或轮询 `getState()`），账号切换后重新读取身份和数据。
- 没登录、没权限、云端不可用都要有明确的空状态文案。

## 8. 本机试用

在 BISHENG 客户端的开发对话里，由发布工具 `bisheng_cloud_workbench` 的 `try` 操作完成（外部工具打开 `bisheng://workbench/try?path=<项目绝对路径>`）：

1. 客户端请用户确认（对话里是提问卡片，链接是原生确认框）。
2. 把 `workbench/` 打包装到本机（同本地工作台安装），在切换菜单里标「开发版」。
3. 按清单拉起本机云端服务：读 `runtime`、`port`，注入 `PORT`、`BISHENG_APP_DB_PATH=<项目>/.local/app.db` 等平台同名环境变量；声明了平台能力时申请并注入开发凭据。
4. 本机工作台包的 `ctx.workbenchCloud` 请求被转发到本机云端服务（`http://127.0.0.1:<port>`），并注入当前员工的身份头、去掉 `/apps/<slug>` 前缀、按分块转发请求体——和线上入口一致。
5. 结果写 `.bisheng/desktop-publish.json`（`action: try`，`state: installed / cancelled / failed`，`application: applied / restart-required`，`localUrl`，`logs`）。

多人共享的效果只有发布后才能验证。本机试用记的是测试数据，不会带到线上。

## 9. 发布、进度和更新

- **发布**只在用户明确说「发布到企业」时进行：发布工具 `publish` 操作（外部工具打开 `bisheng://workbench/publish?path=<项目绝对路径>`）。客户端从项目里读出名称、slug、工作台包版本、云端服务文件数和大小、数据结构变化、发布说明，请用户确认后打包 `workbench/` + `service/` + 清单，以用户本人身份提交 `POST /api/v1/dsh/apps/deploy`，进入托管应用的发布流水线（平台检查 → 审批 → 上线）。
- **权限**：首次发布需要「插件和工作台 → 使用云端服务」菜单；没有时返回 `need_permission`，可以申请（`apply`）。更新已有工作台需要是它的管理者或所有者。
- **进度**：`status` 操作或读 `.bisheng/desktop-publish.json`；客户端会轮询并发系统通知，不要高频重复查。
- **上线后**：客户端自动把本机开发版换成企业版本；工作台出现在「工作台 → 企业工作台」，一开始只有发布人能看到，发布人是所有者，可以在管理后台「构建 → 插件和工作台」授权给同事。
- **更新**：改完递增 `workbench/package.json` 的版本号，再发布；接口向后兼容至少一个版本。

进度文件 `.bisheng/desktop-publish.json`（客户端写，外部工具只读）：

```json
{
  "action": "publish",
  "state": "waiting_approval",
  "stage": "approval_created",
  "approvers": ["王五"],
  "server": "https://bisheng.example.com",
  "slug": "customer-visits",
  "packageVersion": "0.1.0",
  "appId": "…",
  "deploymentId": "…",
  "application": null,
  "rejectReason": null,
  "failure": null,
  "updatedAt": "2026-11-25T20:30:00+08:00"
}
```

`state` 取值：试用 `installed` / `cancelled` / `failed`；发布 `submitted` / `checking` / `waiting_approval` / `online` / `rejected` / `failed` / `cancelled` / `need_permission`；申请 `pending` / `approved` / `rejected` / `not_allowed` / `cancelled`。

## 10. 外部工具用的 `bisheng://` 链接

在 BISHENG 之外（Codex、Claude Code 等）开发时，安装、试用、发布、申请权限都通过打开链接交给这台电脑上的 BISHENG 客户端完成（macOS：`open "链接"`；Windows：`start "" "链接"`；开发版客户端用 `bisheng-dev://`）。链接只能「提出请求」，确认由用户在客户端里点，结果写进度文件。

| 链接 | 客户端做什么 |
| --- | --- |
| `bisheng://workbench/try?path=…` | 检查目录（云端工作台项目或本地工作台包目录）→ 原生确认框 → 装到本机；云端工作台同时在本机拉起云端服务 |
| `bisheng://workbench/publish?path=…` | 检查目录（必须有 `kind: workbench`）、登录、「使用云端服务」→ 原生确认框 → 以用户本人身份提交 → 之后进度持续写进度文件 |
| `bisheng://workbench/status?path=…` | 弹出当前进度（不改任何东西） |
| `bisheng://workbench/apply?path=…` | 原生确认框「申请『使用云端服务』？」→ 提交菜单权限申请 → 结果写进度文件 |

`path` 是项目绝对路径，要做 URL 编码。不合规时客户端说明原因、不做任何事。

## 11. 样例

最小可用样例「客户回访台账」：`workbench/server.js` 如第 3 节；`service/main.py` 用 FastAPI，`/` 返回一句说明，`GET /api/visits` 列出记录，`POST /api/visits` 新增（从 `X-BiSheng-User-Id` 取作者），`DELETE /api/visits/{id}` 只允许作者本人或 `manager` / `owner`；`GET /api/events` 是 SSE，有写入时发一条 `event: changed`。清单如第 2 节。
