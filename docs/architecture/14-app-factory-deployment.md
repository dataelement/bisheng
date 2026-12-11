# 应用工场部署与配置

> 3.2.0-beta1 采用可信开发者与应用发布审批边界，标准启动流程自动初始化内置环境，默认不安装/消费 Docker 宿主隔离工具及证明。本文原宿主证明部署步骤是旧合同；升级与新标准行为见 features/v3.2.0-beta1/003-vibe-deployment/。

> F086 protocol v2 安装说明见 [runtime-manager/OPERATIONS.md](../../src/runtime-manager/OPERATIONS.md)。下文原协议1、本地策略和 manager 直连存储的配置属于升级输入，不能直接作为 v2 安装配置；最终验收状态以 [F086 validation](../../features/v3.0.0/086-vibe-runtime-delivery/validation.json) 为准。

> 面向运维 / 实施。**这一层默认不安装**——不装它，平台其余部分与 v2.x 完全一致。
> 本文覆盖"从零把它装起来"的全过程：装什么、配什么、怎么验、装错了什么症状。
>
> 平台整体部署（MySQL / Redis / Milvus / ES / MinIO / 后端 / 前端）见
> [`08-deployment.md`](08-deployment.md)，本文只讲**增量**。

## 这一层是什么

「应用工场」让开发者把本地写好的应用（Web 页面、表单、看板、小工具、后端服务）
用命令行一条 `bisheng deploy` 发布到平台上，成为与工作流、助手并列的第三种应用类型
——**托管应用**。发布后它跑在平台管的容器里，用户从 `/apps/{slug}` 访问，
登录态与可见范围由平台统一管，应用自己不做登录。

它由**两个互相独立的开关**控制，两个都默认关闭，任意组合都能正常启动：

| 开关 | config.yaml 键 | 关掉的后果 |
|------|---------------|-----------|
| **开放能力层** | `open_platform.enabled` | 密钥签发表单里没有 `model:invoke` / `identity:read` / `app:manage` 三个能力位，带这些位的请求被拒（错误码 26023）。命令行部署要用 `app:manage`，所以**用 CLI 就必须开** |
| **工场运行时层** | `app_runtime.enabled` | `/apps/{slug}` 渲染"本环境未启用应用工场"引导页；CLI 部署被 16207 明确拒绝（不是超时）；平台其余功能零变化 |

两者不是父子关系：只开 `open_platform` 可以让开发者拿到密钥调开放 API，
但发布不了托管应用；只开 `app_runtime` 时已有的托管应用能跑、能访问，
但没人能用 CLI 发新的。**要跑通完整闭环，两个都要开。**

另有两个只管**管理面 / 功能面**的键，与上面两个开关正交，**默认开**（beta2 自 `75455c572` 起）：

| 键 | 关掉的后果 |
|----|-----------|
| `open_api.management_ui_enabled` | 管理后台「系统管理」里没有「服务账号 / 个人令牌」两个 tab。**关着时没有任何界面能新建服务账号、签发密钥**，CLI 就拿不到第一把 key——除非本部署不对外开放 API，否则不要关 |
| `open_api.pat_enabled` | 员工个人访问令牌整个功能关闭：工作台「设置 → 账号」不出现申请入口，已签发的令牌调用即被拒（部署级开着时，租户级开关仍默认关，要租户管理员另开） |

## 组件与端口

运行时层在平台既有服务之外新增**两个进程**：

| 服务 | 端口 | 职责 | 需要 docker 权限 |
|------|------|------|-----------------|
| **runtime-manager** | 8091 | 编排器。构建镜像、拉起 / 停止 / 重建实例、容量准入、15 秒一轮的自愈对账、提供实例路由与日志 | **是**（唯一被允许访问容器编排面的组件） |
| **app-proxy** | 8090 | 统一入口。解析 `/apps/{slug}` → 向后端问一次访问判定 → 剥掉伪造的身份头 → 注入真实访问者身份 → 反向代理到实例 | 否（刻意不给） |

两个端口**都不对外暴露**：外部流量一律先进 nginx（3001），由 nginx 的
`location /apps/` 转给 app-proxy。三方之间的调用全部经 HMAC 签名，
且**后端自身不持有任何容器编排能力**——它只向 runtime-manager 下发"期望它变成什么样"
的意图，这是本层最重要的安全边界。

```
浏览器 ──► nginx :3001
             ├─ /                → platform 前端
             ├─ /workspace/      → client 前端
             ├─ /api/…           → backend :7860
             └─ /apps/{slug}/…   → app-proxy :8090
                                      │  ① 问判定 ──► backend :7860 （内部授权端点，HMAC）
                                      │  ② 问地址 ──► runtime-manager :8091 （HMAC）
                                      └──► 应用容器（bisheng-apps 网络内，不映射宿主端口）

backend :7860 ──（下发编排意图，HMAC）──► runtime-manager :8091 ──► dockerd
```

托管应用容器接在一个名为 `bisheng-apps` 的 bridge 网络上，**不映射任何宿主端口**
——它们只能被 app-proxy 访问到，这是「不绕过权限直连应用」的物理保证。

## 形态一：docker compose 单机

### 1. 准备数据目录

```bash
mkdir -p /opt/bisheng/app-data && chmod 755 /opt/bisheng/app-data
```

数据目录必须是**本机磁盘**。托管应用的内置数据库用 SQLite（WAL 模式），
放在 NFS / CIFS 等网络存储上会损坏。想换位置就设 `BISHENG_APP_DATA_ROOT`
（compose 用它同时决定卷的宿主侧路径和 `RTM_HOST_DATA_ROOT`，两者不会漂移）。

`bisheng-apps` 网络**由部署方创建，runtime-manager 不会自己建**——一个会偷偷建网的
编排器会把"新机器上第一次发布必挂"这件事藏起来。compose 形态下这个"部署方"就是
`docker-compose.yml`（文件末尾已声明该网络并显式写死 `name: bisheng-apps`），
**不需要手工建**；只有不用 compose 的形态才要自己跑一次：

```bash
docker network create bisheng-apps        # 仅 systemd / 非 compose 形态需要
```

### 2. 生成三个密钥

```bash
export BISHENG_RTM_HMAC_SECRET=$(openssl rand -hex 32)
export BISHENG_APP_PROXY_HMAC_SECRET=$(openssl rand -hex 32)
export BISHENG_APP_OBO_SECRET=$(openssl rand -hex 32)
```

写进部署机的环境文件（compose 的 `.env` 或 systemd 的 `EnvironmentFile`），
**三个必须互不相同**，且 `BISHENG_APP_OBO_SECRET` 必须不同于平台的 `jwt_secret`
（相同时后端会拒绝签发身份令牌并打印告警——共用会让注入应用的临时令牌
能被当平台会话 cookie 用）。

### 3. 改 config.yaml

