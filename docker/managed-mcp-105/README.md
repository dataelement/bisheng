# 105 托管 MCP HTTPS 联调配置

## 一、结论与范围

本目录是独立、默认不加载的部署模板，用于 105 的模拟 IAM 和合成测试凭据。原普通网关、MCP OAuth 网关和 IAM HTTP 入口保持原样。新网关只监听宿主机回环地址，要求测试客户端证书，两个托管认证开关保持关闭。不得直接用于客户真实 IAM、生产凭据或 ACG 接入。本目录不自动改造防火墙、Docker 网络、数据库或客户配置，也不随默认 Compose 或 CI 自动部署。

```mermaid
flowchart LR
    C[105 受控测试客户端] -->|mTLS 18444| G[独立测试网关]
    G -->|mTLS 18443| P[后端网络命名空间 TLS 代理]
    P -->|仅同命名空间回环 7860| B[105 后端]
    B -->|HTTPS 回环 19102| U[后端命名空间 UserInfo TLS 代理]
    U -->|回环 9102| R[现有转发容器]
    R --> D[模拟 IAM]
```

上图是 105 的实际拓扑：模拟 IAM 在另一 Docker 网络，已有转发容器把后端回环 9102 转到它，所以 UserInfo TLS 在后端命名空间内终结，不改任何现有容器网络。`compose.tls.yml` 另带 IAM 命名空间版本的 `iam-tls`，供模拟 IAM 与后端同网络的拓扑使用，105 不启动它。

后端、IAM 代理与各自目标容器共享网络命名空间，TLS 解密后的请求不经过跨容器网络，而是走本地回环。这是合成凭据联调方案，不替代真实环境的端到端 TLS 设计。Backend TLS 代理只开放 MCP POST，模拟 IAM TLS 代理只开放 UserInfo GET，其他路径拒绝。网关至后端采用客户端证书校验；模拟 IAM 代理使用源地址白名单，禁止信任转发来源头。

## 二、配置清单

| 文件 | 用途 |
| --- | --- |
| [compose.tls.yml](compose.tls.yml) | 两个 TLS 代理。共享目标容器网络命名空间，不增加宿主端口映射；不自动重启，限制资源 |
| [backend-tls.conf](backend-tls.conf)、[iam-tls.conf](iam-tls.conf) | TLS、固定路径、低频限流、禁用访问日志及缓存 |
| [compose.gateway.yml](compose.gateway.yml)、[gateway-closed.yml](gateway-closed.yml) | 新建独立的回环测试网关，双向 TLS、独立 Redis 实例及网关数据库，默认关闭托管认证 |
| [compose.dependencies.yml](compose.dependencies.yml)、[gateway-base.example.yml](gateway-base.example.yml)、[mysql-init.sql](mysql-init.sql) | 105 独立依赖补充清单：仅测试网络、空 MySQL 网关库、最小基础配置和内存上限，不加载客户集成 |
| [compose.userinfo-tls.yml](compose.userinfo-tls.yml)、[userinfo-tls.conf](userinfo-tls.conf) | 105 拓扑的 UserInfo 回环 TLS 代理，只监听后端命名空间回环，不改任何现有容器网络，不发布端口 |
| [backend-enable.override.yml](backend-enable.override.yml) | 启用时把受保护的后端配置副本挂到后端，不编辑共享配置文件 |
| [compose.gateway-enable.yml](compose.gateway-enable.yml)、[gateway-managed.yml](gateway-managed.yml) | 独立网关的托管开关增量，关闭清单保持挂载 |
| [backend-trust.override.yml](backend-trust.override.yml)、[backend-closed.fragment.yml](backend-closed.fragment.yml) | 主 Compose 信任包挂载及后端关闭配置，不切换原 UserInfo。必须合并到现有配置，不能覆盖完整配置 |
| [backend-userinfo-cutover.example.yml](backend-userinfo-cutover.example.yml) | 单独审批的模拟 IAM HTTPS 地址切换示例，仍保持新开关关闭。不得在准备阶段直接使用 |
| [ordinary-gateway-strip.fragment.yml](ordinary-gateway-strip.fragment.yml)、[ordinary-nginx-strip.fragment.conf](ordinary-nginx-strip.fragment.conf) | 普通接入路径去掉托管头的增量模板，不应用于新测试入口 |
| [compose.ordinary-strip.yml](compose.ordinary-strip.yml)、[compose.frontend-strip.override.yml](compose.frontend-strip.override.yml) | 105 旧入口去头增量：普通网关以附加配置位置加载片段，前端以受保护副本覆盖 `default.conf`，都不编辑共享配置 |
| [iam-allow.example.conf](iam-allow.example.conf) | 默认拒绝的白名单文件示例，不含环境 IP |
| [preflight.py](preflight.py)、[test_preflight.py](test_preflight.py) | 运行前检查必填项、镜像摘要、DNS 名及精确地址白名单，不输出实际值，也不修改主机 |

