# 105 托管 MCP HTTPS 联调配置

## 一、结论与范围

本目录是独立、默认不加载的部署模板，用于 105 的模拟 IAM 和合成测试凭据。原普通网关、MCP OAuth 网关和 IAM HTTP 入口保持原样。新网关只监听宿主机回环地址，要求测试客户端证书，两个托管认证开关保持关闭。不得直接用于客户真实 IAM、生产凭据或 ACG 接入。本目录不自动改造防火墙、Docker 网络、数据库或客户配置，也不随默认 Compose 或 CI 自动部署。

```mermaid
flowchart LR
    C[105 受控测试客户端] -->|mTLS 18444| G[独立测试网关]
    G -->|mTLS 18443| P[后端网络命名空间 TLS 代理]
    P -->|仅同命名空间回环 7860| B[105 后端]
    B -->|HTTPS 19102| I[模拟 IAM 网络命名空间 TLS 代理]
    I -->|仅同命名空间回环 9102| D[现有测试 IAM]
```

后端、IAM 代理与各自目标容器共享网络命名空间，TLS 解密后的请求不经过跨容器网络，而是走本地回环。这是合成凭据联调方案，不替代真实环境的端到端 TLS 设计。Backend TLS 代理只开放 MCP POST，模拟 IAM TLS 代理只开放 UserInfo GET，其他路径拒绝。网关至后端采用客户端证书校验；模拟 IAM 代理使用源地址白名单，禁止信任转发来源头。

## 二、配置清单

| 文件 | 用途 |
| --- | --- |
| [compose.tls.yml](compose.tls.yml) | 两个 TLS 代理。共享目标容器网络命名空间，不增加宿主端口映射；不自动重启，限制资源 |
| [backend-tls.conf](backend-tls.conf)、[iam-tls.conf](iam-tls.conf) | TLS、固定路径、低频限流、禁用访问日志及缓存 |
| [compose.gateway.yml](compose.gateway.yml)、[gateway-closed.yml](gateway-closed.yml) | 新建独立的回环测试网关，双向 TLS、独立 Redis 实例及网关数据库，默认关闭托管认证 |
| [backend-trust.override.yml](backend-trust.override.yml)、[backend-closed.fragment.yml](backend-closed.fragment.yml) | 主 Compose 信任包挂载及后端关闭配置，不切换原 UserInfo。必须合并到现有配置，不能覆盖完整配置 |
| [backend-userinfo-cutover.example.yml](backend-userinfo-cutover.example.yml) | 单独审批的模拟 IAM HTTPS 地址切换示例，仍保持新开关关闭。不得在准备阶段直接使用 |
| [ordinary-gateway-strip.fragment.yml](ordinary-gateway-strip.fragment.yml)、[ordinary-nginx-strip.fragment.conf](ordinary-nginx-strip.fragment.conf) | 普通接入路径去掉托管头的增量模板，不应用于新测试入口 |
| [iam-allow.example.conf](iam-allow.example.conf) | 默认拒绝的白名单文件示例，不含环境 IP |
| [preflight.py](preflight.py)、[test_preflight.py](test_preflight.py) | 运行前检查必填项、镜像摘要、DNS 名及精确地址白名单，不输出实际值，也不修改主机 |

### 1. 运行时输入

运维在仓库外管理运行变量和密钥，以获批的实际值填充下表。不得把运行文件或私钥提交；禁止输出展开后的配置（包含网关启动密钥）。镜像必须按 `@sha256:` 锁定，先通过获批渠道拉取并核对版本，Compose 使用 `pull_policy: never`。

| 变量 | 约束 |
| --- | --- |
| `MCP_TLS_PROXY_IMAGE` | 已核准且本机已存在的 Nginx 镜像摘要，使用非特权 UID/GID 101 运行 |
| `MCP_GATEWAY_IMAGE` | 已核准的托管 MCP 网关测试镜像摘要 |
| `MCP_BACKEND_CONTAINER`、`MCP_IAM_CONTAINER` | 当前后端及现有模拟 IAM 的精确容器名；后者不得指向真实 IAM |
| `MCP_BACKEND_NETWORK` | 已授权的后端私有网络。新网关只加入这一网络 |
| `MCP_BACKEND_TLS_HOST` | 后端私有 DNS 名，不能包含协议、路径、IP 或端口，证书 SAN 与该名称相符；配置固定使用 HTTPS 18443 |
| `MCP_TEST_REDIS_HOST`、`MCP_TEST_REDIS_PORT`、`MCP_TEST_REDIS_PASSWORD` | 独立的测试 Redis 实例及其受控访问凭据，不得复用现有实例的其他逻辑库（Redis 发布订阅不按逻辑库隔离） |
| `MCP_TEST_DATASOURCE_URL`、`MCP_TEST_DATASOURCE_USERNAME`、`MCP_TEST_DATASOURCE_PASSWORD` | 网关自身独立的测试数据库及最小权限用户；不用现有业务数据库账号 |
| `MCP_GATEWAY_BASE_CONFIG` | 受控位置的现有专用网关配置副本，非仓库内示例；从中移除真实企业 OAuth、同步及其他无关的集成配置，确认连接实际测试 Redis 和服务 |
| `MCP_BACKEND_PROXY_PKI`、`MCP_IAM_PROXY_PKI`、`MCP_GATEWAY_PKI` | 受控证书目录的绝对路径，文件清单见下文 |
| `MCP_IAM_ALLOW_FILE` | 受控 Nginx 片段，仅包含精确的后端测试源地址 `allow <地址>;`，禁止 `allow all`、网段放宽或其他指令 |
| `MCP_BACKEND_CA_BUNDLE` | 保留原有受信根、附加本次模拟 IAM 根证书的完整 PEM 信任包 |
| `MCP_SERVER_STORE_PASSWORD`、`MCP_TEST_CLIENT_TRUST_PASSWORD`、`MCP_BACKEND_CLIENT_STORE_PASSWORD` | 由受控秘密管理注入，不放在 `.env` 样例、命令参数或日志中，私钥密码与各自 PKCS12 口令一致 |
| `MCP_TEST_PAT_ENCRYPTION_KEY` | 仅专用网关使用的独立 32 字节 Base64 密钥，由秘密管理生成；不复用原网关密钥 |