见下文「配置项详解」。**注意加键与发版的先后顺序**——见下文
「⚠️ 升级顺序（不可颠倒）」，顺序反了后端直接起不来。

### 4. 启动

两个服务挂在 compose 的 `app-runtime` profile 后面，不带 profile 就根本不创建：

```bash
cd docker/

# 平台本体（不含工场运行时层）——一如既往
docker compose up -d

# 追加工场运行时层：**每一条**相关的 compose 命令都要带 --profile
docker compose --profile app-runtime up -d runtime-manager app-proxy
```

漏掉 `--profile` 的症状是 `no such service`，不是静默不启动。

创建之后的日常运维用 `deploy.sh`，它会**自动补 `--profile`**，不用自己记：

```bash
./deploy.sh logs runtime-manager
./deploy.sh restart runtime-manager app-proxy
./deploy.sh exec app-proxy
```

（`deploy.sh` 只有 `logs` / `version` / `exec` / `update` / `restart` 五个命令，
**没有 `start`**——首次创建容器还是得用上面的 `docker compose up -d`。）

⚠️ 这两个服务在 compose 里是 **`build:` 而不是 `image:`**——它们从
`src/runtime-manager/` 与 `src/app-proxy/` 现场构建。所以部署机上必须有这两份源码，
且第一次 `up` 会花几分钟构建；纯拉镜像的离线环境需要先在有网机器上
`docker compose --profile app-runtime build` 再导出镜像。

### 5. 两个进程的环境变量

它们**不读 config.yaml**（独立包，不 import 平台代码），配置全部来自环境变量。
与 `config.yaml` 之间只有一个值要对齐：HMAC 密钥。其余各项**只有环境变量一处来源**，
`config.yaml` 里没有对应项，写了也不生效（后端启动时会就此告警）。对不上的症状见文末「排障对照表」。

**runtime-manager**：

| 环境变量 | 必填 | 对应的 config.yaml 项 | 说明 |
|---------|:---:|----------------------|------|
| `RTM_HOST` / `RTM_PORT` | | | 容器内监听 `0.0.0.0:8091`；宿主 systemd 形态用 `127.0.0.1:8091` |
| `RTM_HMAC_SECRET` | ✅ | `app_runtime.manager_hmac_secret` | 不一致 = 所有编排请求被回 401 |
| `RTM_DATA_ROOT` | ✅ | — | **本进程看到的**数据目录路径 |
| `RTM_HOST_DATA_ROOT` | compose 必填 | — | **宿主 dockerd 看到的**同一个目录。容器化跑时两者不同（容器内 `/app-data`，宿主 `/opt/bisheng/app-data`），不设会让应用数据落到一个没人看的地方且**不报错** |
| `RTM_NETWORK` | | — | 默认 `bisheng-apps` |
| `RTM_RESERVE_MB` / `RTM_OVERCOMMIT_RATIO` / `RTM_BUILD_RESERVE_MB` | | — | 容量准入，见下。**改这里，不是改 config.yaml** |
| `RTM_BUILD_INDEX_URL` | | — | 内网 pip 源（`python3.11` 模板）。不设 = 走镜像内默认源（公网 PyPI） |
| `RTM_BUILD_EXTRA_INDEX_URL` | 用 SDK 时必填 | — | 平台自身的 pip 简单索引 `http://<平台宿主地址>:7860/api/v1/dev-toolkit/simple/`，应用 `requirements.txt` 里的 `bisheng-sdk` 从这里装（第三方依赖仍走上面那个主源）。⚠️ **值必须是构建容器可达的地址**：bridge 网络里 `localhost` 指向容器自己，写成 `localhost` 构建必失败，日志读起来像"平台的 pip 源挂了" |
| `RTM_BUILD_EXTRA_TRUSTED_HOST` | 同上（http 时） | — | 上一行地址的主机部分；明文 http 索引不加它 pip 直接拒绝 |
| ↑ 配这两项时**同时配 `RTM_BUILD_INDEX_URL`** | | | pip 在主源与附加源里**都找**同一个包名、取版本高的那个。主源若是公网 PyPI，外部同名包只要版本更高就会顶掉平台这份。指到内网镜像即可关掉这条路 |
| `RTM_BUILD_NPM_REGISTRY` | | — | 内网 npm 源（`node20` 模板）。不设 = 走镜像内默认源（公网 registry）；`static` 模板不拉任何包 |
| `RTM_DOCKER_HOST` | | — | 留空 = 本机 `/var/run/docker.sock` |
| `RTM_MINIO_ENDPOINT` / `RTM_MINIO_ACCESS_KEY` / `RTM_MINIO_SECRET_KEY` / `RTM_MINIO_SECURE` | | 可与 `minio.*` 同值 | 托管应用**附件存储**（AC-45）。不设 = 句柄仍注入，应用的存储调用答 503，`runtime-status` 的 `attachment_storage` 会指出来 |
| `RTM_STORAGE_BUCKET` | | — | 缺省 `bisheng-apps`，**独立于平台的 `bisheng` 桶**（nginx `location /bisheng/` 会把任意 key 转给 MinIO，附件不能进那个桶）。首次使用自动建桶、不设匿名策略、不挂 nginx location |
| `RTM_STORAGE_MAX_FILE_MB` | | — | 单文件上限，缺省 20；同值注入应用为 `BISHENG_APP_STORAGE_MAX_FILE_MB` |
| `RTM_APP_FACING_BASE_URL` | systemd 必填 | — | **应用容器**访问 runtime-manager 的地址（注入为 `BISHENG_APP_STORAGE_ENDPOINT` 前缀）。compose 下 `http://runtime-manager:8091`；systemd 下写 `bisheng-apps` 网桥网关，见形态二 |

**app-proxy**：

| 环境变量 | 必填 | 对应的 config.yaml 项 |
|---------|:---:|----------------------|
| `APP_PROXY_HOST` / `APP_PROXY_PORT` | ✅ | — |
| `APP_PROXY_BACKEND_BASE` | ✅ | 平台 API 基地址（compose 下 `http://backend:7860`） |
| `APP_PROXY_MANAGER_BASE` | ✅ | `app_runtime.manager_base_url` |
| `APP_PROXY_BACKEND_SECRET` | ✅ | `app_runtime.proxy_hmac_secret` |
| `APP_PROXY_MANAGER_SECRET` | ✅ | `app_runtime.manager_hmac_secret` |
| `APP_PROXY_ENTRY_BASE_URL` | | `app_runtime.entry_base_url` |
| `APP_PROXY_WS_PROXY_ENABLED` | | —（默认 `true`；设 `false` 时允许的 WebSocket 升级以 4501 关闭而不反代） |
| `APP_PROXY_WS_MAX_LIFETIME_SECONDS` | | `app_runtime.ws_max_lifetime_seconds`（**仅兜底**：入口判定里带的后端值优先） |
| `APP_PROXY_WS_LIFETIME_JITTER_SECONDS` / `APP_PROXY_WS_REAUTHORIZE_INTERVAL_SECONDS` | | —（默认 30 / 30：连接寿命抖动上限；长连接周期性重问判定的间隔） |

