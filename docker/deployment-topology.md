# BiSheng 3.2.0-beta2 部署拓扑与可选组件

基线为 `feat/3.2.0-beta2` 的 `0f919f7d7d47`，图中已包含本分支的部署调整。参见[部署评审与优化方案](../features/v3.2.0-beta2/027-deployment-optimization/design.md)。Docker 以全新执行 `docker/install.sh` 时的模板为准，Kubernetes 以标准父 Chart `docker/helm/bisheng` 为准。图中箭头表示请求发起方向，端口均为默认值。

## 1. Docker Compose 网络拓扑

```mermaid
flowchart LR
    User["浏览器 / BS Client"]
    Direct["调用方"]
    Remote["模型服务 / 文档解析服务"]
    subgraph Main["Docker bridge · bisheng-network"]
        Web["frontend / Nginx :3001"]
        API["backend / FastAPI :7860"]
        Work["backend_worker<br/>Celery Worker、Beat、Linsight"]
        GW["可选 Gateway :8080"]
        FT["可选 ft_server :8000<br/>单卡、独立任务目录"]
        DB["MySQL :3306"]
        Redis["Redis :6379"]
        FGA["OpenFGA :8080"]
        Search["Elasticsearch :9200"]
        Vector["Milvus :19530"]
        Etcd["etcd :2379"]
        Obj["MinIO :9000"]
    end
    subgraph RunnerNet["Docker bridge · bisheng-runner"]
        Runner["code-runner-1 / 2 :8080"]
    end
    User -->|"宿主机 :3001 · / 和 /workspace/"| Web
    Direct -.->|"宿主机 :7860 直连"| API
    Web -->|"默认 API 和对象路径鉴权"| API
    Web -.->|"启用网关时的公开 API、微调和 WebSocket"| GW
    GW --> API
    GW -->|"Gateway 专用库"| DB
    GW --> Redis
    Web -->|"/object/ 和 /workspace/object/"| Obj
    API -->|"任务队列和缓存"| Redis
    Work -->|"任务消费和调度"| Redis
    API --> DB & FGA & Search & Vector & Obj
    Work --> DB & FGA & Search & Vector & Obj
    FGA -->|"OpenFGA 专用库"| DB
    Vector --> Etcd & Obj
    API & Work --> Runner
    API -.->|"训练与推理"| FT
    Work -.->|"自检 /health"| FT
    FT -.->|"需要时拉取数据"| Obj
    API & Work -.->|"按业务配置调用"| Remote
```

- **入口。** 宿主机 `3001 → frontend:3001` 同时提供管理台 `/` 和 Web 客户端 `/workspace/`。标准映射还直接发布 `7860 → backend:7860`，该链路可绕过 frontend 和可选 Gateway，实际可达范围取决于宿主机网络与防火墙。标准 Compose 的 Nginx 只监听 `3001`，HTTP 和 WebSocket 共用入口。
- **API 与对象访问。** frontend 将 `/workspace/api/...` 改写为 `/api/...`。启用 Gateway 时，公开 API（含微调上传和建任务）经 Gateway 转到 backend。停用时直达 backend。两种模式下，backend 都直接请求已登记的 FT 服务。对象文件始终先由 backend 校验桶，再由 Nginx 转发到 MinIO。
- **中间件。** 宿主机默认仅在 `127.0.0.1` 发布 MySQL `3306`、Redis `6379`、OpenFGA `8080/8081/2112`、Elasticsearch `9200/9300`、Milvus `19530/9091` 以及 MinIO `9100 → 9000`。中间件监听地址由 `BISHENG_MIDDLEWARE_BIND_IP` 控制，MinIO 由 `BISHENG_MINIO_BIND_IP` 单独控制。etcd 和 MinIO 控制台没有宿主机映射。
- **代码沙箱。** API 和 Worker 同时加入主网和 `bisheng-runner`，按配置访问两个 runner。Runner 仅加入沙箱专网，默认允许其访问内网和公网，且没有发布宿主机端口。`bisheng-runner` 是 Compose 外部网络，安装器在缺失时可建网。宿主机策略见 [Runner 网络说明](runner-egress.md)。
- **初始化。** `mysql-init` 与 `openfga-migrate` 是一次性任务，Gateway 开启时另有 `gateway-db-init`。API 启动入口执行初始化和迁移，`backend_worker` 等待 API 健康后启动。

### Docker 下的 Vibe 运行网络

全新安装默认启用 `app-runtime` 后，Nginx 将 `/apps/…` 转发给 `app-proxy:8090`。运行控制面与代码沙箱使用不同的网络。