### 1. 运行时输入

运维在仓库外管理运行变量和密钥，以获批的实际值填充下表。不得把运行文件或私钥提交；禁止输出展开后的配置（包含网关启动密钥）。网关及 Redis 必须按 `@sha256:` 锁定；离线导入的两个官方依赖可使用本节明确核准的内容 ID，先核对来源和导入后的 `docker image inspect`。Compose 使用 `pull_policy: never`。

| 变量 | 约束 |
| --- | --- |
| `MCP_TLS_PROXY_IMAGE` | 已核准且本机已存在的 Nginx 镜像摘要，使用非特权 UID/GID 101 运行 |
| `MCP_GATEWAY_IMAGE` | 已核准的托管 MCP 网关测试镜像摘要 |
| `MCP_BACKEND_CONTAINER`、`MCP_IAM_CONTAINER` | 当前后端及现有模拟 IAM 的精确容器名；后者不得指向真实 IAM |
| `MCP_BACKEND_NETWORK` | 已授权的后端私有网络。新网关连接该网络及独立内部依赖网络，Redis 和 MySQL 不加入原网络 |
| `MCP_BACKEND_TLS_HOST` | 后端私有 DNS 名，不能包含协议、路径、IP 或端口，证书 SAN 与该名称相符；配置固定使用 HTTPS 18443 |
| `MCP_TEST_REDIS_HOST`、`MCP_TEST_REDIS_PORT`、`MCP_TEST_REDIS_PASSWORD` | 独立的测试 Redis 实例及其受控访问凭据，不得复用现有实例的其他逻辑库（Redis 发布订阅不按逻辑库隔离） |
| `MCP_TEST_DATASOURCE_URL`、`MCP_TEST_DATASOURCE_USERNAME`、`MCP_TEST_DATASOURCE_PASSWORD` | 网关自身独立的测试数据库及最小权限用户；不用现有业务数据库账号 |
| `MCP_GATEWAY_BASE_CONFIG` | 受控位置的现有专用网关配置副本，非仓库内示例；从中移除真实企业 OAuth、同步及其他无关的集成配置，确认连接实际测试 Redis 和服务 |
| `MCP_BACKEND_PROXY_PKI`、`MCP_IAM_PROXY_PKI`、`MCP_GATEWAY_PKI` | 受控证书目录的绝对路径，文件清单见下文 |
| `MCP_IAM_ALLOW_FILE` | 受控 Nginx 片段，仅包含精确的后端测试源地址 `allow <地址>;`，禁止 `allow all`、网段放宽或其他指令 |
| `MCP_BACKEND_CA_BUNDLE` | 保留原有受信根、附加本次模拟 IAM 根证书的完整 PEM 信任包 |
| `MCP_SERVER_STORE_PASSWORD`、`MCP_TEST_CLIENT_TRUST_PASSWORD`、`MCP_BACKEND_CLIENT_STORE_PASSWORD` | 由受控秘密管理注入，不放在 `.env` 样例、命令参数或日志中，私钥密码与各自 PKCS12 口令一致 |
| `MCP_TEST_PAT_ENCRYPTION_KEY` | 仅专用网关使用的独立 32 字节 Base64 密钥，由秘密管理生成；不复用原网关密钥 |