⚠️ **前六项的默认值全是单机回环便利值**（`127.0.0.1` + 空密钥）。在容器里
`127.0.0.1` 指的是容器自己，空密钥是 fail-closed——进程照样启动、健康检查照样通过、
每一个请求都渲染兜底页。所以它们**必须显式设置**，不能靠默认值。

**两个服务都必须同时接在 `default` 与 `bisheng-apps` 两张网上**（compose 文件里已配好）：

- `default` —— nginx 靠服务名 `app-proxy` 解析上游，backend 靠服务名找 runtime-manager；
- `bisheng-apps` —— app-proxy 拿到的上游是应用容器在该网络上的 bridge IP，跨 bridge
  网络会被 docker 的隔离规则丢包；runtime-manager 的启动探活也是直接 HTTP 访问同一个 IP。

⚠️ compose 里只要给某个 service 写了 `networks:`，它就**不再自动接 default**，
所以两张网都得列上——漏一张的症状分别是"nginx 解析不到 app-proxy"和"应用永远探活不过"。

宿主 systemd 形态下两个进程都在宿主机上，宿主本身可达 bridge 网段，无需额外处理。

## 形态二：systemd（信创 / 无 compose 环境）

> ⚠️ **当前代码不能用这个形态运行。本节只适用于协议 1、且还没有 F054 宿主隔离的旧版本。**
> 当前 runtime-manager 每次查应用路由前都校验宿主隔离证明（`docker_backend.py` 的 `assert_host_isolation`），
> 没有关闭开关。宿主隔离工具要求出站代理是接在应用网络上的容器（配置项 `proxy_container`），
> 并在应用网桥的 INPUT 链上只放行登记过的控制容器、其余全部 DROP。manager 和出站代理以宿主进程运行时，
> 应用访问网关地址上的出站代理（3128）和附件存储（8091）都会被拦。
>
> 2026-10-27 在 114 验证：升级到含 F054 的版本后，所有托管应用显示「应用恢复中」，
> manager 查路由返回 500（`service_identity_not_configured`）。114 已把这一层改为容器形态（协议 v2），
> 存量应用按 [OPERATIONS.md](../../src/runtime-manager/OPERATIONS.md) 的 v2 升级流程迁移。
> 新环境用形态一或 OPERATIONS.md 的 v2 安装；既有 systemd 部署升级前必须先规划 v2 迁移。

两个进程作为宿主机上的独立单元运行，其余与 compose 形态一致：

| 单元 | 监听 | 依赖 | 运行身份 |
|------|------|------|---------|
| `bisheng-runtime-manager.service` | `127.0.0.1:8091` | `After=docker.service` | root 或 docker 组（需访问 docker socket） |
| `bisheng-app-proxy.service` | `127.0.0.1:8090` | `After=bisheng-api.service` | 普通用户即可，**不要**给 docker 权限 |

与 compose 形态的差异只有三点：

1. `RTM_HOST_DATA_ROOT` **不用设**——进程与 dockerd 在同一个文件系统视图里，
   两个路径本来就是同一个。
2. `manager_base_url` / `APP_PROXY_BACKEND_BASE` 用回环地址而不是 service 名。
3. nginx 的 `location /apps/` 里 `proxy_pass` 指向 `127.0.0.1:8090`，
   `resolver` 那行不需要（见下）。

密钥经 `EnvironmentFile` 注入、不落配置文件：

```
/etc/bisheng/runtime-manager.env     # RTM_HMAC_SECRET / RTM_DATA_ROOT / RTM_NETWORK …
/etc/bisheng/app-proxy.env           # APP_PROXY_BACKEND_BASE / …_MANAGER_BASE / 两个 SECRET
```

单元文件模板在 `features/v3.0.0/054-app-domain-runtime/deploy/`
（`bisheng-runtime-manager.service` / `bisheng-app-proxy.service`），真身由各环境的
部署仓维护。装好后把两者加进平台 `bisheng.target` 的 `Wants=` 与部署脚本的服务清单。

两个单元都只监听 `127.0.0.1`：前面永远有 nginx，HMAC 是防篡改不是防暴露，
把编排端口挂到 `0.0.0.0` 等于把编排能力挂到网上。

**附件存储句柄的例外**（AC-45）：托管应用要从容器里回调 runtime-manager 存取附件，
而 `127.0.0.1` 在容器里是容器自己。systemd 形态把 runtime-manager 绑到
`bisheng-apps` 网桥的**网关地址**（宿主本地、外网不可达，仍不是 `0.0.0.0`）：

```bash
GW=$(docker network inspect bisheng-apps -f '{{(index .IPAM.Config 0).Gateway}}')   # 形如 172.18.0.1
# /etc/bisheng/runtime-manager.env
RTM_HOST=$GW
RTM_APP_FACING_BASE_URL=http://$GW:8091
# 同步改 backend config.yaml 的 app_runtime.manager_base_url 与 app-proxy 的 APP_PROXY_MANAGER_BASE
```

⚠️ **`RTM_HOST` 只有在单元的 `ExecStart` 从它取值时才生效。** 老版本的
`bisheng-runtime-manager.service` 把 `--host 127.0.0.1` 写死在 `ExecStart` 里，
EnvironmentFile 里设了也不生效——而**只设 `RTM_APP_FACING_BASE_URL`、没换绑定地址
是比忘记设更常见的半配置**：知道有这个变量的人会先设它。2026-09-16 在 114 上实测：
`attachment_storage` 答 `ok=true`、写着「apps dial http://172.22.0.1:8091」，
而容器里 `curl` 那个地址直接连接被拒。现在两头都修了——单元改成
`--host ${RTM_HOST}`，自检也会在「广播的地址 ≠ 实际绑定」时报 `ok=false`。
升级既有部署时请一并替换单元文件并 `systemctl daemon-reload`。

不这样配的症状：`runtime-status` 的 `attachment_storage` 为 `ok=false`，
应用里的 SDK `storage` 调用连接被拒。

## nginx：`location /apps/`

`docker/nginx/conf.d/default.conf` 已内置。自建 nginx 时照抄，注意三处：

