# BiSheng Helm 安装与运维

参见[网络拓扑与可选组件](../../deployment-topology.md)和[部署评审与优化方案](../../../features/v3.2.0-beta2/027-deployment-optimization/design.md)。

## 交付状态和前提

这是 3.2.0-beta2 标准安装源码，包含正式初始化命令及运行协议变更。**本轮为开发候选，配套正式镜像尚未发布，真实整套安装和双架构验收待执行。** 正式用户应使用包含 `files/image-set.json` 的发行 Chart，默认环境由 config.appImages 中五个镜像地址/tag 提供；不创建或挂载 official-catalog ConfigMap，不能将源码 Chart 配到旧版镜像。

既有部署按 [F003 升级手册](../../../features/v3.2.0-beta1/003-vibe-deployment/deployment.md) 维护升级。

运行前提：Kubernetes 1.28+、Helm 3.14+，Linux amd64 或 arm64 节点；支持实际执行 NetworkPolicy 的 CNI；API Server 能到达 Admission HTTPS Service。运维提供本集群 Pod/Service CIDR、DNS/API/内部平台访问范围，以及可用的持久存储。Chart 不安装存储驱动、不探测后宣称网络隔离成立、不修改节点 cgroup/磁盘。

平台和运行控制面部署在 `--namespace` 指定空间；独立托管应用空间默认从 release 名和命名空间摘要派生，可通过 `runtime.execution.namespace` 指定。控制空间可共享，Chart 不创建或修改其 PSA 标签；执行空间专用，保留 restricted、预算、最小 RBAC、Admission 和默认拒绝网络。