预检脚本已绑定本目录的 105 依赖包：除上表外，还必须提供 `compose.dependencies.yml` 和 `backend-enable.override.yml` 需要的 `MCP_TEST_REDIS_IMAGE`、`MCP_TEST_MYSQL_IMAGE`、`MCP_TEST_REDIS_CONFIG`、`MCP_TEST_MYSQL_USER_FILE`、`MCP_TEST_MYSQL_ROOT_FILE`、`MCP_TEST_GATEWAY_LICENSE`、`MCP_BACKEND_TEST_CONFIG`、`MCP_BACKEND_CONFIG_TARGET`，实际值见下一节。不使用这两个清单的部署也要提供等价输入，否则预检不通过。预检还会核对：两个数据库秘密文件非空、互不相同、不含回车或首尾空白，用户秘密与 `MCP_TEST_DATASOURCE_PASSWORD` 逐字节一致；Redis 配置监听非回环地址且 `requirepass` 与 `MCP_TEST_REDIS_PASSWORD` 一致；后端副本里 `open_api.qwenwork_sso.mcp_enabled` 为 true 且 `userinfo_url` 等于 `https://127.0.0.1:19102/auth/oauth2/userinfo`（有 PyYAML 时按路径解析，没有时退回文本匹配）；两个去头变量若设置则必须是存在的绝对路径。

`MCP_GATEWAY_BASE_CONFIG` 必须按实际网关启动契约和其余依赖核对，清除 Redis URL、集群、哨兵等可能覆盖新地址的配置及旧的数据源、同步和真实业务集成。网关包含发布订阅监听器、定时任务和其他控制器；仅设置 Redis 逻辑库编号或 `enable_sync=false` 不足以证明隔离。实际运行前须确认仅能访问专用测试依赖、不能操作现有业务数据，不向测试客户端开放其他管理操作。模板不是完整业务配置，也不是仅注册 `/mcp` 的网关。新测试网关不验证原 OAuth 登录流程，原连接器仍访问原实例。

### 2. 105 实际独立依赖参数

经 105 核对，后端已更新且可用内存约 2.4 GiB，原 Redis 和业务数据库不复用。目标网关使用已缓存的 `v1.5.9-cofco-105-test-r1` AMD64 镜像摘要 `sha256:6ccd9d5236ad5d28e96cafcf53aa7b48ce65c131483ba13531875b4cc9b43e70`。在 `compose.gateway.yml` 后追加 `compose.dependencies.yml`，依赖仅加入项目独立的 `internal` 网络，不发布端口；网关额外连接原 `bisheng-dm_default` 访问后端 TLS。固定网关、MySQL、Redis 内存上限分别为 832、512、64 MiB（另计每个 TLS 代理 64 MiB）。启动前至少留 2 GiB 可用内存，禁止为本项目停止无关服务；逐项启动并观察健康、内存，失败时只停止本项目。