```nginx
location /apps/ {
    # ① compose 形态必须用「变量 + resolver 延迟解析」
    resolver 127.0.0.11 valid=10s ipv6=off;
    set $bisheng_app_proxy http://app-proxy:8090;
    proxy_pass $bisheng_app_proxy$request_uri;

    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;

    # ② 应用可能流式输出，缓冲会把流攒成一坨
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
    proxy_buffering off;
    client_max_body_size 1024m;

    # ③ 只兜 nginx 自己产生的错误（上游连不上）
    error_page 502 503 504 = @apps_unavailable;
}

location @apps_unavailable {
    rewrite ^ /api/v1/apps/_unavailable break;
    proxy_pass http://backend_server;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

- **① 为什么不能写成 `proxy_pass http://app-proxy:8090;`**：nginx 在**加载配置时**
  解析静态 `proxy_pass` 里的主机名。整层不装时 app-proxy 容器不存在、主机名解析不了，
  **整个 nginx 起不来**——症状是升级后前端全站白屏，而不是"托管应用打不开"。
  变量式写法把解析推迟到请求期，解析失败只影响这一个 location。
  变量式 `proxy_pass` 不会自动带上原始 URI，所以要显式拼 `$request_uri`。
  systemd 形态指向 `127.0.0.1:8090`（IP 无需解析），可以写静态形式。
- **③ 刻意不开 `proxy_intercept_errors`**：开了会把应用自己返回的 502/503 也换成平台
  兜底页，那是在替应用说谎。

宿主 systemd 形态下，环境里有几份 nginx 配置就要改几份（对外端口那份也要）。

## 配置项详解

模板见 `docker/bisheng/config/config.yaml` 文件末尾的「应用工场」段。
**所有键都是进程级配置，改完必须重启后端**（不是数据库里的热配置，界面上改不了）。
**没有 `BS_*` 环境变量覆盖机制**——`app_runtime` / `open_platform` 只能写在
config.yaml 里；要避免明文密钥，用 `!env ${VAR}` 语法从环境变量取值。

> ⚠️ `!env ${VAR}` 在**环境变量不存在时会直接报错拒启**。要么保证部署脚本一定注入，
> 要么把整行注释掉。

### `open_platform` / `open_api`

| 键 | 默认值 | 含义 |
|----|-------|------|
| `open_platform.enabled` | `false` | 见上文开关表 |
| `open_api.management_ui_enabled` | `true` | 管理后台是否显示「服务账号 / 个人令牌」tab。只管界面显隐，不影响已签发密钥的校验；关掉后界面上无法新建服务账号、签发 CLI 部署用的密钥 |
| `open_api.pat_enabled` | `true` | 员工个人访问令牌功能开关（部署级；租户级另有一层开关、默认关，两者都开才生效） |
| `open_api.pat_admin_ttl_days` | `7` | 管理员持有的个人令牌有效期上限（天），比租户默认值短时取短者 |
| `open_api.public_base_url` | 空 | 平台对浏览器的地址，写进下载的技能包与安装提示；留空按反代的 `X-Forwarded-Proto` / `X-Forwarded-Host` 推导。后端在商业网关之后、带路径前缀或反代不转发这两个头时要显式配；**不是绝对 http(s) URL 时启动即失败** |
| `open_api.service_account_idle_days` | `90` | 多少天无调用后在密钥列表里标记"闲置" |
| `open_api.credential_cache_ttl_seconds` | `3` | 凭据校验的正缓存秒数。**硬上限 5**，配更大不会报错，按 5 生效 |

### `app_runtime`

| 键 | 默认值 | 怎么取值 |
|----|-------|---------|
| `enabled` | `false` | 本机是否安装了运行时层 |
| `manager_base_url` | `http://127.0.0.1:8091` | systemd 形态保持默认；compose 形态改 `http://runtime-manager:8091` |
| `manager_hmac_secret` | `""` | `openssl rand -hex 32`，与 `RTM_HMAC_SECRET` 一致 |
| `proxy_hmac_secret` | `""` | `openssl rand -hex 32`，与 `APP_PROXY_BACKEND_SECRET` 一致 |
| `obo_secret` | `""` | `openssl rand -hex 32`，**必须不等于 `jwt_secret`** |
| `obo_ttl_seconds` | `900` | 注入应用的身份令牌寿命（秒），最小 60 |
| `entry_base_url` | `""` | 用户实际访问平台的对外基地址，如 `https://bisheng.example.com`（不带结尾斜杠）。**强烈建议配**：留空时应用地址只能给出相对路径 `/apps/{slug}`，浏览器里能用，但二维码、CLI 回显、外发链接都是残缺的 |
| `ws_max_lifetime_seconds` | `28800` | 单条被反代 WebSocket 的授权寿命上限（秒）。能力后置，当前占位 |
| `access_log_merge_window_seconds` | `1800` | 托管应用访问记录的合并窗口（秒）：同一用户在窗口内反复进入同一应用只记一条（Redis 键 `app_access:{app_id}:{user_id}` 的 TTL）。30 分钟对齐会话粒度，刷新页面不会多出一条；Redis 不可达时照常记录、只是不去重 |
| `max_package_mb` | `50` | 上传包体积上限（MB） |
| `max_unpacked_mb` | `200` | 解包后总体积上限（MB），防解压炸弹 |
| `max_package_entries` | `20000` | 包内条目数上限，防海量小文件 |
| `default_tiers` | 不配 | 出厂资源档位覆盖，见下 |
| `preview_ttl_days` | `7` | 审核人临时预览实例存活天数。能力后置，当前占位 |

三个密钥的对应关系一览（**配错的症状全是"看起来在跑但什么都进不去"**，务必核对）：

| config.yaml | 对端环境变量 | 配错的症状 |
|-------------|-------------|-----------|
| `app_runtime.manager_hmac_secret` | runtime-manager 的 `RTM_HMAC_SECRET`<br>app-proxy 的 `APP_PROXY_MANAGER_SECRET` | 所有编排动作返回 16121「应用运行时不可用」，容易被误判成 dockerd 挂了 |
| `app_runtime.proxy_hmac_secret` | app-proxy 的 `APP_PROXY_BACKEND_SECRET` | 每次访问 `/apps/{slug}` 都是兜底页；后端日志里是 401 |
| `app_runtime.obo_secret` | —（只在后端签名，app-proxy 不持有） | 留空（或与 `jwt_secret` 相同）→ 后端不签身份令牌、只按进程记一条 error 日志，**访问照常放行**，所以症状不是「进不去」而是「进得去但平台不知道是谁进来的」：托管应用的模型调用全部记成 `subject_kind=app_self`（审计的用户维度整列为空），知识检索因取不到访问用户而被拒。**已有消费方后必须配**（`openssl rand -hex 32`，且不等于 `jwt_secret`）；核对方式是日志里没有 `obo_secret is not configured` |

空密钥是 **fail-closed**（拒绝一切调用），不是"免鉴权"。

### 资源档位

不配 `default_tiers` 时用内置三档：**轻量 0.5C/1G · 标准 2C/4G · 性能 4C/8G**。

⚠️ **档位只在首次启动播种时写库**，之后改 config.yaml 无效（播种按 code 幂等）。
内存吃紧的机器**必须在第一次启动前**就配好，否则只能事后到超管界面逐个改。
配置会**整体替换**内置三档而不是合并——只写两档就只有两档。