`MCP_GATEWAY_BASE_CONFIG` 必须按实际网关启动契约和其余依赖核对，清除 Redis URL、集群、哨兵等可能覆盖新地址的配置及旧的数据源、同步和真实业务集成。网关包含发布订阅监听器、定时任务和其他控制器；仅设置 Redis 逻辑库编号或 `enable_sync=false` 不足以证明隔离。实际运行前须确认仅能访问专用测试依赖、不能操作现有业务数据，不向测试客户端开放其他管理操作。模板不是完整业务配置，也不是仅注册 `/mcp` 的网关。新测试网关不验证原 OAuth 登录流程，原连接器仍访问原实例。

### 2. 证书与信任

由运维签发短期测试证书并按如下文件名安装。测试客户端、网关到后端使用相互独立的客户端 CA，避免同一客户端证书跨用途。服务端证书的 SAN 必须匹配实际访问的私有 DNS 或 `localhost`，正确设置 serverAuth/clientAuth 用途。所有目录使用最小读权限，两个 Nginx 代理的证书文件须允许 UID/GID 101 读取，不能为解决权限问题放宽到所有用户或把整个私钥库挂给容器。

| 目录 | 文件 |
| --- | --- |
| 后端 TLS 代理 | `server.crt`（含签发链）、`server.key`、`gateway-client-ca.crt`（只信任本次专用网关客户端 CA） |
| 模拟 IAM TLS 代理 | `server.crt`（含签发链）、`server.key` |
| 独立网关 | `server.p12`（localhost 服务端证书及私钥）、`test-client-trust.p12`（仅含测试客户端 CA）、`backend-ca.crt`、`backend-client.p12`（到后端的客户端证书及私钥） |
| 受控测试客户端 | 网关服务端 CA、仅供该测试使用的客户端证书及私钥，保留在测试运行环境 |

禁止关闭证书验证。网关路由客户端使用 Spring Cloud Gateway 4.1.2 的 `httpclient.ssl` 配置，不改变旧网关。模板不为其他 WebClient 调用配置客户端证书，因此不能用新网关替代旧 OAuth 连接器。后端 HTTPX 使用完整 `SSL_CERT_FILE` 信任包验证模拟 IAM。不得因此替换系统信任或破坏其余 HTTPS 依赖。

## 三、部署闸门与顺序

### 1. 不满足即停止

- [ ] 两仓功能 PR 和本配置 PR 已合并并获准部署；镜像构建与实际跳过其他环境自动部署的结果已核实。
- [ ] 具备获批的维护窗口、经测量足够的可用内存与磁盘；不在 105 上运行压力测试。代理限额不是整个新网关的内存预算，另行评估 JVM、后端重建启动峰值。
- [ ] 留存完整 Compose 文件列表、配置、镜像摘要及两份独立测试项目的回滚方式。保留原专用网关和旧 IAM 回环转发服务。
- [ ] 核实目标容器监听和网络命名空间，18443 和 19102 未被占用，且不会经已有宿主映射暴露。私有 DNS 可达并与证书匹配。代理加入现有目标命名空间后，不需要发布额外宿主端口。模拟 IAM 原在另一网络，需通过已审批的网络配置使后端能访问其 HTTPS 私有别名；不能假定 Docker 默认网络互通，也不能在模板中擅自连接实际网络。
- [ ] 新网关只绑定 `127.0.0.1:18444`，从获批的测试执行位置访问；不对外开放，且运行时实际检查主机回环绑定及 mTLS。模拟 IAM 白名单按后端真实来源 IP 核对，后端重建后复核。
- [ ] 明确旧 HTTP 入口隔离方案：普通网关与前端所有通向后端的代理路由都去掉 `X-Qwenwork-SSO-Token`；网络策略禁止非授权来源直接访问后端 7860，包括宿主映射、容器网络和其他代理。Nginx 的 `proxy_set_header` 在子级重新定义时不继承，必须检查每个实际转发 location；普通网关 `default-filters` 只覆盖其 Gateway 路由，其他转发实现另查。对所有非专用入口实际验证均不能转交该头。

