# 同主机 HTTPS 工作区网关

适用于已有 Compose 部署，要求 Compose ≥ 2.17、同版本的网页端与 app-proxy、已启用的 `app-runtime` 和企业可控的托管应用。沿用原部署时无需增加配置。Helm 仅清理旧入口请求头，双端口入口需由集群网关另行接入。

## 接入前

- 准备单个小写 DNS 域名、受信证书、完整证书链和专用私钥目录。确认客户端能访问同一主机的 TCP 443 和 8443。已有网关占用端口时应合并路由，并把模板中的回环地址、Docker DNS 和内部服务名替换为现场地址。
- 默认叠加文件保留原 3001 映射。限制 3001 仅供受信网络访问，禁止对外发布 app-proxy 的 8090。所有直达 app-proxy 的其他入口都必须删除客户端传入的 `X-Bisheng-Workspace-Port` 并丢弃带下划线的请求头。自定义 `BISHENG_NGINX_CONF_DIR` 时同步核对实际挂载的 `default.conf`。
- 两个端口的 DOM 和本地存储分离，Cookie 仍共享。平台会话须使用 Secure、HttpOnly。保留 app-proxy 鉴权和凭据过滤。不同托管应用也共享 8443 的源，不能将该方案用作不受信代码的独立安全沙箱。
- 在 `docker/.env` 加入以下示例值并替换为现场参数。主机名不带协议、端口或路径。证书目录内文件名为 `fullchain.pem`、`privkey.pem`，两者须能从挂载目录内直接读取。可用 `BISHENG_WORKSPACE_NGINX_IMAGE` 指定已审核、支持官方 envsubst 入口脚本的镜像。

```dotenv
BISHENG_WORKSPACE_HOST=portal.example.com
BISHENG_WORKSPACE_TLS_DIR=/etc/bisheng/portal-tls
```

### 先确认后端看到的登录地址

在生成后端配置的源文件里合并下列字段，保留已有的会话策略。按现场原有的受管配置流程生成新版本，确认后端实际挂载的 `config.yaml` 生效。示例域名须与 `BISHENG_WORKSPACE_HOST` 一致。以下只用于单一对外域名的部署。

```yaml
platform_auth:
  public_origin: "https://portal.example.com"
```

若已有相同的固定公开来源，或已精确配置可信反向代理并验证后端识别为 HTTPS，无需重复设置。多域名环境逐项核对实际代理地址与公开来源。容器网络里后端的直连来源通常是前端容器，默认只信任回环地址。仅透传 X-Forwarded-Proto 可能仍会把登录判为 HTTP。不要把 8443 加入登录来源，不要信任全部代理地址。核对登录和续期返回成功，平台访问与刷新 Cookie 具备 Secure 和 HttpOnly。回退时一并还原本轮变更的公开来源配置。

## 自检和启用

从 `docker/` 执行。自检使用本地 Docker 镜像、OpenSSL 临时证书、回环上游和容器内 curl，无联网、主机端口或业务依赖。自定义镜像请先在当前 shell 导出镜像变量。

```bash
bash nginx/hosted-workspace/check.sh
docker compose -f docker-compose.yml -f compose.hosted-workspace.yml --profile app-runtime config --quiet
```

运维在维护窗口内执行以下命令。保留原项目名、环境文件、已启用的其他 Compose 文件和 profiles，最后追加工作区文件。需要重建 frontend 以增加端口映射，期间可能短暂中断。app-proxy 须已运行，模板采用请求时 DNS 解析，配置检查不会验证上游存活。

```bash
docker compose -f docker-compose.yml -f compose.hosted-workspace.yml --profile app-runtime up -d --no-deps frontend hosted-workspace-edge
docker compose -f docker-compose.yml -f compose.hosted-workspace.yml --profile app-runtime exec hosted-workspace-edge nginx -t
```

网关共用 frontend 网络，443 通过回环地址访问原 3001，8443 仅转发已发布应用路径。重建 frontend 后同步重建网关，证书或模板更新后重新创建网关。无需另设业务开关。

## 现场验收

1. 443 请求 `GET /workspace/hosted-workspace.json` 返回 `{"port":8443}`，类型为 `application/json` 且 `Cache-Control: no-store`。确认正常登录、工作区、应用中心顶层访问和审批预览。未登录时分别直开两端口的应用路径，完成登录后应回到 443 原应用路径，保留查询与片段。自定义登录目标需单独核验。443 保留新标签内应用的同源子页面，拒绝跨端口嵌入 443 的应用页面。缺少 Sec-Fetch-Site 的旧浏览器仅保证顶层访问。
2. 8443 仅允许 `/apps/<slug>/...`，根路径、API、预览和配置地址应返回 404。验证错误 Host、伪造端口头、未登录、跨租户、撤权及下线请求均不能取得应用内容。检查托管应用未收到平台凭据。
3. 用真实应用核对资源、表单、重定向、WebSocket 101 及双向消息、同源子框架和刷新。网关追加父站限制并禁止 worker，不会放宽上游 CSP。站点策略、端口受限或依赖 worker 时，验证新标签页仍可用。回环自检仅验证网关路由和升级头，不能代替浏览器及业务验收。

## 回退

先恢复原访问入口。按启用时的 Compose 参数仅停止并移除 `hosted-workspace-edge`，再用原 Compose 文件列表重建 frontend，撤掉额外端口。保留业务数据、应用和原鉴权设置。确认原入口不再返回端口配置，刷新网页端验证新标签页打开。

```bash
docker compose -f docker-compose.yml -f compose.hosted-workspace.yml --profile app-runtime rm -s -f hosted-workspace-edge
docker compose -f docker-compose.yml --profile app-runtime up -d --no-deps frontend
```