```yaml
app_runtime:
  default_tiers:
    light:
      name: "轻量"
      cpu_millicores: 500    # 单位是毫核：500 = 0.5 核
      memory_mb: 512
      description: "内部工具、表单、看板类应用"
      sort_order: 0
    standard:
      name: "标准"
      cpu_millicores: 1000
      memory_mb: 1024
      sort_order: 1
```

### 容量准入：按**实际可用内存**配，不是按总内存

启动实例和构建镜像都要过两道闸，任一不过就返回 16125「运行环境容量不足」，
应用停在「待上线（资源不足）」状态。

> **这几个数只在 runtime-manager 的环境变量里生效**：`RTM_RESERVE_MB` /
> `RTM_OVERCOMMIT_RATIO` / `RTM_BUILD_RESERVE_MB`。compose 形态改
> `docker-compose.yml` 的 runtime-manager 服务（或对应的 `BISHENG_RTM_*`），
> systemd 形态写进它的 `EnvironmentFile`，**改完要重启该进程**（配置只在启动时读一次）。
> 判定发生在这个进程里，后端的 `config.yaml` 既看不到也改不动它。

- **闸①（此刻真有多少）**：`MemAvailable - reserve_mb ≥ 本次所需`。
  `MemAvailable` 是 `/proc/meminfo` 里内核自己的估算，也就是 `free -m` 的
  **available 列**（不是 free 列，后者会把页缓存算成"已用"而误拒健康的机器）。
  `reserve_mb` 是留给平台本体（uvicorn、三个 celery worker、灵思 worker、
  商业版的 JVM）抖动的余量，**不是保险系数**。
- **闸②（已经许诺出去多少）**：`已运行实例的规格之和 + 本次 ≤ 总内存 × overcommit_ratio`，
  CPU 同理按 `nproc × overcommit_ratio`。挡的是"十个刚起来的应用各用 40MB 都过了闸①、
  等它们热起来机器就没了"。

**构建也走同一道门**（按 `build_reserve_mb` 计），因为 `pip install` 一个没有 wheel 的
包正是那种"什么都还没在跑就把机器压垮"的内存尖峰。

怎么定这几个数：

1. 在目标机器上跑 `free -m`，看 **available** 那一列，记为 A。
2. `reserve_mb` 取 A 的 20%~30%，且不低于 2048。
3. 用 `A - RTM_RESERVE_MB` 除以最常用档位的内存，得到大致能跑几个应用。
   ⚠️ **也算一遍 CPU**：`nproc × RTM_OVERCOMMIT_RATIO ÷ 档位核数`。两个数取小的那个才是
   真上限，而先撞的往往是 CPU——8 核按 0.8 只有 6.4 核可承诺，轻量档若占满一整核，
   第 7 个应用必被拒，此时机器的内存和负载都还很空。
4. **轻量档 0.5C/1G 是安全的**；**性能档 4C/8G 会实打实挤压平台本体**——
   在只有 16GB 且同机跑着 MySQL / ES / Milvus 的机器上，一个性能档实例就足以
   让知识库解析开始 OOM。这类机器建议把档位整体调小，而不是靠调低
   `RTM_RESERVE_MB` 硬塞。⚠️ `default_tiers` **只在首次启动播种时生效**：表一旦落库，
   改它和改代码常量都不再有任何影响，只能直接更新 `resource_tier` 行，新规格自各应用
   下一次发布或重新上线起生效。

## ⚠️ 升级顺序（不可颠倒）

**先发代码 → 再往 config.yaml 加键 → 再全量重启。**

旧镜像加载 config.yaml 时，会对不认识的顶层键抛 `KeyError` 拒绝启动，
例如在不支持应用工场的镜像上添加 `app_runtime:`。
包含未知字段兼容修复的新镜像会警告并忽略不认识的顶层键，不再因此阻止启动；
但忽略字段不代表支持该功能，所以仍应先升级代码，再启用配置并重启。
合法字段的类型校验、YAML 解析和必需环境变量检查不变。

标准升级步骤：

```bash
# 1. 先把代码 / 镜像升到 v3.0（此时 config.yaml 还是老的，键都认识，能正常起）
cd docker/ && ./deploy.sh update

# 2. 确认后端已经是新版本再改配置
docker compose logs backend | tail -20        # 起来了、健康检查过了

# 3. 加键（app_runtime / open_platform；open_api 各键已默认开，按需覆盖）
vi bisheng/config/config.yaml

# 4. 全量重启：API、三个 celery worker、beat、灵思 worker 一个都不能漏
./deploy.sh restart backend backend_worker

# 5. 起运行时层（compose 会自己建 bisheng-apps 网络）
docker compose --profile app-runtime up -d runtime-manager app-proxy
```

第 4 步**必须是全量重启**：`app_runtime` 是进程级配置，只重启 API 会让 celery
侧仍然认为这一层没装，表现为界面上能操作但后台动作静默不生效。

**回退**：把 `app_runtime.enabled` 改回 `false`、重启后端、
`docker compose --profile app-runtime stop runtime-manager app-proxy` 即可
（**`stop` 也要带 `--profile`**，否则 compose 会说 `no such service`）。
键本身可以留着（新代码认识它），只有降级回 v2.x 镜像时才必须把两块整体删掉或注释掉。

### ⚠️ 已跑过 vibe 版 open_api 的库不能原地升级

2026-09-10 之前用 `3.0-vibe` 分支部署过、库里已有 `service_account` / `api_credential` 两张表的环境
（典型是 114），**不能直接 `alembic upgrade head`**：两个分支的这两张表同名不同构，新迁移的建表
守卫看到表已存在就跳过，后端启动即崩。必须停服 → 备份 → 删掉这两张旧表 → 再升级 → 重建服务账号与密钥，
步骤见 `features/v3.0.0/beta2-openapi-base-migration.md` §4。托管应用的 `app*` 表不受影响。
这个过程还要发布当前代码生成的 OpenFGA 模型（以发布脚本 dry-run 输出的 checksum 为准）：模型 checksum 变了而不发布，进程发现与 SQL 里的 ACTIVE release 对不上，所有权限判定一律返回 503。版本名只是可读标签：本分支不占用发版线的模型编号，命名为「所基于的发版线版本号 + `-app`」（当前 `f048-v5-app`）；判定只看 checksum，改名不需要重新发布。

## 整层不装

「不装」是产品明确支持的形态，不需要任何额外操作：

- config.yaml 里两个 `enabled` 保持 `false`（或整块不写）；
- compose 启动时不带 `--profile app-runtime`，两个容器根本不创建；
- nginx 的 `location /apps/` 可以留着——变量式 `proxy_pass` 在上游不存在时
  只让这一个 location 出错，回落到后端渲染的引导页，不影响 nginx 其余部分。

此时的用户可见行为：访问 `/apps/任意` 得到"本环境未启用应用工场"引导页；
CLI 部署被 16207 拒绝并说明原因（不是超时、不是 500）。

## 上线自检

按顺序核对，每一步都能独立定位问题：

