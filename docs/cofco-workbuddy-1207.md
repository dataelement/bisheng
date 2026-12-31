# 中粮 1207 WorkBuddy 双入口部署

以下示例用于 seedmindtest。先备份 Helm Chart、values.yaml 和当前镜像版本。网页和套件分别启用，使用同一测试应用。生产环境先核实企业、应用、签发方、企微目录映射与毕昇租户，禁止照搬测试参数。

## 1. 替换临时配置

- 测试环境使用后端 `v3.0.0-beta1-120704-arm64` 和网关 `v1.5.10-cofco-arm64`。API、Worker、Beat 保持同一后端版本。使用现场标准迁移流程。
- 从 values.yaml 移除 wbMcpCheck、临时 Nginx 诊断脚本、WB_DIAG 和凭据改写。撤掉临时 wb-mcp-check ConfigMap 模板、后端 wb-code 和 wb-key 挂载、前端 diag.js 挂载。保留精确路径 /mcp/workbuddy 到网关的代理，原样转发请求头和请求体，关闭响应缓冲。不要把 /api/v2/mcp/workbuddy 直接暴露到外网。
- 保留网关网页免登的 Secret 引用。把下列内容合并到 values.yaml 内对应配置段，保留其他 MCP、千问和租户配置。

## 2. 毕昇 API

在后端 config.yaml 中配置以下字段。删除旧 employee_bindings。tenant_id 是毕昇内部租户，enterprise_id 是腾讯企业 ID。

```yaml
open_mcp:
  workbuddy:
    enabled: true
    provider: captialpoc
    enterprise_id: "1487262515720103140"
    client_id: "cb_nXkFJH9wQjaHA3h2wkLO"
    tenant_id: 1
    upload_origin: https://seedmindtest.cofco.com
    write_enabled: false
```

将下面一项合入 backend-api 容器的 env 数组。若模板没有透传 API 环境变量，在模板中从 values.yaml 读取该引用。仅 API 需要该密钥。环境变量优先于旧 client_secret 配置，自动去掉首尾空白。

```yaml
- name: WORKBUDDY_MCP_CLIENT_SECRET
  valueFrom:
    secretKeyRef:
      name: workbuddy-cb-test
      key: WORKBUDDY_CLIENTSECRET
```

captialpoc 使用固定地址 https://captialpoc.copilot.qq.com/eid/gw/oauth2/authz/oidc/v2/{enterprise_id} 下的 POST /introspect 和 GET /userinfo，要求验票结果 client_id 为 codebuddy，唯一 aud 为自建应用 ID。默认 tencent 保留腾讯公共端点，验票结果 client_id 必须匹配自建应用。两种模式均核对企业、员工、有效期和签发方。write_enabled 默认关闭。开启后写入仍受租户策略和资源权限约束。

## 3. 网关和腾讯后台

合入 gatewayAppConf。

```yaml
bisheng:
  workbuddy-mcp:
    enabled: true
    backend-origin: http://backend-api.bisheng.svc.cluster.local:7860
```

仅上述固定集群服务地址允许 HTTP，内部链路会携带员工令牌。对外只用 HTTPS。保留网关已有 workbuddy-cb-test Secret 中的网页 issuer、token、jwks、userinfo、target、客户端 ID 和密钥。网页按应用回调的 iss 和 ID Token 验签，与套件各自配置。保留 WORKBUDDY_ENABLED=true、WORKBUDDY_SOURCE=wecom、WORKBUDDY_TENANTID=1487262515720103140、WORKBUDDY_ALLOWALLWECOM=true，移除 test-users。保留现有网关与毕昇的签名密钥。

- 自建应用免登回调填 https://seedmindtest.cofco.com/api/workbuddy/callback 。菜单选 iframe，目标填 https://seedmindtest.cofco.com/ ，保留末尾斜杠。绑定同一应用并发布。
- 连接器 enterprise_seedmind-workbuddy-sso-test 选自建应用免授权、Streamable HTTP，地址填 https://seedmindtest.cofco.com/mcp/workbuddy 。网关将单个 X-Oneid-Access-Token 转成 Bearer，原有单个 Bearer 也可使用。两者同时出现时拒绝。

## 4. 发布和验收

在测试 Chart 目录执行。镜像须已导入，发布前确认备份可用，API 有启动等待时间。

```bash
helm template bisheng . -n bisheng -f values.yaml --is-upgrade >/dev/null &&
helm upgrade bisheng . -n bisheng -f values.yaml --atomic --timeout 10m
kubectl -n bisheng rollout status deploy/backend-api
kubectl -n bisheng rollout status deploy/gateway
kubectl -n bisheng exec deploy/backend-api -- /app/.venv/bin/python -c 'import httpx; r=httpx.get("http://127.0.0.1:7860/health",trust_env=False); r.raise_for_status(); print(r.status_code)'
```

等健康检查返回 200 后执行以下验收。

1. 无旧会话时点击菜单，确认 iframe 打开且登录为本人。网关日志核对 account、login、cookie 和 check。
2. 测试连接，再让套件列出可访问知识库并检索一条已知测试内容。审计确认 auth_method=workbuddy、操作人和租户正确，列表、检索均成功。无法访问无权限知识库。
3. 未同步、禁用、同一别名有多个启用企微账号均应拒绝。仅有同名本地账号时不得登录或创建账号。确认原千问和普通 MCP 入口可用。

```bash
kubectl -n bisheng logs deploy/gateway --since=10m | grep -Ei 'workbuddy trace=|WorkBuddy MCP request='
kubectl -n bisheng logs deploy/backend-api --since=10m | grep 'WorkBuddy MCP'
```

故障时关闭相应入口，保留脱敏日志。按备份恢复匹配的配置和镜像，避免回退到带限时脚本的诊断版本。更新 Secret 后滚动更新使用它的 API 和网关。