```mermaid
flowchart LR
    Web["frontend :3001"]
    API["backend :7860 / backend_worker"]
    Docker["宿主 Docker daemon"]
    Targets["平台批准的目标<br/>含构建依赖源"]
    Entry["app-proxy :8090<br/>主网、应用网"]
    Manager["runtime-manager :8091<br/>主网、控制网、应用网"]
    Egress["egress-proxy :3128<br/>主网、应用网、构建网"]
    subgraph Control["bisheng-runtime-control · internal"]
        Socket["docker-socket-proxy :2375"]
    end
    subgraph Apps["bisheng-apps · internal"]
        App["托管应用容器"]
    end
    subgraph Build["bisheng-build · internal"]
        Prep["构建和准备容器"]
    end
    Web -->|"/apps/…"| Entry
    API -->|"运行控制"| Manager
    Entry & Manager & Egress -->|"平台鉴权 / 状态 / 策略"| API
    Manager --> Socket --> Docker
    Entry -->|"应用请求"| App
    Manager -->|"应用探活"| App
    App & Prep --> Egress
    Egress --> Targets
```

三个 `internal` 网络由 Compose 声明。Vibe 的四个服务均无宿主机端口映射。`app-proxy` 和 `runtime-manager` 进入应用网分别提供流量与探活。`egress-proxy` 连接应用网、构建网和主网，按平台策略转发出站请求。Docker socket 由独立代理挂载。配置来源见 [Compose](docker-compose.yml)、[Nginx 路由](nginx/conf.d/default.conf)及 [Gateway 路由生成器](lib/gateway-install.sh)。

## 2. Kubernetes Helm 网络拓扑

```mermaid
flowchart LR
    User["浏览器 / BS Client"]
    Ingress["可选 Ingress / TLS"]
    KAPI["Kubernetes API Server"]
    Ext["按业务配置的模型服务<br/>及允许的 Vibe 出口目标"]
    subgraph Platform["Helm release namespace · 平台和 Vibe 控制面"]
        FS["frontend Service :3001"]
        Web["frontend Pod / Nginx"]
        GW["可选 Gateway Service :8080"]
        API["backend Service :7860"]
        Work["知识、通用、可选 OCR Worker<br/>及独立的灵思 Worker"]
        Flow["工作流 Worker StatefulSet<br/>每个序号独占一个队列"]
        FT["可选 FT ClusterIP :8000<br/>单卡、两份已有 PVC"]
        Beat["Beat Deployment"]
        Data["MySQL、Redis、OpenFGA<br/>Elasticsearch、Milvus、MinIO"]
        Runner["代码沙箱 StatefulSet<br/>Headless Service :8080"]
        Internal["平台内部 HTTPS<br/>Service :443 → Nginx :8443"]
        Manager["runtime-manager :8091"]
        Entry["app-proxy :8080"]
        Egress["egress-proxy :3128"]
        Admission["runtime-admission<br/>Service :443 → Pod :8443"]
    end
    subgraph Execution["Vibe 专用 execution namespace"]
        App["托管应用 Pod 和准备任务<br/>NetworkPolicy 默认拒绝"]
    end
    User -.->|"按需提供 HTTPS 入口"| Ingress
    Ingress -->|":3001"| FS
    User -.->|"端口转发或配置外部 Service"| FS
    FS --> Web
    Web -->|"默认 API 和对象路径鉴权"| API
    Web -.->|"Gateway 已开启"| GW
    GW --> API & Data
    Web -->|"对象路径 → MinIO :9000"| Data
    API & Work & Flow --> Data & Runner
    API -.->|"训练与推理"| FT
    Work -.->|"仅通用 Worker 自检 /health"| FT
    FT -.->|"需要时拉取对象"| Data
    Beat -->|"调度 · Redis :6379"| Data
    API & Work & Flow -->|"运行控制"| Manager
    API & Work & Flow -.->|"模型调用"| Ext
    Web -->|"/apps/…"| Entry
    Manager & Entry & Egress & Admission --> Internal
    Internal -->|"转发到平台 API"| API
    Manager --> KAPI
    KAPI -->|"验证资源和状态变更"| Admission
    Entry -->|"应用 HTTP"| App
    Manager -->|"健康检查 / 数据控制"| App
    App -->|"受控出站 TCP 3128"| Egress
    Egress --> Ext
```