```bash
# 1. 两个开关是否透出来（匿名可读）
curl -s http://<host>:3001/api/v1/env | python3 -m json.tool | grep -E 'app_runtime|open_platform|open_api_management|personal_token'
#    期望：app_runtime_enabled: true, open_platform_enabled: true,
#          open_api_management_enabled: true（否则管理后台没有「服务账号」tab）

# 2. 运行时层自检（需登录态，超管账号）
curl -s -b "access_token_cookie=<token>" http://<host>:3001/api/v1/apps/runtime-status
```

`runtime-status` 返回四类信息，逐条看：

- `backend_available` — 编排后端（dockerd）是否可达；
- `supported_runtimes` — 本部署实际装了哪些运行时模板。完整安装是 `["node20", "python3.11", "static"]`
  （v3.0 首发镜像只有 `python3.11`）；清单里的 `runtime` 必须取其中之一，见下文「运行时模板与基础镜像」；
- `capacity` — 当前容量快照：`total_mb` / `mem_available_mb` / `committed_mb` / `cpu` /
  `committed_cpu` / `reserve_mb` / `overcommit_ratio` / `instances`。`readable=false` 表示
  这台机器的 `/proc/meminfo` 读不到——那本身就是要修的事，不会被折叠成 500；
- `preflight[]` — 部署自检，每项直接给出**修复动作**而不是症状：

| 检查项 | 不过的含义 |
|--------|-----------|
| `orchestration_backend` | 连不上 dockerd。检查 socket 挂载 / 运行身份 |
| `application_network` | `bisheng-apps` 网络不存在 → `docker network create bisheng-apps` |
| `data_root_writable` | 数据目录不可写 → 检查 `data_root` / `RTM_DATA_ROOT` 与目录权限 |
| `host_data_root_mapping` | compose 形态 `RTM_HOST_DATA_ROOT` 不是绝对路径 |
| `runtime_templates` | 一个运行时模板都没装（镜像不完整） |
| `base_images` | 基础镜像不在本地，`detail` 里逐个列出缺哪些。离线环境要**先手动 pull**（三个模板各一个，见下节），否则第一次构建会挂很久然后失败 |
| `attachment_storage` | 附件存储没配（`RTM_MINIO_*`）、桶配成了公共桶 `bisheng`、应用容器够不到本进程（systemd 形态没给 `RTM_APP_FACING_BASE_URL`），或**给了 `RTM_APP_FACING_BASE_URL` 却仍绑在回环上**（广播的地址没人应答）。detail 里写明改哪个变量 |

再走一遍端到端：用**非管理员账号**访问一个已上线应用的 `/apps/{slug}`
（管理员会短路权限判定，用管理员验等于没验）。

### 运行时模板与基础镜像

清单 `runtime` 的每个取值对应 runtime-manager 里一个平台维护的 Dockerfile 模板
（`src/runtime-manager/runtime_manager/templates/<runtime>/`）；开发者不写 Dockerfile，
非 root、只读根文件系统、exec 形式入口这套安全基线三个模板一致：

| `runtime` | 基础镜像 | 构建时做什么 | 启动命令 |
|-----------|---------|-------------|---------|
| `python3.11` | `python:3.11-slim` | `requirements.txt` 非空才 `pip install`（走 `RTM_BUILD_INDEX_URL`，`bisheng-sdk` 走 `RTM_BUILD_EXTRA_INDEX_URL` 指向的平台简单索引） | `BISHENG_APP_START` → `Procfile` `web:` → `main.py` → `app.py` |
| `node20` | `node:20-slim` | `package.json` 有依赖才装：有 `package-lock.json` / `npm-shrinkwrap.json` 用 `npm ci`，否则 `npm install`（走 `RTM_BUILD_NPM_REGISTRY`）；有 `scripts.build` 先 `npm run build` 再裁掉 devDependencies | `BISHENG_APP_START` → `Procfile` `web:` → `package.json` `scripts.start` → `main` → `server.js` / `index.js` / `app.js` / `main.js` |
| `static` | `nginx:1.27-alpine` | 不装任何包。找 `index.html`：包根目录 → `dist/` → `build/` → `public/`，取第一个命中的目录 | 无应用进程；nginx 以非 root 跑，配置、pid、临时文件全在 `/tmp` |

这些决定在**渲染 Dockerfile 时**就从源码树里读定（`source_facts`），渲染出的 Dockerfile 写明做了什么；
源码树不满足（`static` 没有 `index.html`、`package.json` 不是合法 JSON）会在 `render_dockerfile` 阶段
以一句话失败，不会到 `docker build` 才报 `COPY failed`。没有依赖的应用**完全不碰包管理器**，离线机器只要有基础镜像就能构建。

离线 / 信创环境预拉（与 `base_images` 检查项一一对应）：

```bash
docker pull python:3.11-slim node:20-slim nginx:1.27-alpine
```

只想支持部分运行时，删掉对应模板目录即可：`supported_runtimes` 按目录动态给出，预检会拒绝清单里用了未装模板的应用并列出可用取值。

**装完新模板后的一次性验证**（单元测试只覆盖渲染结果，镜像能不能起来只有真 dockerd 能回答）。在部署机上，
分别拿一个最小 `node20` 项目（`server.js` 监听 `PORT`，无 `package.json`）和一个最小 `static` 项目（一个 `index.html`）
走一遍 `bisheng deploy`，然后：

```bash
# 1. 三个镜像都在本地、预检全绿
curl -s -b "access_token_cookie=<token>" http://<host>:3001/api/v1/apps/runtime-status | python3 -m json.tool | grep -A2 base_images

# 2. 构建成功、容器以 uid 10001 跑、根文件系统只读
docker ps --filter name=bisheng-app- --format '{{.Names}} {{.Image}} {{.Status}}'
docker inspect <容器名> --format '{{.Config.User}} {{.HostConfig.ReadonlyRootfs}} {{.State.Health.Status}}'   # 期望：bisheng true healthy

# 3. 入口能开、静态包的子路径与前端路由都回落到 index.html
curl -s -o /dev/null -w '%{http_code}\n' http://<host>:3001/apps/<slug>/
curl -s -o /dev/null -w '%{http_code}\n' http://<host>:3001/apps/<slug>/some/route     # static：200
curl -s -o /dev/null -w '%{http_code}\n' http://<host>:3001/apps/<slug>/missing.js     # static：404，不是 200

# 4. node20 的 SIGTERM 到得了应用（停止应在 10s 优雅窗口内结束，而不是被 KILL）
time docker stop <容器名>
```

## 排障对照表