**本包不自动调整以上实际网络策略。** 现有 105 后端存在宿主端口映射、旧网关存在独立网络，禁止直接改端口或安装临时防火墙规则而导致既有调用中断。实际网络、名称解析、证书、准入值和旧入口修改须在配置审批中逐项核对。未完成时只允许关闭状态的组件验收，不开启共享后端的 `mcp_enabled`。

### 2. 关闭状态验收

1. 按原 105 镜像发布流程更新已获批后端镜像，沿用完整 Compose 文件链与 digest，新增认证关闭。验证既有 OAuth、旧换票、后台任务。不要使用此目录的文件单独启动主后端。
2. 检查信任包、私钥及镜像，运行 `python preflight.py` 验证输入形状（该检查不证明实际网络或依赖隔离），不输出展开后的秘密变量；用 Compose 的 `config --quiet` 检查两个独立项目的语法。先分别验证代理的 `nginx -t`。在获批窗口启动两个 TLS 代理，目标容器不得被 Compose 重建。用经授权的安全探测验证 TLS：受信证书成功，不受信证书失败；后端缺客户端证书失败；非 MCP/UserInfo 路径拒绝。初始白名单无匹配时必须拒绝 IAM 调用。
3. 通过完整主 Compose 文件链追加 `backend-trust.override.yml`，只将 `backend-closed.fragment.yml` 合并到现有实际配置。保留原 `userinfo_url`、`enabled`、`allow_session`、`user_id_field=userid`、`user_source=wecom` 及所有租户策略，保持 `mcp_enabled: false`。重建后端前先停止其附属 TLS 代理，重建后检查原回环服务是否仍关联新容器；再以新命名空间重建 TLS 代理并核对 IAM 来源白名单。此阶段不要切换旧换票地址。
4. 核实独立测试 Redis 实例、网关数据库和无真实业务集成的基础配置后，按独立 `compose.gateway.yml` 启动新测试网关，明确与旧网关的容器、端口、依赖及证书分离。`managed-sso-enabled: false`。校验 TLS 及缺证书拒绝，旧 OAuth 连接器保持正常，新托管请求不能成功。此时后台日志、代理日志及监控均不得采集凭据。
5. 在变更记录中记录实际镜像摘要、项目、容器标识、配置版本、测试证书有效期、资源观测及已完成的检查；不记录私钥、认证头或员工身份资料。

### 3. 启用闸门与测试

完成上一节、验证旧入口隔离，并确认测试 IAM 只签发经批准的合成账号凭据（不得匹配真实员工或其他租户），方可单独审批 UserInfo 地址切换。此时使用 `backend-userinfo-cutover.example.yml` 的增量，填写已核实的 IAM 私有 DNS，保持 `mcp_enabled: false`。切换会同时影响旧 v1 换票，两者共用 IAM 限流资源；必须验证原 PAT、会话、TLS 信任、代理环境以及合成 IAM 响应契约。如果旧通道不能承受地址切换与共享限流，不执行切换，需要独立托管 UserInfo 配置或独立测试后端的另行方案。

上述切换与回归通过后，经批准逐步打开后端 `mcp_enabled`，再打开测试网关 `managed-sso-enabled`。不在模板中预设为打开。只用测试 IAM 签发的合成测试账号凭据，不用客户真实 SSO，不在 shell 参数或日志里写值。先验证已知两名测试员工的知识库权限和审计主体，再核对过期、无凭据、写工具拒绝、跨租户与限流。经批准的每秒 5 请求是代理的初始上限，不代表实测容量或 SLA。真实 ACG 出口、证书及身份源不在本次本地入口范围内，应单独验收。

## 四、回滚

先停用新测试网关并关闭两端托管开关，确认现有通道可用。若需恢复 IAM，先恢复原 UserInfo 配置和旧回环服务，再从主 Compose 列表移除本次附加的信任包文件引用，按原配置重建指定服务。只停止独立的 `managed-mcp-105-gateway` 和 `managed-mcp-105-tls` 项目，不对主项目执行停止或删除命令，不带卷清理，不调整原权限或数据。普通入口网络/过滤策略的撤回应按审批的反向配置执行，保留必要的防护。最后复测原 OAuth、v1 换票、后台任务及新凭据拒绝。

本配置包仅针对 105 模拟联调，生产代码、数据结构和默认部署不变。验证记录见 [PROJECTWIKI](../../PROJECTWIKI.md) 和 [CHANGELOG](../../CHANGELOG.md)。