| 输入 | 105 配置值或生成方式 |
| --- | --- |
| `MCP_BACKEND_CONTAINER`、`MCP_BACKEND_TLS_HOST` | `bisheng-backend-dm`，证书 SAN 匹配此容器 DNS 名 |
| `MCP_IAM_CONTAINER`、`MCP_BACKEND_NETWORK` | `iam-demo-105`（只用于核对模拟 IAM 身份，不连接其网络）、`bisheng-dm_default`；UserInfo TLS 在后端命名空间回环提供，见第四节 |
| `MCP_TEST_REDIS_IMAGE` | `cr.dataelem.com/redis@sha256:f3be7cc42282295cdd2ccaafd10e6f315df4d3ce6f27f6d00946b394395966f1`（105 已缓存镜像的仓库与固定摘要，禁止可变标签） |
| `MCP_TEST_MYSQL_IMAGE` | `sha256:6cd09145362dfe6831b14545de3d5fd6cc75c37cfd6ef8561429c1fc73518b39`，本地已缓存的官方 `mysql:8.0` AMD64 离线内容 ID |
| `MCP_TLS_PROXY_IMAGE` | `sha256:f603a61590af41c726dca7900c169a4c4768f834e540170da73e295f6726ba9b`，本地已缓存的官方 Nginx AMD64 离线内容 ID，仍执行非特权运行 |
| `MCP_TEST_REDIS_HOST`、`MCP_TEST_REDIS_PORT` | `test-redis`、6379 |
| `MCP_TEST_DATASOURCE_URL`、`MCP_TEST_DATASOURCE_USERNAME` | `jdbc:mysql://test-mysql:3306/damox?sslMode=REQUIRED`、`managed_test`；独立项目内部网络，数据库空库初始化与权限限定在 `damox` |
| `MCP_TEST_REDIS_CONFIG`、`MCP_TEST_MYSQL_USER_FILE`、`MCP_TEST_MYSQL_ROOT_FILE` | 受控绝对路径，单独随机密码。Redis 配置写 `bind 0.0.0.0 -::0`（默认只监听回环，网关从另一容器连不上）、`requirepass`、`protected-mode yes`、`save ""`、`maxmemory 16mb`，文件属主设为 Redis 运行用户（UID/GID 999）。数据库使用两个不同的秘密文件，内容为不含回车和首尾空白的单行，root 可读即可，用户密码与网关变量逐字节一致 |
| `MCP_GATEWAY_BASE_CONFIG`、`MCP_TEST_GATEWAY_LICENSE` | 由 `gateway-base.example.yml` 生成保护副本，只注入既有测试网关有效许可，不复制其他配置、密钥或数据 |
| `MCP_BACKEND_TEST_CONFIG`、`MCP_BACKEND_CONFIG_TARGET` | 后端启用副本（只改第四节所述两个键）及容器内配置路径 `/app/bisheng/config.yaml`。该路径必须与后端现有挂载目标完全一致：Compose 按挂载目标去重，写成别的值要么不生效，要么顶掉数据目录等已有挂载 |
| `MCP_ORDINARY_GATEWAY_STRIP_FRAGMENT`、`MCP_FRONTEND_STRIP_CONF` | 旧入口去头用的受保护文件：网关片段副本和只多一行的 nginx `default.conf` 副本，见第四节 |

105 直接访问 Docker Hub 的镜像摘要查询超时，离线包应由可信本机已有的官方镜像生成（原仓库摘要分别为 `mysql@sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b`、`nginx@sha256:6a3df739b6312289e87d70947d900669c1b3087474ece5814b9c01bbf2e6dde3`）。使用 `docker image save`，在本机读取归档 manifest 和配置内容 SHA-256，传输后校验归档 SHA-256，在 105 加载后再次核对两个配置内容 ID、AMD64 架构及镜像对应的来源；若 Docker 实际的 ID 不一致则停止。不要打标伪造 RepoDigest。预检只对上述核准的 Nginx 与 MySQL 两个离线内容 ID 例外，网关和 Redis 仍要求仓库摘要。新项目启动前确认无同名非本项目容器、网络或卷；先按关闭状态启动后端 TLS 代理、独立网关及依赖，托管开关保持关闭。启用只按第四节执行，其余安全条件不因本节豁免。真实千问 ACG 需要可达的受信地址和同一身份源，本窗口的回环 mTLS 入口不能由 ACG 访问，也不使用客户真实凭据。回滚为停止本项目的独立 Compose 项目并恢复后端原配置，保留测试数据卷供核查，不移除现有任何资源。MySQL 数据卷跨重启保留，秘密文件只在首次初始化时生效；更换秘密文件必须同时删除本项目的 `mysql-data` 卷或执行 `ALTER USER`，否则预检通过但网关认证失败。

### 3. 证书与信任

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

### 4. 105 实际启用、验证与回滚

