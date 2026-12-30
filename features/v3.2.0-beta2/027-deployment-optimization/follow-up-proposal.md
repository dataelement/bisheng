# 3.2.0-beta2 部署优化 · 八项决策稿

**2026-12-30 评审结论**　按 `feat/3.2.0-beta2` 的 `0f919f7d7d47` 实施第 1 至 6 项。第 4 项按批注取消标准 Compose 的 8443 监听，保留现场自定义文件。第 7、8 项均暂缓。下文保留评审时的基线分析与备选做法，当前实现以[设计与执行记录](design.md#二评审发现与后续优化)、[验收清单](e2e-checklist.md)和[部署拓扑](../../../docker/deployment-topology.md)为准。

| 编号 | 评审事项 | 评审决定 | 验收时最重要的证据 |
| --- | --- | --- | --- |
| 1 | 微调 API 与 7860 | 补齐外部 API 转发，保留 Backend 直连 FT。端口另行迁移 | 逐跳记录、权限用例、大文件结果 |
| 2 | Beat 更新 | 仅 Beat 用 `Recreate`，接受升级期间短暂停调 | 进程无重叠，同一周期无重复投递 |
| 3 | 两组无效存储配置 | 停止生成，兼容旧值，移除误校验 | 前端可扩容，卷清单无变化 |
| 4 | Compose 8443 | 取消标准 8443 | 3001 双向长连接通过，旧目录仍兼容 |
| 5 | 启动脚本与服务清单 | 先对齐清单并锁定进程行为，保留两套入口 | 21 项服务分类齐全，各模式进程符合预期 |
| 6 | 客户端旧开关 | 两套部署都停止生成，保留旧输入 | 生成结果无旧键，登录与计费不变 |
| 7 | 多队列与 FT 自检 | 暂缓。保留原巡检方案 | 漏队列、重复消费、错误协议和空模型均能识别 |
| 8 | 评测选节点 | 暂缓。本轮聚焦运维部署 | 两次实际投递的队列一致，异常时零误投 |

## 1. 补齐微调 API 的 Gateway 转发

**建议**　只调整外部请求进入 Backend 的这一段。Gateway 开启时走 `浏览器 → Nginx:3001 → Gateway:8080 → Backend:7860`，关闭时走 `浏览器 → Nginx:3001 → Backend:7860`。创建任务、查看训练状态等操作需要访问训练主机时，仍由 [Backend](../../../src/backend/bisheng/finetune/domain/services/finetune.py) 直接请求登记的 FT 地址，例如 `http://ft_server:8000`。上传文件本身也不一定立刻访问 FT。

**当前差异**　用安装器的 [gateway_prepare](../../../docker/lib/gateway-install.sh) 在临时目录生成配置，按 [Nginx 规则顺序](../../../docker/nginx/conf.d/default.conf) 核对首个匹配项。安装器只识别以 `^(/workspace)?/api` 开头的表达式，漏了排在通用规则之前的 `^/api/v1/finetune/…`。正则匹配在第一条命中后停止。[Nginx 匹配规则](https://nginx.org/en/docs/http/ngx_http_core_module.html#location)

| 入口示例 | Compose 开 Gateway | Helm 开 Gateway | 目标 |
| --- | --- | --- | --- |
| `/api/v1/finetune/job` 的 GET、POST、DELETE | 直达 Backend | 经 Gateway | 经 Gateway |
| 同前缀下 `job/file`、`dataset-catalog/files`、`dataset-catalog/import`、`dataset-catalog/{id}/convert` | 直达 Backend | 经 Gateway | 经 Gateway |
| `job/info`、`job/cancel`、`/workspace/api/v1/finetune/job` | 经 Gateway | 经 Gateway | 维持原路由和改写 |
| Backend 到 FT、对象访问内部校验、运行时内部回调 | 各走内部路径 | 各走内部路径 | 保持现状 |

**实施顺序**

1. **先验证 Gateway 接收大文件。** [Compose](../../../docker/gateway/config/application.yml) 与 [Helm](../../../docker/helm/bisheng/templates/configmap-gateway.yaml) 的通用 HTTP 路由均配置 `CacheRequestBody`，目标类型为字符串。Compose 同时声明 `200MB` 编解码内存参数。该过滤器会读取并缓存请求体，这里有内存压力风险，实际失败阈值须用目标镜像测量。[Spring Cloud Gateway 缓存过滤器](https://docs.spring.io/spring-cloud-gateway/reference/4.1/spring-cloud-gateway/gatewayfilter-factories/cacherequestbody-factory.html)
2. 如果实测存在整包缓存或超限，两套 Gateway 配置同步增加优先级高于 `bisheng-http` 的专用路由，仅匹配 `POST`、`multipart/form-data` 和 [两个上传路径](../../../src/backend/bisheng/finetune/api/finetune.py) `/api/v1/finetune/job/file`、`/api/v1/finetune/dataset-catalog/files`。这条路由不加字符串缓存，保留 Host、全局过滤器和 Backend 权限校验。验证现场过滤器能在无缓存正文时执行既有策略。建任务、导入、转换沿用普通 HTTP 处理。避免全局提高内存上限。外部 `gateway.config.existingConfigMap` 由使用方同步核对。
3. **再补 Compose 转发。** 只扩展安装器对微调专用 location 的识别，保留 `2100m` 请求大小、关闭请求缓冲和 `1800s` 读写超时。用生成结果测试通用 API、工作流调试、运行时公开材料、微调四组规则，单独断言内部路径不变。覆盖重复安装、开关往返和旧模板。发现自定义模板无法识别时保留现用配置并指出差异。禁止全局替换 `backend_server`。
4. **单独决定宿主机 7860。** [Compose](../../../docker/docker-compose.yml) 仍发布 `7860:7860`，直连它不会经过 Nginx。本次保留现状，先核对负载均衡、SDK、开放接口和运维探针。迁完外部调用后，建议新装默认仅绑定 `127.0.0.1:7860`，存量显式选择切换。保留经批准的内网绑定方式，容器间 `backend:7860` 不变。即使只绑回环，本机进程仍能直连。

**切换前核对生效配置**

- Compose 的 [配置生成器](../../../src/backend/bisheng/core/config/credential_bundle.py)会把路由写入 `gateway-application.yml`，容器把它挂到 `/application.yml`。[安装器](../../../docker/lib/credential-install.sh)可复用存量配置包。若增加上传路由，要为旧包提供保留现有凭据和现场定制的受管升级步骤。对比脱敏后的路由，确认进程已加载新配置再切 Nginx。不要原地手改凭据包或重置密码。
- Helm 临时副本只改变 HTTP 路由名称时，渲染出的 ConfigMap 发生变化，Gateway Pod 注解未变。建议把受管 `application.yml` 的渲染结果纳入 Gateway 专属摘要，和第 3 项共用同一套计算逻辑。外部配置变更时单独更新 Gateway。全局 `configRevision` 还会触发 Beat 与工作流等组件更新，避免为单条路由改动全局版本。

**验收**　两套部署各测 Gateway 开和关。核对未登录、权限不足、正常请求三组业务响应及副作用。用同一请求标识核对 Nginx、Gateway、Backend 记录，禁止记录令牌、正文和数据集凭据。检查合法小包、超过 200 MiB 的包、接近 [2 GiB 上限](../../../src/backend/bisheng/finetune/domain/services/dataset_validation.py) 的合法压缩包、超限包、中途断开和长时间建任务。记录各跳耗时、内存峰值和容器重启数。合法包可用且内容完整，超限有明确拒绝，不出现内存耗尽、权限放宽或重复建任务。另从内外网验证 7860 的实际可达范围。

**回退**　遇到授权差异、上传失败或 5xx 增加，停止放量。对必须经 Gateway 的环境先暂停相关外部写入口，按切换前的备份成对恢复 Nginx 与 Gateway，复验访问策略后再开放。端口调整独立恢复原映射与访问控制，不自动绕过 Gateway。

## 2. 避免 Helm 更新时两个 Beat 同时调度

**建议**　保留 `beat.replicaCount=1`，仅对 Beat 设置 `spec.strategy.type: Recreate`。升级时先停旧 Pod 再建新 Pod，代价是镜像拉取和初始化期间暂停调度。Celery 建议同一组定时任务只有一个调度器。[Celery 定时任务](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html) [Kubernetes 更新策略](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#strategy)

**依据与改法**　[校验模板](../../../docker/helm/bisheng/templates/validate.yaml)已拒绝两个副本，当前渲染仍未指定更新策略。在[共用模板](../../../docker/helm/bisheng/templates/_deployment.tpl)按 `name == beat` 增加策略，确保实际 Deployment 没有残留 `rollingUpdate`。API、灵思、各 Worker 的更新策略保持原样。先预拉镜像并确认初始化可用，再选低峰更新。此方案覆盖同一 Deployment 正常升级，不能为手工删 Pod、跨 release 共用 Redis 或节点失联提供全局互斥。Compose 仍只开一个包含 Beat 的 `backend_worker`。

**验收**　用改镜像和改配置各触发一次升级，再回退一次。记录新旧 Beat 启停时间、周期任务的计划时刻、实际投递与执行次数，要求无进程重叠、同一任务同一周期无重复投递。记录最长停调和漏过的周期，超过现场允许窗口则暂停推广。不要假定自动补跑。[心跳实现](../../../src/backend/bisheng/worker/selfcheck.py)会保留上一个主机的信息，旧心跳写入后 90 秒内 `INF-022` 仍可能报告多实例。待消息积压清空、距旧主机最后写入超过 90 秒，再复查 `INF-012/022`。

**回退**　如新实例启动失败，先确认已停掉新调度器，再恢复上一镜像和配置，优先保留单实例更新方式。单独核对遗漏周期，只对确认未执行且可安全重试的任务补跑。

## 3. 清理 Helm 中没有挂载的存储参数

**建议**　从 [values.yaml](../../../docker/helm/bisheng/values.yaml) 移除 `frontend.cache` 和 `gateway.persistence` 默认块。过渡期旧 values 仍可使用，在安装说明中提示忽略。这两组参数未产生卷，清理它们不会释放磁盘空间。

**依据与改法**　[前端](../../../docker/helm/bisheng/templates/frontend-deployment.yaml)和[网关](../../../docker/helm/bisheng/templates/configmap-gateway.yaml)均未挂载这两个卷。[PVC 模板](../../../docker/helm/bisheng/templates/pvc.yaml)也不创建它们。实测前端设置旧 `existingClaim` 后扩为两副本被拒绝。修改网关旧卷名还会改变 `checksum/gateway`。

- 将前端副本数校验与缓存校验分开，保留 API、Worker、灵思、Beat 的实际卷校验。旧键从默认配置移除后，模板不能再直接读取缺失的 `frontend.cache.enabled`。
- 计算网关配置摘要时排除 `persistence`，保留真正影响运行的配置，检查 [schema](../../../docker/helm/bisheng/values.schema.json) 对旧值的兼容性。摘要算法切换时 Gateway 可能更新一次，后续只改已弃用的值不应再触发更新。

**验收**　覆盖全新安装、沿用旧 values、自定义已有卷和外部 ConfigMap。前端两副本通过，零副本被拒绝，实际 Worker 共享非 ReadWriteMany 卷仍被拒绝。两组旧键单独变更时，卷声明、挂载、Pod 模板均无差异。真实网关配置变更仍能触发更新。

**回退**　发现渲染失败、真实挂载丢失或网关配置没有生效，恢复旧模板、校验及摘要，必要时先还原前端副本数。保留所有用户卷和旧 values。

## 4. 取消 Compose 额外的 8443 监听

**已按批注调整**　旧 `websocket.conf` 的 `listen 8443` 是容器内明文 HTTP 入口，标准 Compose 没有对应宿主机映射。仓库内未找到标准客户端依赖它，平台和工作台的 WebSocket 均可由 [default.conf](../../../docker/nginx/conf.d/default.conf) 的 3001 处理。本版从标准包移除副配置及安装器的强制文件检查。

已有目录若含用户保留的副配置，安装器仍处理其旧上游，不删除源文件。核对外部代理、端口映射与 `env.websocket_url`，将自定义入口迁到 3001，保留 Host、协议、路径、超时和 Upgrade 头。Helm 的内部 HTTPS 与准入服务仍使用 8443。

**验收**　两种目录分别执行 Gateway 开启、关闭和再次生成，运行 `nginx -t`。验证平台、工作台、桌面登录、流式对话和工作流 WebSocket 101 握手、持续收发、断线重连。确认没有新增 4xx、5xx 或登录回调地址漂移。

**回退**　如果发现自定义入口仍有使用方，恢复备份的副配置、上游和同一套端口映射，重新验证 3001、8443 两条链路。

## 5. 对齐服务清单，保留启动模式差异

**建议**　先统一运维脚本里的服务分类，并给两份入口加行为测试。暂缓删除 Compose 挂载脚本。直接换成镜像入口会让单机 `worker` 少启动一个灵思进程。

| 入口 | 需要保留的行为 |
| --- | --- |
| [Compose 挂载脚本](../../../docker/bisheng/entrypoint.sh) | `api` 执行现有初始化，导出 `BISHENG_LOG_SERVICE`。`worker` 启动一个订阅四队列的 `min_worker`、一个灵思进程组和一个前台 Beat |
| [镜像入口](../../../src/backend/entrypoint.sh) | `api` 另执行 `system_profile_service`。现有 `worker` 启动 `min_worker` 与 Beat。保留单角色入口 |
| [Helm 工作负载](../../../docker/helm/bisheng/templates/_deployment.tpl) | [独立初始化](../../../src/backend/scripts/standard_helm_bootstrap.py)后由 `api-managed` 启动 API。各 Worker、Beat、灵思各自启动，工作流按 Pod 序号设置 `-Q` |

**改法**

1. [部署脚本](../../../scripts/deploy.sh)帮助列了 13 项，[Compose 文件](../../../docker/docker-compose.yml)共有 21 项定义。漏列的常驻或可选服务为 `openfga`、`code-runner-1`、`code-runner-2`、`egress-proxy`、`docker-socket-proxy`。另外三项 `mysql-init`、`openfga-migrate`、`gateway-db-init` 作为一次性初始化任务单列。漏列不代表无法启动，现有解析器允许透传服务名。
2. 用一份可由 Bash 读取的清单描述名称、别名、profile 和常驻或初始化类型。帮助、别名解析、`--profile` 选择共用清单，测试时与 Compose 实际定义做集合对比。保留 `worker`、`es`、`ft` 等别名、现有日志命令范围和默认启动集合。初始化任务不加入日常批量重启。
3. 在隔离环境用命令替身记录每种入口的参数、进程数、初始化顺序及退出码，另测容器停止和子进程异常。若出现子进程退出后容器仍声称健康，单独处理进程监管。等旧镜像兼容性验证通过后，再评估共享启动函数，避免给离线安装包增加脚本依赖。

**验收**　所有服务及其 profile 与清单一致。关闭可选组件时不被意外拉起，FT 仍只使用发布镜像。检查四队列名称、灵思数量、Beat 数量、Helm 工作流副本间 `-Q` 互异。无效模式报错，初始化不重复执行，停止后没有遗留进程。

**回退**　发现误启组件、灵思缺失、重复 Beat 或初始化重入，恢复原脚本与镜像配对，先停止误启动的进程，再按原模式启动。保留原挂载和数据卷。

## 6. 停止生成已失效的客户端开关

**建议**　同步清理 [Compose 配置](../../../docker/bisheng/config/config.yaml)与 [Helm 配置生成器](../../../docker/helm/bisheng/templates/configmap-config.yaml)。[后端兼容逻辑](../../../src/backend/bisheng/core/config/settings.py)已经忽略 `bs_client.enabled` 和旧 `dsh.enabled`，并给出告警。桌面访问默认可用，积分计费仍由 `credit_billing.enabled` 控制。

**改法**　Compose 删示例开关并更正相邻注释。Helm 从空字典开始，先按现有优先级选定客户端配置，再复制并只删除该层 `enabled`。顺序为 `config.settings.bs_client`、`config.settings.dsh`、根级非 `null` 的 `bs_client`、旧根级 `dsh`。显式传入 `{}` 或仅有旧开关时仍尊重其优先级。保留 `platform_public_url`、`trusted_proxy_hosts`、令牌期限及嵌套字段，保留 Gateway 的内容安全配置。外部 ConfigMap 和客户已有文件仅给迁移说明。

**验收**　更新 [Chart 测试](../../../scripts/tests/test_standard_helm.py)中对旧字段的断言。覆盖默认、旧字段真和假、新旧混传、显式空字典及外部配置。生成结果无旧键，旧文件仍能读取。测试桌面登录、刷新、反代回调域名和计费开关两种状态。仅改旧键不能再触发 Pod 更新。

**回退**　模板首次清理会改变共享 `checksum/settings`，应先完成第 2 项并排空工作流和等待输入的会话。登录、回调或计费异常时，恢复完整的上一版客户端配置及可信代理设置。仅写回已忽略的 `enabled` 无法恢复行为。

## 7. 让自检能发现工作流漏消费和 FT 未就绪

**建议**　先在升级巡检中做只读对照，再将能稳定判断的结果接入[平台自检](../../../src/backend/bisheng/selfcheck/domain/checks/inf/runtime.py)。现有 `INF-011`、`INF-041` 从基础队列及静态路由取名，无法证明所有动态后缀队列各有唯一消费者。`INF-019` 当前只在请求出错或状态码达到 500 时失败，404 也可能通过。

### 工作流队列

1. 运维侧从目标 release 的工作流 StatefulSet 读取期望副本数 `N`，结合变更前的副本清单。Backend 不引入 Kubernetes 客户端或额外集群权限。若外部部署没有期望清单，明确标记覆盖范围未知，不能根据应答数推断全部健康。
2. 在同一独立 Redis 环境中执行 `celery -A bisheng.worker.main inspect active_queues -t 10`，完整收集节点名、Pod 和队列。按队列反查消费者，检查序号 0 只订阅 `workflow_celery`，序号 i 只订阅 `workflow_celery_i`。三副本应恰好得到基础队列、`_1`、`_2`。识别漏号、重复订阅、错号和越界。用完整广播复查缺应答，避免沿用上次节点数提前结束。节点同名时对照 Pod 清单逐个核实，不能仅凭合并后的回复判定健康。Redis 的[按队列心跳](../../../src/backend/bisheng/worker/main.py)会覆盖同名记录，无法独自判重。
3. Compose 单机允许一个 `min_worker` 兼听四队列。知识、通用和 OCR 允许多消费者，`INF-033` 继续检查实际启用的 OCR 名称。`INF-041` 将期望队列、实际队列及缩容前的旧队列一起纳入，对消息代理侧的待消费长度每 30 秒采样一次，共三次。连续增长沿用失败判定，非零停滞提示排查，缺消费者且有积压直接失败。缩容还需核对执行中任务和等待输入会话，不能只看队列长度。

### 微调服务

由通用 Worker 执行 `INF-019`，与 Backend 实际连通性分开记录。仅对已经登记的服务发只读请求，按[现有地址解析规则](../../../src/backend/bisheng/finetune/utils.py)校验地址，限制并发和总耗时。报告只展示脱敏标识、阶段和失败类别。

| 场景 | 建议结果 |
| --- | --- |
| 未登记 FT | 显示未启用，不影响基础部署 |
| 超时、重定向、404、5xx、无效响应 | 指明健康检查失败，不能算可用 |
| 标准 FT v1.0.0 的 `/health` | 要求 HTTP 200 且 `data.contract_version=2`。外部旧版单列兼容性待核验，不据此重启容器 |
| [GPU 和模型接口](../../../src/backend/bisheng/finetune/domain/sft_backend.py) | `/v2.1/sft/gpu` 返回的 XML 可解析并有可见 GPU，`/v2.1/sft/model` 有就绪模型。缺任一项报告训练未就绪，显卡忙单列提示 |

**验收**　在测试环境验证 1 → 3 → 1 扩缩容，注入缺少尾号、同队列双消费者、订阅错位、旧队列有残留、短时无应答和正常共享队列。用模拟 FT 响应逐行验证上表。检查不写模型表、不触发训练、不清空队列，输出不暴露其他租户地址或模型。完整样本训练仍按 [E2E-020](e2e-checklist.md) 独立执行。

**回退**　发现误报或巡检耗时影响通用队列时，先停新增深度探测，恢复原检查并保留人工核对。新判定稳定前只出报告，不联动自动重启或扩缩容。

## 8. 修复评测首次选队列和续跑绑定

**建议**　修正同步刷新，并把两次投递视为同一次工作流运行。首次找不到活队列就明确失败，续跑失去原进程上下文时提示重新发起评测。避免静默投给其他 Worker 或自动重放已产生副作用的节点。

**已复现**　[评测服务](../../../src/backend/bisheng/evaluation/domain/services/evaluation_service.py)两次调用 [find_task_node_sync](../../../src/backend/bisheng/worker/utils/stateful_worker.py)。它调用了未等待的异步刷新。用 Redis 替身提供一个有效心跳和一个过期心跳，新实例首次得到 `None` 和协程未等待警告。显式同步刷新后两次都选中 `workflow_celery_1`。原节点失活、新节点上线后，未刷新时仍可返回旧队列，刷新后通用选点逻辑会转选新节点。

用锁定版本 Celery 5.5.3、内存消息通道、实际任务名和两套默认路由，通过 `before_task_publish` 记录 `execute_workflow`、`continue_workflow` 的路由键。两个任务的结果相同。

| 传给 `apply_async` 的参数 | 默认 Compose | 当前 Helm 受管配置 |
| --- | --- | --- |
| `queue=None` | `celery` | `workflow_celery`，即 0 号 |
| `queue=workflow_celery_1` | `workflow_celery_1` | `workflow_celery_1` |

[Compose](../../../docker/bisheng/config/config.yaml)显式配置了知识路由，[Helm 默认配置触发的后端设置](../../../src/backend/bisheng/core/config/settings.py)则补入工作流路由。[Worker 配置](../../../src/backend/bisheng/worker/config.py)沿用它们。单机混合消费可能掩盖错投，Helm 则可能集中到 0 号。显式后缀队列是对照组，标准 Compose 没有该消费者。此处只验证了发布时路由，现场自定义配置、实际消费及业务结果需另验。

**改法**

1. 同步方法改用已有 `update_alive_nodes_sync()`，异步调用保持原样。首次投递先找活节点，再写 `WAITING` 并显式指定队列。没有合格节点或 Redis 异常时沿用评测失败通道，禁止传 `queue=None`。
2. 在本次评测调用内保存首次队列。续跑前只核实原队列仍存活，避免调用会自动重新分配的选择逻辑。确认后再写输入与 `INPUT_OVER`，发往原队列。原队列已失活时直接结束该次运行，明确给出失败原因。已创建状态的发送异常需收尾，投递结果不明时禁止盲目重发。
3. [等待对象](../../../src/backend/bisheng/worker/workflow/tasks.py)仅存于进程内。即使同名 Pod 重建、队列名相同，也无法保证恢复旧对象。沿用已有对象缺失的失败处理与[等待超时](../../../src/backend/bisheng/worker/workflow/redis_callback.py)。本项不改全局路由、不引入工作流快照、不承诺跨进程续跑。

**验收**　在[现有评测测试](../../../src/backend/test/knowledge_unification/test_evaluation_reference_admission.py)之外覆盖真实选择器，避免固定返回值掩盖问题。验证冷启动、全部过期、Redis 失败、首次发送失败、扩容后原节点存活、原节点消失、同名重建和续跑发送失败。三副本下让任务命中非零序号，检查首次及续跑的消息路由、实际消费进程和最终答案。无有效节点时没有误投，异常后不遗留等待状态，异步工作流和单机评测仍通过。

**回退**　若评测失败率上升，先暂停新评测，核对已发布和等待中的任务，再恢复上一版 Backend 与相关 Worker 镜像。保留现有队列、绑定与任务记录，不通过复制消费者、清空 Redis 或自动重跑处理历史任务。

## 交付顺序

先验证 Gateway 流式上传，再启用公开微调转发。确认 Beat 更新策略后，在同一维护窗口升级后端配置和各队列。停用旧端口前核对现场自定义入口。按[实测记录和待验项目](e2e-checklist.md)核对部署。本轮保留 7860、两种启动模式以及现有自检和评测逻辑。