| 症状 | 最可能的原因 |
|------|------------|
| 旧镜像反复重启，日志 `Key app_runtime not found in settings`；新镜像警告 `Ignoring unknown top-level config key` | 当前镜像不认识该字段。先升级至支持该功能的版本，再启用配置；警告并忽略不代表功能已生效 |
| 升级后**前端全站白屏**（不只是应用打不开） | nginx 里 `location /apps/` 写成了静态 `proxy_pass http://app-proxy:8090`，而 app-proxy 没起 → nginx 整个加载失败 |
| 访问 `/apps/{slug}` 得到"本环境未启用应用工场" | `app_runtime.enabled` 仍是 `false`，或后端没重启 |
| 访问 `/apps/{slug}` 一直是"应用暂时不可用"兜底页 | ①`proxy_hmac_secret` 与 `APP_PROXY_BACKEND_SECRET` 不一致（后端日志 401）；②`APP_PROXY_BACKEND_BASE` 指向了 `127.0.0.1`（在容器里就是它自己） |
| 裸访问 `/apps/{slug}`（不带结尾斜杠）白屏 | 缺 308 跳转，相对路径资源解析到了别的应用。确认 app-proxy 是当前版本 |
| 所有上线 / 下线动作返回 16121「应用运行时不可用」 | `manager_hmac_secret` 与 `RTM_HMAC_SECRET` 不一致（**不是** dockerd 挂了，先查这个） |
| 上线卡在「待上线（资源不足）」 | 容量准入没过。看 `runtime-status` 的 `capacity`：先比 `committed_cpu` 与 `cpu × overcommit_ratio`（CPU 常常先于内存撞顶），再看内存。调 runtime-manager 的 `RTM_RESERVE_MB` / `RTM_OVERCOMMIT_RATIO`（**不是 config.yaml**，改完重启该进程），或改用更小的档位 |
| 构建一直失败在拉包 | 内网无外网出口 → `RTM_BUILD_INDEX_URL` 指向私有 pip 源（`python3.11`）/ `RTM_BUILD_NPM_REGISTRY` 指向私有 npm 源（`node20`）。没有依赖的应用不会拉包，先确认它是不是真的需要 |
| 构建失败只在 `bisheng-sdk` 这一行 | ①`RTM_BUILD_EXTRA_INDEX_URL` 没配；②配成了 `localhost`（构建容器里那是它自己）；③平台没发布 SDK 安装件——`curl <平台>/api/v1/dev-toolkit/versions` 看 `data.sdk` 是不是 null，是就补 `bash scripts/pack_sdk_wheel.sh` 并提交 |
| `static` 应用预检失败在 `render_dockerfile`，提示找不到 `index.html` | 构建产物在 `dist/` / `build/` 下，而 CLI 打包默认不带这两个目录 → 项目里加 `.bishengignore` 写一行 `!dist/`，或把 `index.html` 放到包根目录 |
| `node20` 应用起来了但一直不健康 | 应用没监听 `PORT` / 绑了 `127.0.0.1`（与 python 一样），或 `scripts.start` 里的命令依赖 `npm start` 才有的行为——启动命令是直接执行的，不经过 npm |
| 应用能跑，但重启后数据没了 | compose 形态漏配 `RTM_HOST_DATA_ROOT`，数据落在了容器内路径对应的宿主目录之外 |
| CLI `bisheng deploy` 报 16207 | 该环境没装运行时层（或 `enabled` 是 false） |
| CLI 拿不到 `app:manage` 能力位 | `open_platform.enabled` 是 `false` |
| 管理后台「系统管理」里没有「服务账号」tab | `open_api.management_ui_enabled` 被显式配成了 `false`，或后端没重启 |
| 升级后后端起不来，迁移日志提示 `service_account` / `api_credential` 表已存在或列不匹配 | 这台机器跑过 vibe 版 open_api，不能原地升级——见上文「已跑过 vibe 版 open_api 的库不能原地升级」 |
| 点上线 / 下线"没反应"约 10 秒 | 停容器有固定的 10 秒优雅停机窗口，属正常；不要在这期间重复点 |

日志位置：

```bash
./deploy.sh logs runtime-manager              # 等价于 docker compose --profile app-runtime logs -f
./deploy.sh logs app-proxy
journalctl -u bisheng-runtime-manager -f      # systemd 形态
tail -f /tmp/bisheng-app-proxy.log            # systemd 形态（单元模板里的落盘位置）
```

托管应用自身的日志经平台界面（应用详情 → 日志）与 CLI 查看，保留窗口 =
容器日志轮转窗口（每应用 30MB），产品口径是"最近的运行日志"，不承诺永久留存。

### 按事件名捞日志

三个进程各有一组**结构化事件**，事件名就是 grep 的锚点（字段以 `键=值` 跟在事件名后面，
没有值的字段打 `-`）。排障时先按事件名收窄，再看字段，不要按中文提示语去搜——提示语会改，事件名不会。

| 事件 | 进程 | 字段 | 什么时候看它 |
|------|------|------|------------|
| `app_proxy.request` | app-proxy | `request_id` `slug` `user_id` `decision` `reason` `cache_hit` `upstream_status` `latency_ms` | 「某个人打不开某个应用」。`decision` 是判定结果，`upstream_status` 为 `-` 表示请求**根本没到应用**（被拒或走了兜底页），有值才是应用自己的回答。已登录却被拒的行（`decision=forbidden` / `stopped`）同样带 `user_id`；`login` 时还没有访问者可言，`not_found` 按 AC-29 什么都不透出。**一次请求一行**，裸路径的 308 补斜杠也算一行（`reason=trailing_slash_redirect`），所以同一个人打开一个应用通常会看到两行 |
| `app_proxy.header_strip` | app-proxy | `request_id` `slug` `stripped` | **WARNING**。客户端自己带了平台身份头，已被剥离。偶发 = 集成配错；频次异常 = 有人在试探伪造身份（AC-32 在生产上唯一可观测的信号） |
| `app_proxy.fallback` | app-proxy | `request_id` `slug` `kind` `reason` | 兜底页分布。`kind=recovering` 变多 = 运行时层在挣扎；`kind=deploying` 变多 = 发布窗口变长 |
| `rtm.intent` | runtime-manager | `kind` `app_id` `result` `latency_ms` | 「点了上线没反应」。`result` 非 `ok` 时是 WARNING，值就是后端映射 161xx 用的那个机器码 |
| `rtm.reconcile` | runtime-manager | `desired` `actual` `actions` | 每轮对齐做了什么。同一个应用每轮都在 `recreated` / `started` = 崩溃循环被 daemon 的退避掩盖了。`realigned` = 实例的出站代理变量与当前出站白名单配置不一致、已蓝绿替换（开关出站白名单或改代理地址后，每轮一个应用，属预期）。`actual=-1` = **这轮没读到编排后端**（不是"宿主上没有实例"），同时会带 `backend_error`；无动作的轮次降到 DEBUG，默认级别看不到 |
| `rtm.rebuild` | runtime-manager | `app_id` `container` `generation` `reason` | **WARNING**。存活但不健康触发的重建。**频次异常 = 应用本身有问题**，不是平台在抖 |
| `rtm.admission_reject` | runtime-manager | `purpose` `reason` `required_mb` `required_cpu` `snapshot` | 容量拒绝。`snapshot` 与 `runtime-status` 的 `capacity`、与用户看到的「待上线（资源不足）」成因**是同一份数据** |
| `app.state_transition` | backend | `app_id` `from_state` `to_state` `reason` `actor` `result` | 应用态每一次变更尝试。`result=lost_race`（并发抢跑）与 `result=refused`（非法跃迁）**不进审计表**，只有这里看得到——「状态卡住不动」先查这两个 |