本节只适用于 105 的模拟身份测试窗口，写明服务器上要出现的实际值；其余部署仍按上面各节执行。运行目录为 `/opt/server/managed-mcp-105/`：`repo/` 存放本目录文件，`runtime/`（权限 0700）存放变量、证书、秘密和配置副本。启用和回滚各要重建一次共享后端，105 现有的 v1 换票和旧 OAuth 会中断约一分钟；去头还要各重建一次普通网关 8087 和前端 3001，同样会短暂中断现有访问。全部必须在维护窗口内执行。

**旧入口先验证再启用。** 后端默认关闭时，带托管头的请求到达后端会得到 403/26060，被旧入口丢弃则得到 401/26001。启用前分别向普通网关 8087、前端 3001、旧专用网关 18088 的 MCP 路径发送一个无效合成托管头：任何入口得到 26060，说明它会把该头转给后端，必须先按下面三项去掉，并逐个复测到“带与不带该头都是 401”。直接访问后端 7860 的宿主映射无法在不影响现有调用的前提下关闭；本窗口只使用模拟 IAM 签发的合成测试凭据，测试结束即恢复关闭状态。

105 实测三个旧入口都会转交该头（带合成头 403/26060，不带 401），所以三项都要做。

**两项 Compose 重建的共同规则。** 这两步在共享项目里重建单个服务，做错会连带重建共享后端。105 上已经发生过一次：用前端容器的文件链执行 `up -d frontend` 且未加 `--no-deps`，共享后端被按旧镜像重建，经 3001 的请求返回 500；按后端自己的文件链 `up -d --no-deps backend` 恢复后复测正常。

1. 文件链取自**被重建容器自己**的 `com.docker.compose.project.config_files` 标签，不能用同项目另一个容器的链。同一项目里各容器的链可以不同：105 的前端链缺 12 月 23 日的 rollback 与 registry 增量，用它解析出的后端镜像是旧摘要。
2. 一律加 `--no-deps`，只重建目标服务。不加时 Compose 会按给定文件链重建配置有变化的依赖，把共享后端换成旧镜像。
3. 主项目 `bisheng-dm` 的目录里有 `.env`（`BISHENG_IMAGE_TAG`），命令必须同时带 `--env-file .env --env-file /opt/server/managed-mcp-105/runtime/managed.env`；只带后者会让镜像标签解析成空。`dm-gateway` 没有 `.env`。
4. 执行前先 `config` 核对目标服务解析出的镜像与运行中容器一致，再 `up -d --no-deps <服务>`。