- **应用入口。** frontend 默认 `ClusterIP`，仅用一个 HTTP 端口 `3001` 提供 `/` 与 `/workspace/`。工作台 API 通过 `/workspace/api/` 同源转发。默认不创建 Ingress，启用后 Ingress 指向 frontend 的 `3001`。API、Gateway（启用时）和中间件使用集群内 Service。平台内部 HTTPS Service 随 Vibe 渲染，专用监听用于 Vibe 到平台的访问。
- **异步与存储。** Helm 将 API、Celery 各角色、Beat、Linsight 分开部署，Beat 固定一个副本，更新采用 `Recreate`，期间短暂停调。工作流使用 StatefulSet 和无头 Service 提供稳定标识。0 号 Pod 消费 `workflow_celery`，其余分别消费 `workflow_celery_N`。详见[扩缩容与升级](helm/bisheng/README.md#worker-和入口迁移)。平台和异步进程使用 Redis 队列与缓存。OpenFGA 使用专用库，启用 Gateway 时它有自己的库并连接 Redis。内置 Milvus 使用 etcd（`2379`）和 MinIO（`9000`）。内置中间件可以按项替换为集群内其他服务或集群外服务。
- **代码沙箱。** 默认两个 runner，通过 Headless Service 按 Pod DNS 访问。默认 NetworkPolicy 对沙箱入站放行同一个 release 的 Backend、Worker 和 Linsight，且 `sandbox.networkPolicy.denyEgress` 默认为 `false`。
- **微调。** [FT 网络策略](helm/bisheng/templates/ft.yaml)允许同一 release 的平台 API 和通用 Worker 访问。API 承担训练和推理请求，[通用 Worker](../src/backend/bisheng/worker/selfcheck.py) 执行[微调连通性自检](../src/backend/bisheng/selfcheck/domain/checks/inf/runtime.py)。外部 FT 也应核对这两条访问路径。
- **Vibe 执行空间。** 平台与运行控制面在 `--namespace` 指定空间，托管应用在独立执行空间。运行组件经过内部 HTTPS 回到平台。Manager 调用 API Server，API Server 反向调用 Admission Webhook。执行空间默认拒绝进出流量，只放行模板声明的跨空间入口、管理路径及通往 Egress Proxy 的出站流量。效果取决于集群 CNI 是否实际执行 NetworkPolicy。
- **对象路径。** 与 Compose 一样，Nginx 先向 Backend 查询桶，再代理到 MinIO。Helm 默认从 `publicUrl` 生成对象代理使用的 Host。需要自定义时以 `minio.external.sharepoint` 为准。浏览器公开地址、签名 Host 和转发配置应一致。

配置来源见 [父 Chart values](helm/bisheng/values.yaml)、[Service](helm/bisheng/templates/services.yaml)、[Ingress](helm/bisheng/templates/ingress.yaml)、[Nginx 路由](helm/bisheng/templates/configmap-nginx.yaml)、[Vibe 网络策略](../deploy/kubernetes/app-runtime/templates/network.yaml)。

## 3. 可选组件与开启方式

默认状态指全新安装。已有 Compose 安装会保留 `.env` 中的 profile，Helm 升级沿用该 release 的实际配置。

| 组件或能力 | Docker Compose | Kubernetes Helm |
| --- | --- | --- |
| **Gateway** | 默认关闭。提供许可证文件，从仓库根目录执行 `bash docker/install.sh --gateway --license-file /secure/path/license.txt --public-url https://bisheng.example.com`。安装器处理 `gateway` profile、专用 MySQL 库初始化和 Nginx 路由。 | 默认关闭。设 `gateway.enabled: true`，在 release namespace 预置许可证 Secret，通过 `gateway.license.existingSecret` 和 `gateway.license.key` 引用，并配置 `gateway.database`。使用外部 MySQL 时先建库、授权。 |
| **Vibe App 运行时** | 默认开启。已有部署需在 `COMPOSE_PROFILES` 保留或加入 `app-runtime`，并确认实际后端配置 `app_runtime.enabled: true`，再运行安装器。一起核对配套运行镜像、数据挂载和架构。 | 默认开启。设 `runtime.enabled: true`，提供 `runtime.network` 的 Pod、Service、API Server、DNS、Backend CIDR 和经验证的存储（包括 `runtime.storage.sqliteCompatible: true`）。按需设置独立的 `runtime.execution.namespace`。 |
| **工作流代码沙箱** | 默认启动两个 `code-runner-*`，属主 Compose 文件常驻服务。标准安装器生成 `SANDBOX_TOKEN` 并安排专网，无额外 profile。Backend 和 Worker 配置需要可达端点和匹配令牌。 | 默认开启，`sandbox.enabled: true`。默认两副本和受管令牌，可用 `sandbox.token.existingSecret` 引用已有 Secret。仅新装可直接用 `sandbox.enabled: false` 省略沙箱。已有会话的热关闭未支持。 |
| **模型微调 BiSheng FT** | 默认关闭，`bash docker/install.sh --ft` 启用。使用单卡发布镜像、只读模型目录和可写任务目录。同栈登记 `http://ft_server:8000`，宿主机默认只绑定 `127.0.0.1:8000`。 | 默认关闭。`ft.enabled: true`，提供 `ft.modelsExistingClaim` 和 `ft.jobsExistingClaim`，按 `ft.nodeSelector` 架构拉取固定摘要。集群内访问 `http://<Service 名>:8000`。两种方式都可改为仅登记已有外部 FT。 |
| **独立 OCR 队列** | `knowledge_file_worker.ocr_queue_enabled` 默认关闭，单机混合进程已订阅 `ocr_celery`。 | 受管设置 `config.settings.knowledge_file_worker.ocr_queue_enabled: true` 产生独立消费者。外部 ConfigMap 默认保留 `ocr_celery`。 |
| **OnlyOffice 报告编辑** | 独立部署。从 `docker/` 执行 `docker compose -f docker-compose-office.yml up -d office`，默认 `8701 → 80`。启动前配置服务端 `JWT_ENABLED: "true"` 和 `JWT_SECRET`，与平台 `office_jwt_secret` 一致，并在平台设置浏览器可访问的 `env.office_url`。OnlyOffice 需能回调平台并下载文档，平台需能访问 Office 保存返回的文件地址。 | 父 Chart 无 Office 开关。单独部署 Document Server，配置相同的 URL、JWT 与双向连通性。 |
| **对外入口与 TLS** | 直接使用宿主机 `3001`，按需在前面部署 TLS 终止代理并配置 Nginx 可信代理 CIDR。 | Ingress 默认关闭。已安装 Ingress Controller 时设 `ingress.enabled: true`，配置 `ingress.className/hosts/tls` 与 `publicUrl`，并按实际边缘代理配置 `frontend.proxy.trustedForwardedCidrs`。也可按集群规范配置 `frontend.service.type` 为 `NodePort` 或 `LoadBalancer`。 |
| **开放平台** | 默认关闭。修改实际 Backend 配置 `open_platform.enabled: true`，再按业务配置 API 权限和调用身份。 | 默认关闭。受管配置用 `openPlatform.enabled: true`。自管 ConfigMap 在完整平台配置中设置 `open_platform.enabled: true`。沿用现有 API 入口。 |
| **BS Client（原 DSH）** | 基本接入随平台提供，可用 `bs_client.platform_public_url` 固定公开 origin，也可保留为空。 | 同样随平台提供。受管配置可用 `config.settings.bs_client.platform_public_url` 固定地址。受管配置不再写出无效的 `bs_client.enabled` 或 `dsh.enabled`。积分计费由 `credit_billing.enabled` 控制。 |

补充配置与前提见 [Gateway](README.md#gateway可选)、[FT](README.md#模型微调-bisheng-ft可选)、[OnlyOffice](README.md#onlyoffice-报告编辑的-jwt-配置)、[Helm 安装与运维](helm/bisheng/README.md) 和 [Vibe 升级手册](../features/v3.2.0-beta1/003-vibe-deployment/deployment.md)。在线运行时的构建依赖默认走受控包源，使用离线材料时分别设置 `BISHENG_RUNTIME_OFFLINE=true` 或 `runtime.offline.enabled: true` 并备齐对应镜像和依赖。

## 4. 基础组件与外部替换

MySQL/DM8、Redis、对象存储、OpenFGA、Elasticsearch 和 Milvus 连接属于平台基础拓扑。关闭 Helm 的内置实例开关时，需同时接入对应外部服务，提供可达地址、协议、凭据及已准备的库或桶。

| 内置组件 | Helm 替换入口 |
| --- | --- |
| MySQL | `mysql.enabled: false`，填写 `database.host/port/name/username` 和认证 Secret。DM8 设 `database.engine: dm8`，指定实例和 schema。OpenFGA 及启用时的 Gateway 各自仍需支持的独立 datastore。 |
| Redis | `redis.enabled: false`，填写 `redis.external.host/port`、认证和 cache/Celery DB。启用 Gateway 时核对它使用的 Redis DB。 |
| MinIO | `minio.enabled: false`，填写 `minio.external.host/port/secure/sharepoint`，准备平台所需 bucket 和访问凭据，内置 Milvus 也要能访问该对象存储。 |
| Elasticsearch | `elasticsearch.enabled: false`，配置 `elasticsearch.external.host/port/scheme` 及适用的认证、TLS。 |
| Milvus | `milvus.enabled: false`，配置 `milvus.external.host/port` 及适用的认证、TLS。保留内置 Milvus 时，可用 `milvus.etcd.externalEndpoint` 单独替换 etcd。 |
| OpenFGA | `openfga.enabled: false`，配置 `openfga.external.host/port/scheme` 和 `openfga.storeName`。保留内置 OpenFGA 时，可通过 `openfga.database` 使用外部专用库。 |

Compose 主文件没有针对上述内置中间件的 profile。采用外部中间件时需要自管编排与实际消费者连接，包括启动依赖、Gateway/OpenFGA 的独立数据库、Milvus 的 etcd 和对象存储，以及 Nginx 的 MinIO 转发。Helm 的参数示例见 [外部依赖与混合部署](helm/bisheng/README.md#4-外部依赖与混合部署)。