```bash
journalctl -u bisheng-app-proxy | grep app_proxy.header_strip        # 伪造头
journalctl -u bisheng-runtime-manager | grep rtm.rebuild             # 谁在反复重建
./deploy.sh logs backend | grep app.state_transition | grep lost_race
```

## 备份与恢复

托管应用的存档分两处：**代码在对象存储里、数据在 runtime-manager 那台机器的本机磁盘上**。
平台本体的备份（MySQL / MinIO，见 [`08-deployment.md`](08-deployment.md)「备份」）覆盖前者，
**覆盖不到后者**——这是装了运行时层之后备份清单里唯一多出来的东西。

| 内容 | 位置 | 要不要备份 |
|------|------|-----------|
| 应用数据（SQLite） | `{data_root}/apps/{app_id}/db/app.db`（默认 `data_root` 为 `/opt/bisheng/app-data`；compose 形态是宿主侧 `BISHENG_APP_DATA_ROOT`） | **要**，且不能裸拷，见下 |
| 代码快照 | MinIO 独立 bucket **`bisheng-apps`**，键 `apps/{app_id}/versions/{version_id}/code.tar.gz`（只增不改，每个已发布版本一份） | 随 MinIO 备份，**整桶备**——同桶下的附件前缀（`apps/{app_id}/attachments/`）一并覆盖 |
| 应用元数据（应用、版本、实例、审批单） | 平台 MySQL / DM8 的 `app*` 表 | 随平台库备份 |
| 期望态文件 | `{data_root}/state/desired-state.json` | 可丢：进程启动时会从容器标签重建 |
| 应用附件 | 同一个 `bisheng-apps` 桶，前缀 `apps/{app_id}/attachments/` | 随整桶备份；**owner 显式删除应用时随之清空** |
| 构建上下文 / 镜像 | `{data_root}/builds/`、dockerd 里的 `bisheng-app/*` 镜像 | 可丢：重新上线会从代码快照重建 |

`bisheng-apps` 桶**不挂 nginx location、不设匿名策略**，与公共 `bisheng` 桶隔离；备份时用 MinIO 自己的
工具（`mc mirror` / 站点复制）而不是走 HTTP 入口。

### SQLite 快照：绝不裸 tar 一个 WAL 库

托管应用的库开着 WAL 模式，`app.db` 旁边跟着 `app.db-wal` / `app.db-shm`。**直接 `tar` / `cp` 这三个文件
得到的是不一致副本**：备份看起来成功，恢复时要么丢最近的写、要么直接 corrupt，而且只在应用正在写的时候复现。
必须先用 SQLite 的在线备份 API 生成一致快照，再归档快照文件——应用**不用停**，备份过程不阻塞它的读写：

```bash
DATA_ROOT=/opt/bisheng/app-data          # RTM_DATA_ROOT（systemd）/ BISHENG_APP_DATA_ROOT（compose）
STAMP=$(date +%Y%m%dT%H%M%S)
mkdir -p /var/backups/bisheng-apps/$STAMP

for db in "$DATA_ROOT"/apps/*/db/app.db; do
    app_id=$(basename "$(dirname "$(dirname "$db")")")
    # 有 sqlite3 命令行就用它；没有就用 python3 标准库（平台机器上一定有）
    sqlite3 "$db" ".backup '/var/backups/bisheng-apps/$STAMP/$app_id.db'" \
    || python3 -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" \
         "$db" "/var/backups/bisheng-apps/$STAMP/$app_id.db"
done
tar -C /var/backups/bisheng-apps -czf "/var/backups/bisheng-apps/$STAMP.tar.gz" "$STAMP"
```

得到的 `{app_id}.db` 是自包含的单文件（不带 `-wal` / `-shm`），可以放心归档、异地存放。
`VACUUM INTO '/path/out.db'` 与 `.backup` 等价，只是产物更紧凑。
平台**当前没有**自动做这件事的作业——把上面的循环接进平台本体的备份计划（与 MySQL dump 同一周期即可）。

### 恢复

按这个顺序，每一步都可以独立核对：

1. **先恢复平台库与 MinIO**（`app*` 表 + `bisheng-apps` 桶）。应用的存在、版本号、审批状态都在库里，
   代码在桶里；两者对不上时，上线会失败在「取不到代码快照」。
2. **停掉要恢复数据的应用**：在应用详情页「下线」，或让它保持未上线状态。容器还在跑时替换库文件，
   跑着的连接会写回旧页，恢复等于没做。
3. **放回库文件**：把快照复制成 `{data_root}/apps/{app_id}/db/app.db`，**删掉残留的 `app.db-wal` / `app.db-shm`**
   （它们属于旧库，留着会把旧的写重放到新库上），然后 `chown -R 10001:10001 {data_root}/apps/{app_id}/db`
   ——这是容器内应用用户的固定 uid/gid。runtime-manager 上线时只 chown `db/` 目录本身、不递归，
   手工放回的 `app.db` 若仍属 root，应用能读不能写，症状是上线成功、一写就报 `readonly database`。
4. **重新上线**：应用详情页「上线」。runtime-manager 会从代码快照重建镜像（本地镜像丢了也无妨）、
   挂上 `db/`、探活通过后切流量。
5. **核对**：用非管理员账号打开 `/apps/{slug}`，看数据是否是快照时刻的；`GET /api/v1/apps/runtime-status`
   的 `preflight` 应全绿。

`desired-state.json` 与 `builds/` 不用恢复。但要知道对账的边界：runtime-manager 重启后只会从**还在的容器标签**
里认回实例；整机重装、容器全没了的情况下它一无所知，不会自己把库里标着「已上线」的应用拉起来——
每个应用都要按步骤 4 在平台里重新上线一次。

## 相关文档

- 平台整体部署与升级 -- [`08-deployment.md`](08-deployment.md)
- 系统架构总览 -- [`01-architecture-overview.md`](01-architecture-overview.md)
- 权限体系（谁能看到 / 进入一个托管应用）-- [`10-permission-rbac.md`](10-permission-rbac.md)
- 商业版网关（它只认 `/api`，`/apps` 必须在它前面的 nginx 层直达）-- [`11-gateway.md`](11-gateway.md)
- 配置模板 -- `docker/bisheng/config/config.yaml`
- 配置模型定义 -- `src/backend/bisheng/core/config/app_runtime.py` · `open_platform.py`