1. 普通网关 8087（Compose 项目 `dm-gateway`，服务 `gateway`）。先确认原配置、容器环境变量和其他附加配置位置里都没有 `default-filters`：Spring 对列表按下标绑定，附加配置只覆盖下标 0，已有列表会被静默顶掉一项，有列表时要把 `RemoveRequestHeader` 合并进原列表而不是用附加位置。105 已核对 `application.yml`、容器环境和 `SPRING_CONFIG_ADDITIONAL_LOCATION` 都没有。把 `compose.ordinary-strip.yml` 复制为 `/opt/server/dm/bisheng-gateway/docker/managed-strip-20261223.override.yml`；文件链和项目名以 `docker inspect` 的 `com.docker.compose.project.config_files` 与 `com.docker.compose.project` 标签为准，先 `docker compose --env-file /opt/server/managed-mcp-105/runtime/managed.env -f <原文件链> -f managed-strip-20261223.override.yml config` 与运行中容器比对，再 `up -d --no-deps gateway`。片段路径不带 `optional:`，缺失时重建直接失败。
2. 前端 3001（Compose 项目 `bisheng-dm`，服务 `frontend`）。把 `nginx/conf.d/default.conf` 复制为受保护副本，只在 `location ~ ^(/workspace)?/api(/|$)` 块内加一行 `proxy_set_header X-Qwenwork-SSO-Token "";`，`diff` 只允许这一行差异；105 已核对该块内没有子 location 自己定义 `proxy_set_header`。把 `compose.frontend-strip.override.yml` 复制为 `/opt/server/dm/bisheng-dm/docker/managed-strip-20261223.override.yml`，在 `/opt/server/dm/bisheng-dm/docker` 只重建 `frontend`：`docker compose --env-file .env --env-file /opt/server/managed-mcp-105/runtime/managed.env -f <frontend 自己的原完整文件链> -f managed-strip-20261223.override.yml up -d --no-deps frontend`。
3. 旧专用网关 18088（`mcp-oauth-prefix-test`，`docker run` 手工启动：`-p 18088:8080`、`-e TZ=Asia/Shanghai`、`-e "JAVA_OPTS=-Xms64m -Xmx384m"`、只读挂载 `application.yml`）。`JAVA_OPTS` 的值里有空格，必须整体加引号，否则 Docker 把 `-Xmx384m` 当成自己的选项而启动失败。它不能热加环境变量，只能重建；105 已核对它的 `application.yml` 和环境变量同样没有 `default-filters`。先 `docker update --restart=no`、`docker stop` 并改名为 `mcp-oauth-prefix-test.bak-20261223`，再以相同参数加 `-e SPRING_CONFIG_ADDITIONAL_LOCATION=file:/managed/ordinary-gateway-strip.yml` 和片段只读挂载启动同名新容器。旧容器保留不删；回滚时停新容器、把旧容器改回原名并启动。

前两项的变量是 `MCP_ORDINARY_GATEWAY_STRIP_FRAGMENT`（片段副本的绝对路径）和 `MCP_FRONTEND_STRIP_CONF`（nginx 副本的绝对路径），都写在运行变量文件里。窗口结束后若撤掉去头增量，在变更记录里注明；长期保留时，将来有人给普通网关加 `default-filters` 会被片段按下标覆盖。

**UserInfo 回环 TLS。** 105 的模拟 IAM 在另一 Docker 网络，现有转发容器已把后端回环 9102 转到它。启用时在 `compose.tls.yml` 后追加 `compose.userinfo-tls.yml`，只启动 `backend-tls` 与 `userinfo-tls`，不启动 `iam-tls`，不连接或修改任何现有容器的网络，不发布宿主端口。`userinfo-tls` 只监听后端命名空间的 127.0.0.1:19102，白名单文件只含 `allow 127.0.0.1;`，转发时把 `Host` 固定为 `127.0.0.1:9102`，与后端现在直连时发出的请求完全一致。TLS 解密后经现有转发容器到模拟 IAM 仍是 HTTP，只用于合成凭据。

**v1 速率闸门。** 代理限流按来源地址计，后端命名空间里只有 127.0.0.1，所以 v1 换票和托管 MCP 共用每秒 5 次、突发 5 次的一个桶；超限返回 429，后端按 SSO 不可用处理。启用前实测当前 v1 对 UserInfo 的请求速率低于每秒 5 次，并在窗口内盯住 429；不满足就先停用。测法：取高峰时段的一分钟，在模拟 IAM 或转发容器的访问记录里数 `/auth/oauth2/userinfo` 的请求数。