默认开启 Vibe 和两个代码沙箱，Gateway 和 [FT](#模型微调-ft) 默认关闭。MySQL、Redis、MinIO、Elasticsearch、Milvus、OpenFGA 默认各单实例，可分别改用外部组件。此默认规模用于初始安装，不能视为高可用承诺。升级前先看 [Worker 和入口迁移](#worker-和入口迁移)。

## 1. 准备参数

先复制发行包的 values 到受控私有配置仓库，填写真实网络、存储和公开访问地址。例如：

```yaml
publicUrl: https://bisheng.example.com
ingress:
  enabled: true
  className: nginx
  hosts:
    - host: bisheng.example.com
      paths: [{path: /, pathType: Prefix}]
  tls:
    - secretName: bisheng-public-tls
      hosts: [bisheng.example.com]
runtime:
  execution:
    architecture: amd64
    namespace: demo-runtime-apps
    clusterId: company-cluster
    # 应用额度还要包含每个任务的 Helper/init；4 核不是业务常量。
    memoryBudgetMi: 8192
    cpuBudgetMillicores: 4000
  network:
    # 以下仅为示例，必须替换为本集群范围；不要为方便填 0.0.0.0/0。
    podCidrs: [10.244.0.0/16]
    serviceCidrs: [10.96.0.0/12]
    kubernetesApiCidrs: [10.10.0.10/32]
    dnsCidrs: [10.96.0.10/32]
    backendCidrs: [10.96.0.0/12]
  storage:
    className: bounded-ext4
    sqliteCompatible: true
    filesystem: ext4
    sizeMi: 1024
    scratchSizeMi: 4096
  offline:
    enabled: false
    packageIndex: https://pypi.company.example/simple
    npmRegistry: https://npm.company.example
    # 供现有材料出口策略核对，URL 需包含端口且无 path。
    packageEndpoints: [https://pypi.company.example:443, https://npm.company.example:443]
```

`cniUsername` 与 `storageControllerUsernames` 是实际 CNI/调度/CSI 参与者身份，按集群真实实现配置。默认存储控制器列表适用于标准 kube-controller-manager/kube-scheduler；自定义 CSI、CNI 写入 Pod 状态/绑定时须补充其精确身份。它们影响状态来源保护，不是放宽任意调用者权限的开关。

平台缓存默认每个 Pod 独立、有限的 emptyDir，不统一要求 RWX。需要保存共享缓存时，配置各组件 `cache.enabled/size/storageClass/accessMode` 或 `cache.existingClaim`；跨节点多副本共享同一 Claim 要求 RWX。核心业务对象放数据库/对象存储。暂存文件与工具输出能否跨 Worker 节点共享取决于业务工具本身，部署前按所用工具选择共享卷。

应用数据/SQLite 使用有容量边界、满足锁与持久化要求的 RWO 块 CSI，文件系统 ext4/xfs；`sqliteCompatible: true` 是运维对已验证能力的声明，不是自动测试通过。未实测的 CSI 不得作为已支持驱动发布。应用 scratch 独立申请容量。Chart 不把 NFS 的目录大小当成容量隔离，也不格式化 hostPath。

所有 PVC 的 StorageClass 三态：`null` 省略字段、使用集群默认；`""` 显式无 class、用于预绑定静态卷；具体字符串选择已有类。已有 Claim 使用 `existingClaim`，不创建新 PVC。基础组件持久化默认开启；关闭仅适合可丢数据的测试。

## 2. 凭据

`database.auth.password`、`mysql.auth.rootPassword`、`redis.auth.password`、`minio.auth.secretKey` 等是**公开示例默认密码**，安装前修改，或优先引用 `existingSecret`。这些示例不是随机生成的。

平台 JWT、内部服务 HMAC、材料签名 seed、数据签名 seed 和内部 TLS 由 Helm 为该安装随机生成。升级通过有所有权检查的 `lookup` 沿用原值，不静默轮换；不要删除这些 Secret。材料签名与数据签名使用不同 seed。公钥初始化 Job 只能读取/补齐指定公钥 ConfigMap，不能访问 Secret API 或获得 Manager 的执行权限。证书包含内部 Service DNS；公开 Ingress TLS 由运维另行提供。

部署前创建的 Secret 必须位于对应使用者的命名空间。平台数据库 Secret 只需 `password`；Redis 默认 `password`，MinIO 默认 `access-key/secret-key`。可通过各 `*Key` 参数改键名。外部 Elasticsearch 认证需 `elasticsearch.auth.enabled: true` 和 `existingSecret`，键 `basic-auth` 内容是 JSON 数组 `["username","password"]`；外部 Milvus 认证配置 `milvus.auth.enabled/user/existingSecret/passwordKey`。额外 TLS 参数放在 `config.settings.vector_stores`，不会被默认端点覆盖。

`global.credentials.existingPlatformSecret/existingRuntimeSecret/existingIssuerSecret/existingDataSecret` 适合外部密钥管理，键结构参照 `templates/secret.yaml`。已有内部证书须同时提供 `existingTlsSecret`、`existingAdmissionTlsSecret`、`existingCaConfigMap` 及公开 `caBundle`，证书 DNS 与实际 Service 一致。frontend 只挂叶证书，不挂 CA 私钥。

内置证书的 CA 和平台叶证书使用不同的主体名。新装无需配置。普通升级沿用已有 Secret。若旧版平台证书与 CA 同名且 Manager 上报自签名错误，按以下步骤换证。

1. 备份当前发布值和受管的 `<fullname>-internal-tls` Secret，严格限制备份访问。核对发布归属、证书有效期和原 CA 的信任链，在安全环境用 OpenSSL 比对 `ca.crt` 和 `ca.key` 的公钥。校验失败先停止升级并恢复原 CA。
2. 在升级参数中传入新的非空版本，如 `--set-string global.credentials.internalTlsRevision=platform-v2`。只重签内部平台的 `tls.crt`、`tls.key` 并更新前端 Pod，保留 CA 和准入证书。相同版本或留空沿用已生效版本。外部证书由持有方更新，不受此参数控制。
3. 用原 CA 验证每个前端副本的证书和平台服务域名，确认 Manager 持续上报且节点在线。回退时成对恢复备份中的证书、私钥及版本注解，恢复相应发布参数并重新加载前端。仅把参数改回旧版本会触发又一次签发。

控制面镜像拉取配置 `global.imagePullSecrets` 或 `runtime.services.pullSecret`；应用执行空间单独预置 Registry Secret 并设置 `runtime.execution.pullSecret`；材料组装使用 `runtime.offline.registrySecret`。Chart 不跨命名空间读取、复制私有凭据。

配置 `runtime.execution.pullSecret` 后，执行空间内同名、类型为 `kubernetes.io/dockerconfigjson` 且不带 `runtime.bisheng.io/resource` 标签的拉取凭据由 Kubernetes RBAC 管理，支持运维创建、轮换和命名空间清理。Runtime Manager 的写入仍需通过原准入校验。该例外依赖 API Server 支持 Webhook `matchConditions`，升级后请核对资源 Webhook 已保留 `exclude-operator-pull-secret` 条件。

## 3. 安装和初始化

```bash
helm upgrade --install demo ./bisheng-0.3.0.tgz \
  --namespace demo --create-namespace -f company-values.yaml \
  --wait --wait-for-jobs --timeout 20m
kubectl -n demo get pods,jobs
```

源码维护者先执行 `helm dependency build docker/helm/bisheng --skip-refresh`；正式包已带固定本地依赖，用户安装不需要访问第三方 Chart 仓库。`helm template`/客户端 dry-run 不读取实时 Secret，随机值会变化；不要把它当作保留密钥的升级安装结果。真实升级由服务端 lookup 读取所属 release 的原 Secret。

初始化均为版本化镜像内命令，ConfigMap 仅存数据，无 Python/入口替换补丁：

1. 使用内置 MySQL 时，专属 Job 仅建立本安装配置的库、账号和库级授权；外部 MySQL 不传 root、不建库。内置 OpenFGA 先等待其专用库并执行官方 datastore migrate。
2. 平台初始化 Job 在数据库可用后先运行 `scripts/initialize_installation.py --apply`，仅首次安装创建默认租户并初始化第三方插件和工作台安装策略，已有业务库不自动补开权限。成功后再执行现有 Alembic、全新环境 OpenFGA/权限 Catalog 初始化，以及启用 Vibe 时的可信官方运行目录缺项初始化。遇到已有但不匹配的授权状态报错，不能覆盖未知业务库。不存在“整套版本初始化已完成”的新表或总标记。
3. API、Worker 等只读等待实际 schema/权限/默认环境登记状态，然后进入正常服务入口。Job 与应用可同时创建，通过有限等待处理启动先后。Gateway 开启时另行初始化固定版本专用 SQL，JVM 等待其就绪。
4. 打开网页登录并正常注册。**第一个注册用户成为超管**；没有预置 admin、密码或伪造账号。其他默认业务数据沿用服务正常启动逻辑。

初始化失败查看该 Job 日志并修复真实配置后重试；不要手工伪造完成标记。普通生产 API/Worker 不获得授权模型写权限。`bootstrap.timeoutSeconds/activeDeadlineSeconds` 决定有限等待，`helm --timeout` 应覆盖初始化和镜像拉取时间。

官方运行目录来自配套后端镜像内固定数据，系统来源没有用户身份，升级只补缺项、不覆盖用户语言默认选择，不改已经冻结的应用组合。人工导入/选择全局运行环境仍走既有超管 API/CLI；本次不新增模板管理页面。

## 4. 外部依赖与混合部署

```yaml
mysql: {enabled: false}
database:
  host: mysql.infra.svc.cluster.local
  port: 3306
  name: bisheng
  username: bisheng
  auth: {existingSecret: platform-db, passwordKey: password}
redis:
  enabled: false
  external: {host: redis.infra.svc.cluster.local, port: 6379}
  auth: {existingSecret: platform-redis, passwordKey: password}
  cacheDb: 10
  celeryDb: 11
  gatewayDb: 12
openfga:
  database:
    host: mysql.infra.svc.cluster.local
    name: bisheng_openfga
    username: bisheng_openfga
    auth: {existingSecret: openfga-db, passwordKey: password}
```

运维事先建立专用平台/OpenFGA 库及账号，utf8mb4/utf8mb4_general_ci，授予对应库初始化、迁移所需权限。OpenFGA 与 Gateway 各用独立库/账号；Chart 不接管 `infra` 或其他 release 的 MySQL/Redis。账号名、库名须满足模板限定，密码支持特殊字符，连接 URL 由镜像内配置装配器转义/加密。

各组件独立配置 `enabled: false` 和 `external.host/port/scheme`；MinIO 凭据/buckets、ES TLS、Milvus connection_args、OpenFGA `storeName` 须匹配企业服务。完全外部 OpenFGA 的 datastore 迁移由其服务运维负责，平台只初始化自己唯一 Store/匹配模型。外部 DM8 使用 `database.engine: dm8`、host/port/name(schema)及专用凭据，授权服务自己的 datastore 仍使用其支持的独立数据库。

Redis 默认支持独立 Redis 与 DB index 分离。不要据此假定 Sentinel/Redis Cluster 的 Celery broker 已支持；集群 Redis 仅 DB0 也不能用 index 隔离。需要其他已有 Settings 拓扑时使用完整自管配置并独立验收。

内置 Milvus 默认使用同一 MinIO 账户的独立 bucket；可用 `milvus.objectStorage.existingSecret/accessKeyKey/secretKeyKey/bucket` 配置运维预建的专用账户和 bucket。`milvus.etcd.externalEndpoint` 可替换内置 etcd。不声称默认账户已有 bucket 级授权隔离。

复杂企业配置可设置 `config.existingConfigMap`，其中 `config.yaml` 为完整 BiSheng Settings（可使用既有 !env）；通过 `config.extraEnv` 引用 Secret。该模式和 `config.settings` 互斥，由运维承担完整配置，不能期望自动再覆盖其中连接信息。

## 5. Gateway、Vibe、沙箱开关

```yaml
# 首次安装关闭选项
runtime: {enabled: false}
sandbox: {enabled: false}
# 原生 DSH 的基本登录独立于 Gateway，后端忽略旧的 bs_client.enabled 开关
```

Vibe 关闭时无运行控制面、材料入口和目录初始化；新装关闭沙箱时沿用正常未启用流程。**本期不支持已开启沙箱、已保存端点/执行器/会话后的热关闭联动**；默认开启后持续使用，后续专门修复该业务缺陷。

Gateway 默认关闭，无许可证/数据库必需引用。开启配置 `gateway.enabled: true`、`gateway.license.existingSecret/key` 和独立 `gateway.database`；默认镜像为 `cr.dataelem.com/dataelement/gateway:v2.1.0`。该版本沿用 2.0.0 的 SQL 和配置契约，保留 `gateway.contractVersion: 2.0.0`。CR 镜像的 ARM64 tag 为 `v2.1.0-arm64`，对应集群需覆盖 `gateway.image.tag`。内置 MySQL 自动创建该专用库；外部 MySQL 先建库授权。未知非空 SQL 结构会拒绝初始化，不能当成通用迁移工具。Nginx 自动切换 API 上游，保留 WebSocket、流式响应和正常 DSH 入口。

2.0.0 合同补齐原 1.8.0 Helm 初始化 SQL 缺少的安全策略/outbox 两张表和多副本索引，现与 Compose 共用相同定义。已使用完整 1.9.3 结构的数据库无需新增 SQL；旧 Helm 数据库需先在维护窗口按 [Compose 升级说明](../../README.md#gateway-210-与数据库初始化) 补表、检查并补齐索引，再更新 `gateway.contractVersion: 2.0.0`。初始化 Job 不会自动迁移已有表结构。

生成的 Gateway 配置显式设置 `bs_client.content-safety.enabled: false` 并留空部署标识，保留原来的检测开关行为，避免继承 2.1.0 镜像内置启用状态导致启动失败。若使用 `gateway.config.existingConfigMap`，需同步这项配置；启用检测前配置稳定的 namespace/source-id、共享 HMAC 及完整安全表。原 license/HMAC 配置继续兼容；看板统计默认关闭，无需因镜像升级配置独立统计库。

受管配置可通过 `gateway.config.contentSafety` 单独覆盖[超时、并发和字节上限](../../README.md#gateway-210-与数据库初始化)。以下示例仅调整两个参数，其他参数沿用 [values.yaml](values.yaml) 的默认值，检测仍关闭。配置了 `gateway.config.existingConfigMap` 时，Chart 不会把这些参数写入外部 ConfigMap。

```yaml
gateway:
  config:
    contentSafety:
      profile-timeout: 3s
      check-concurrency: 8
```

启用 Gateway 后，平台和工作台的公开微调 API 都经过 Gateway。POST 表单上传使用[专用路由](templates/configmap-gateway.yaml) `bisheng-ft-upload`，仅匹配 `/api/v1/finetune/job/file` 和 `/api/v1/finetune/dataset-catalog/files` 的 `multipart/form-data`，不使用字符串请求缓存。Backend 调用已登记 FT 的地址不变。受管配置内容参与 `checksum/gateway`。使用 `gateway.config.existingConfigMap` 的部署需将同等规则合入现场配置，保留现有过滤策略，在切流前单独更新 Gateway 并验证授权及大文件上传。

### 模型微调 FT

已有外部 FT 时保持 `ft.enabled: false`，直接登记后端能访问的地址。在集群内部署时，将以下片段合入本次安装的 values。预先在平台命名空间准备两个不同的持久卷声明（PVC），确认同一 GPU 节点能够挂载它们。模型卷根目录按模型名放置完整权重，任务卷可写、支持文件锁并由该服务独占。

```yaml
ft:
  enabled: true
  modelsExistingClaim: ft-models
  jobsExistingClaim: ft-jobs
  models: "Qwen3-0.6B,Qwen2.5-VL-3B-Instruct"  # 可选，留空使用镜像内置目录
  nodeSelector:
    kubernetes.io/arch: amd64  # ARM64 节点填 arm64
```

- 节点须提供 `nvidia.com/gpu`，每实例固定一张卡。按现场设置 `ft.tolerations` 和 `ft.resources`。模型只读挂载到 `/models`，任务与产物保存在 `/data/jobs`。单副本使用 `Recreate` 更新，升级、停用或卸载前结束训练和推理并备份。Chart 不创建或删除这两个卷。
- 直接拉取 `cr.dataelem.com/dataelement/bisheng-ft` 发布的 `v1.0.0` 或 `v1.0.0-arm64`，按节点架构选择固定摘要，不占用平台镜像构建流程。内网镜像代理通过 `global.imageRegistry` 或 `ft.image.repository` 设置，须同步对应架构和摘要，仓库认证用 `global.imagePullSecrets`。不要使用旧的 `latest`。
- 服务仅在集群内监听 TCP 8000。随附的 NetworkPolicy 允许同一命名空间、同一 release 的 API 后端和通用 Worker 访问，后者执行平台自检 INF-019。确认集群网络插件实际执行该策略，同时检查现有放行规则。FT 需要能访问所选训练数据源。
- 安装后用 `helm get notes demo -n demo` 取实际服务地址。在「模型 → 模型微调 → 训练服务管理」登记 `http://<实际 Service 名>:8000`，检测并同步模型。`/health` 返回 `data.contract_version=2` 后，还要检查 `/v2.1/sft/gpu`、`/v2.1/sft/model` 和一次样本训练。模型准备见[微调使用指南](../../../docs/PRD/multimodal-finetune/毕昇模型微调部署与使用指南.md)。

### Worker 和入口迁移

`frontend.cache` 与 `gateway.persistence` 从未创建或挂载数据卷，旧 values 中的这两组字段仍可读，渲染时会忽略。无需删除任何 PVC。首次更新会改变受管 Gateway 和后端配置的摘要，请安排维护窗口并排空工作流。之后单独改这些旧存储字段或旧客户端开关不会触发滚动更新。

平台 `/` 与工作台 `/workspace/` 共用 `frontend.service.port`（默认 3001），工作台 API 仍走同源 `/workspace/api/`。先迁走使用 4001 或第二个 NodePort 的入口、探活和收藏链接，再升级。`clientPort` 和 `clientNodePort` 只兼容旧 values 的读取，已不生成监听、Service 或网络策略。Vibe 的内部 TLS Service 单独使用 443 转 8443，勿作为工作台入口。

| 角色 | Kubernetes 工作负载 | 每个进程的 `-Q` |
| --- | --- | --- |
| 知识库 | `worker-knowledge` Deployment | `knowledge_celery` |
| 通用和定时任务执行 | `worker-default` Deployment | `celery` |
| 工作流 | `worker-workflow` StatefulSet | 序号 0 为 `workflow_celery`，其余为 `workflow_celery_1`、`workflow_celery_2` 等 |
| 独立扫描件识别 | `worker-ocr` Deployment | 默认 `ocr_celery`，跟随 `knowledge_file_worker.ocr_queue` |

Beat 固定一个副本，使用 `Recreate`，升级会先停止旧调度器，等待新调度器就绪期间短暂停调。检查是否漏调，仅对确认可以重复执行的任务补跑。Beat 默认每 30 秒投递一次心跳任务，由通用 Worker 写入 Redis。自检 INF-012 报心跳缺失时，也要检查通用队列。更换 Beat Pod 后，等积压任务处理完、旧 Pod 最后一次心跳写入已超过 90 秒，再复查 INF-022，避免把主机名切换误判为多实例。

灵思 Worker 独立运行。每种 Celery 角色默认继承 `worker.replicaCount`（1）、`worker.concurrency`（20）和资源配置。旧的全局副本数与并发会作用于每个角色，升级前核对总量。全局 `worker.concurrency: 0` 仍由 Celery 按 CPU 数确定并发，按角色覆盖时须填写正整数。以下是按角色调整的示例，先根据任务量和数据库连接预算定容。

```yaml
worker:
  replicaCount: 1
  roles:
    default: {concurrency: 4}
    knowledge: {replicaCount: 2, concurrency: 10}
    workflow: {replicaCount: 3, concurrency: 8}
    ocr: {concurrency: 5}
config:
  settings:
    knowledge_file_worker:
      ocr_queue_enabled: true
      ocr_queue: ocr_celery
```

独立 OCR 默认关闭，只修改 `worker.roles.ocr` 不会启用它。使用 `config.existingConfigMap` 时保留 `ocr_celery` 消费者。受管配置中，若 `config.settings.celery_task` 下的 `task_routers`（字符串或带 `queue` 的对象）或 `beat_schedule.*.options.queue` 显式投递到 `ocr_celery`，也会保留该消费者。若另设了独立的 OCR 队列名，同一个 OCR 进程会兼听旧路由。自管配置须确保路由名与实际消费者一致。

各 Pod 默认使用独立的 `emptyDir`。此时可选自检 INF-039 会提示 Celery Worker 之间未共享 `/app/data`，符合默认配置。只有业务需要跨进程传递本地文件时，才需核对共享挂载。各角色共用一个 `worker.cache` 持久卷时，卷和 `accessMode` 均需为 `ReadWriteMany`。旧 RWO 卷需要提前迁移，不能仅改声明。INF-039 不检查 API 后端和灵思进程，涉及这两个进程的挂载需另行验证。

1. 维护窗口内暂停新任务和定时投递，确认活动、预取、待处理任务以及等待用户输入的工作流已结束。记录旧 values、版本与副本数，备份数据。每套部署独立使用 Redis 缓存和 Celery broker 库，避免不同 release 抢同一队列。
2. 从合并 Worker 升级时先将原 `<前缀>-worker` Deployment 缩到 0，并等旧 Pod 完全退出。若旧进程仍在运行，它会与新 StatefulSet 的 0 号副本争抢基础队列。升级时沿用原 release、命名空间和凭据，使用新版默认值叠加完整现场覆盖文件。首次开启 FT 时要引入新 Chart 的 `ft` 默认配置，避免单用 `--reuse-values` 遗漏镜像和 GPU 设置。
3. 检查 `kubectl -n demo get pod -l app.kubernetes.io/component=worker -L bisheng.io/worker-role`。在任一 Worker 容器内运行 `celery -A bisheng.worker.main inspect active_queues -t 10`。所有工作流队列应分别只有一个消费者。测试同一会话的执行、等待输入和继续，以及知识库解析和通用任务。
4. 通过 `worker.roles.workflow.replicaCount` 调整副本。依赖评测续跑的场景先验收首次选队列和等待输入后的继续执行。已知同步选节点与多队列自检限制见[暂缓事项](../../../features/v3.2.0-beta2/027-deployment-optimization/design.md#暂缓事项)。Pod 重建后序号稳定，但内存中的工作流不会因此恢复。缩容或回退前同样需要排空，尤其是将被移除的后缀队列。回退时先停新 Worker 并确认退出，再恢复旧 Chart、values 与原副本数，核对队列后恢复流量。

## 6. 参数、网络与资源

| 用途 | 参数入口 |
| --- | --- |
| Beat 内存 | `beat.resources` 默认请求 1Gi，上限 1280Mi。升级时检查旧值是否覆盖默认值，按实际峰值与配额调整。 |
| 平台副本/资源/探针/节点 | `backend/worker/linsight/beat/frontend.{replicaCount,resources,startupProbe,readinessProbe,livenessProbe,nodeSelector,affinity,tolerations}` |
| Celery 分工 | `worker.roles.{knowledge,default,workflow,ocr}` 可分别覆盖 `replicaCount`、`concurrency`、`resources` |
| 基础组件 | 各组件 `resources`、探针、placement 与 `persistence`；内置单实例，Beat 固定 1 |
| 运行控制面 | `runtime.services.resources.{manager,entry,egress,admission}`、`placement`、`probes`、`apiTimeoutSeconds/dnsTimeoutSeconds` |
| 应用预算与系统 Helper | `runtime.execution.memoryBudgetMi/cpuBudgetMillicores/helperResources` |
| 应用调度与阶段期限 | `runtime.execution.placement/timeouts.{image_check,init_phase,health}`、`operationTimeoutSeconds` |
| OCI 组装仓库 | `runtime.offline.imageRepository/imageRegistryEndpoints/registrySecret/insecureRegistry` |

应用和 Helper 的 CPU/内存 requests 与 limits 一致，按有效 init 峰值和并发存活 Pod 合计预约，超预算拒绝创建。Helper 调整不能绕过应用档位/业务授权，运行中的规格和操作总 deadline 不因配置升级/重启重置。镜像检查期限与脚本、Pod、服务端验证配套，支持 1–1800 秒；HTTP 调用期限单独配置。

应用不能直接访问 DNS、平台数据库、集群 API 或其他应用；仅到 Egress Service 的代理端口。Manager 在启动时解析稳定 Service 地址，应用无须 DNS；不维护额外地址注册表。Egress 继续核对平台给出的任务目标、域名/IP 和材料身份，不是任意公网代理。替换 Egress Service 的 ClusterIP 需要停发任务、重启 Manager 并按实际失败恢复，普通 Pod 滚动不会改变 Service 地址。

默认 `runtime.offline.enabled: false`，Python 准备阶段使用 `https://pypi.org/simple` 下载镜像中不存在的 wheel；编译/安装隔离阶段和应用运行阶段仍沿用既有权限。生产私有化环境可将 `runtime.offline.packageIndex` 替换为企业镜像，企业包源的转发、证书、认证由运维配置。不支持的依赖源/构建方式应失败并给出原因，不自动切换到其它源。完全离线时显式设置 `runtime.offline.enabled: true`，并按发行清单准备 runtime/preparer/helper/基础服务镜像及依赖材料；仅配置开关不等于材料已准备好。需要推送组装镜像的方式才要求可写 OCI 仓库。

## 7. 手动诊断与验收

默认**没有**环境验收 Job、定期 CronJob、24 小时准入有效期或自动“验收通过”记录。应用仍执行自身镜像、构建、启动和健康检查。`kubectl get pods` 绿色不等于完整业务成功。

需要主动诊断时设置 `runtime.diagnostics.enabled: true` 后正常升级。这只创建独立报告/测试计划 ConfigMap，不触发检查；下载对应 release 的脚本：

```bash
python scripts/verify_k8s_runtime.py --help
# 参数使用该 release 实际生成的名字；先执行只读 baseline。
python scripts/verify_k8s_runtime.py --context company \
  --control-namespace demo --execution-namespace demo-runtime-apps \
  --manager-account ACTUAL_MANAGER_SA --probe-plan ./diagnostic-plan.json
```

`diagnostic-plan` ConfigMap 的 `plan.json` 提供真实名称映射；运维补充 node_name、network_targets、可信 canary_profiles、CA 文件和本机身份凭据后再显式 `--live --write-report`。否定网络检查必须配置正对照，避免把目标宕机当隔离成功。诊断管理员需要受限 impersonate 与测试资源操作权限，不把这些权限授给 Manager。报告存独立 ConfigMap，带策略摘要和检测时间；历史/失败结果只显示，不回写配置、不授权运行。

`--cleanup-expired` 为显式恢复模式：只处理本安装测试资源，重新读取 UID、状态、删除围栏并保留未确认写入者；不能用 `kubectl delete --force` 代替安全回收。没有为失败诊断强行删除 PVC 或绕过 stop finalizer。

正式验收至少检查：首个用户注册/权限、按需 DSH/Gateway 许可证、代码沙箱执行及会话保持、Python/Node/Static 发布、预置镜像外依赖下载/完整构建、卷持久化、并发预算拒绝、退出后再部署与 UID 停止证明。当前源码检查不替代这些真实集群验收。

## 8. 升级、卸载与故障

标准 Chart 尚未对外发布，本期不提供既有 122/其他手工安装迁入路径。未来同一标准 release 升级使用原 `--namespace/release`、原 values 和原 Secret；保留用户 false、语言默认、已冻结组合和 PVC。先备份数据库/对象/卷及凭据，检查兼容 image-set 和镜像配置 后执行普通 `helm upgrade --wait --wait-for-jobs`。不靠重装来升级授权模型，不自动改变原出网策略。

卸载或关闭 Vibe 前先经正常平台流程停止应用、确认数据写入者已停止并备份。应用 Pod/数据不是 Helm 管理的控制器，`helm uninstall` 不等于停止应用或数据回滚。执行 namespace、PVC/PV、签名根、公钥、执行空间拒绝网络和 Admission 配置保留；Admission 服务删除后其执行域变更按 failurePolicy Fail 拒绝。运维在确认没有活动/未知写入者后，才单独审查清理这些保留资源。不要移除隔离规则后遗留运行 Pod。

初始化/迁移失败应停止后续操作，记录失败 Job/Pod 与脱敏日志；回退 Chart 不会回退数据库。只清理本 release 的新增控制资源，数据和凭据保留。所有公共样例不含固定客户 IP、节点名或生产密码。

## 9. 维护者发行流程

python scripts/package_helm.py --image-set release/image-set.json --output dist/helm 只打包 Chart，不构建镜像、不访问集群。image-set.app_images 包含 BISHENG_APP_PYTHON_IMAGE、BISHENG_APP_PYTHON_PREPARER_IMAGE、BISHENG_APP_NODE_IMAGE、BISHENG_APP_NODE_PREPARER_IMAGE、BISHENG_APP_STATIC_IMAGE 的地址/tag，写入 config.appImages。无需 --catalog、目录锁或 backend 指纹；服务镜像的来源、架构和合同检查保留。

应用基础镜像在实际构建时解析并记录身份。镜像缺失或架构不匹配在该构建中报错，不阻断 backend 启动。包内保留 image-set 和本地子 Chart，并生成 SHA256 文件。

发行脚本还要求 image-set 的 source_revision 等于当前 Git HEAD，且镜像/Chart 源码干净；目录按随包 RuntimeProfileDefinition JSON Schema 校验。打包工具依赖 PyYAML 和 jsonschema。测试内虚构清单只验证拒绝/归档路径，不能作为正式镜像证据。

如需 NodePort，设置 `frontend.service.type: NodePort` 和 `frontend.service.nodePort`（0 表示自动分配），并把 publicUrl 改为实际外部入口。基础组件可配置 podSecurityContext；内置 Bitnami ES 默认 fsGroup=1001，关闭 mmap，避免要求 Chart 修改宿主 sysctl；需要 mmap 时由运维满足对应 ES 版本的节点要求，再覆盖 extraFlags。真实驱动挂载权限仍在独立集群验收。

私有执行镜像需要先在执行空间放 Registry Secret。若该空间由运维预建，设置 `runtime.namespaceManagement.createExecution: false`，明确并固定 `runtime.execution.installationId`，由运维给专用 Namespace 设置同值 `runtime.bisheng.io/installation` 以及 restricted PSA 标签；不要将共享业务空间作为执行空间。控制空间通过 Helm --namespace 选择。新空间由 Chart 创建时自动带这些标签。

受管配置/运行策略/Nginx/Gateway 配置通过 Pod template checksum 触发正常 Helm 滚动，无手工启动补丁。已有外部 ConfigMap/Secret 内容在 Chart 外变化时，更新 `global.configRevision` 为新的运维版本号后升级，以让进程重新装配配置/读取身份；不要用此参数自动轮换签名根。

## BS Client 可选地址

客户端基本接入始终开启，受管配置不再生成 `bs_client.enabled` 和 `dsh.enabled`。整块配置依次优先使用 `config.settings.bs_client`、`config.settings.dsh`、非 `null` 的根级 `bs_client`（包括 `{}`）、旧根级 `dsh`。只忽略所选块的顶层 `enabled`，保留可信代理、令牌期限、独立的 `credit_billing.enabled` 及 Gateway 内容安全设置。完整后端配置使用 `config.settings.bs_client`。其中 `platform_public_url` 默认不注入，留空可正常登录并使用 Chat、会话及 Work/MCP。需要固定 origin 时在该字段显式设置。全局 `publicUrl` 继续服务其它部署用途。

公开 Host 必须连同端口保留。Chart 为前端/可选 Gateway 建立 headless peers Service，让后端按代理 Pod IP 验证可信协议来源。外部 TLS 终止代理须清理客户端转发头，并将实际边缘代理 CIDR 放入 `frontend.proxy.trustedForwardedCidrs`；不默认信任整个私网。自管 `config.existingConfigMap` 的用户须同步相应 BS Client 配置。