**后端配置值。** 不编辑共享配置文件。复制现有后端配置为受保护副本，仅把 `open_api.qwenwork_sso` 下的两个键改为 `userinfo_url: https://127.0.0.1:19102/auth/oauth2/userinfo`、`mcp_enabled: true`；其余键（含 `enabled`、`user_id_field`、`user_source`、`allow_session` 和租户策略）逐字不变。副本与原文件用 YAML 解析后比对，只允许这两个键不同。`backend-enable.override.yml` 把副本挂到后端原有的容器内配置路径 `/app/bisheng/config.yaml`（`MCP_BACKEND_CONFIG_TARGET`），与 `backend-trust.override.yml` 一起追加到**后端自己**的完整原文件链，只重建 `backend`：`docker compose --env-file .env --env-file /opt/server/managed-mcp-105/runtime/managed.env -f <后端自己的原完整文件链> -f backend-trust.override.yml -f backend-enable.override.yml up -d --no-deps backend`。重建前停止两个 TLS 代理和原转发容器。重建后，原转发容器 `qwenwork-userinfo-relay`（`network_mode: service:backend`）还指向旧后端的网络命名空间，必须用它自己的文件链重建：`docker compose --env-file .env -f <转发容器自己的原完整文件链> up -d --no-deps --force-recreate qwenwork-userinfo-relay`。再以新命名空间启动两个代理：`docker compose --env-file /opt/server/managed-mcp-105/runtime/managed.env -f compose.tls.yml -f compose.userinfo-tls.yml up -d backend-tls userinfo-tls`。证书须含 `IP:127.0.0.1` SAN，`MCP_BACKEND_CA_BUNDLE` 保留后端原有受信根并追加本次服务端 CA。

**网关开关。** 追加 `compose.gateway-enable.yml` 并只重建 `test-gateway`，`gateway-closed.yml` 保持挂载，`gateway-managed.yml` 只把 `managed-sso-enabled` 置为 true。必须带齐三个文件，漏掉 `compose.dependencies.yml` 会让网关丢掉内部依赖网络和许可变量：`docker compose --env-file <运行变量文件> -f compose.gateway.yml -f compose.dependencies.yml -f compose.gateway-enable.yml up -d test-gateway`。

**按顺序验证，每步失败即停止并回滚。**

1. 关闭状态：无客户端证书握手失败；带证书但无托管头返回 401；带合成托管头返回 401；后端直连仍 403/26060；v1 换票与旧 OAuth 发现正常。
2. 去头后：8087、3001、18088 带与不带合成托管头都是 401；v1 换票与旧 OAuth 仍正常。
3. 启用后：v1 `grant=session` 仍返回业务码 200；经网关 mTLS 用两名模拟员工的合成凭据完成 initialize、tools/list、`seedmind_knowledge_list`，工具名带 `seedmind_` 前缀且不含写工具；强制调用写工具返回 PERMISSION_DENIED，对外名 `seedmind_knowledge_folder_create` 与毕昇原名 `bisheng_knowledge_folder_create` 各试一次（网关对两种名字都放行，权限由后端判定）；工具名写错（如 `seedmind_bisheng_knowledge_folder_create`）会得到 -32602 Unknown tool，那是名字映射的结果，不是权限结论；无效凭据 401；同时带 Authorization 或代办头 401；网关、代理和应用日志中检索不到凭据原文。
4. 记录实际镜像、容器、配置副本路径、证书有效期、内存和上述结果，不记录私钥、请求头或员工资料。

**回滚顺序。** 停止独立网关项目并移除启用清单；按原文件链去掉两份后端 override 重建 `backend`，恢复转发容器与关闭状态的 TLS 代理；确认后端直连托管头重新返回 403/26060、v1 与旧 OAuth 正常。旧入口的去头增量可以保留，也可以按上面三项的反向操作撤掉。只停止本项目的容器，不删除现有资源；测试数据卷保留供核查。

## 四、回滚

先停用新测试网关并关闭两端托管开关，确认现有通道可用。若需恢复 IAM，先恢复原 UserInfo 配置和旧回环服务，再从主 Compose 列表移除本次附加的信任包文件引用，按原配置重建指定服务。只停止独立的 `managed-mcp-105-gateway` 和 `managed-mcp-105-tls` 项目，不对主项目执行停止或删除命令（第四节所述的 `backend` 重建除外），不带卷清理，不调整原权限或数据。普通入口网络/过滤策略的撤回应按审批的反向配置执行，保留必要的防护。最后复测原 OAuth、v1 换票、后台任务及新凭据拒绝。

本配置包仅针对 105 模拟联调，生产代码、数据结构和默认部署不变。验证记录见 [PROJECTWIKI](../../PROJECTWIKI.md) 和 [CHANGELOG](../../CHANGELOG.md)。
