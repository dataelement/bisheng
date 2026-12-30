# 3.2.0-beta2 部署评审与优化方案

评审基线为 `origin/feat/3.2.0-beta2` 的 `0f919f7d7d47`，日期为 2026-12-29。面向单机 Compose 和一套独立 Redis 数据库的 Helm release。网络与可选项见[三张拓扑图及启用表](../../../docker/deployment-topology.md)。

**结论**　2026-12-30 评审确认的第 1 至 6 项已在本分支实现，第 7、8 项暂缓。新安装只用一个前端入口。工作流按队列隔离，FT 按需启用。升级前迁移旧入口、排空工作流，启用 Gateway 的环境需核对上传和授权结果。

## 一、本分支已实现

| 项目 | 基线 | 调整后 |
| --- | --- | --- |
| 微调 | Compose 使用 v0.5.0、旧入口和 Redis，预留所有 GPU。Helm 无内置 FT | 默认关闭。Compose `--ft`，Helm `ft.enabled`。一张卡、一个服务进程，基座模型只读、任务目录独占。外置 FT 直接登记 |
| 前端 | 同一个 Nginx server 监听 3001 和 4001，两个端口都可访问两套页面 | 保留平台端口，`/` 与 `/workspace/` 同源。移除第二条监听、容器端口、Service 端口、NodePort 和策略放行。开发环境 Vite 端口不变 |
| Helm Celery | 一个进程监听四个队列，横向扩容会有多个进程抢同一工作流队列 | 知识和通用各一个 Deployment，工作流为 StatefulSet。受管设置按需新建 OCR Deployment。Beat 和灵思保持独立 |

### 容量变化

使用同一组测试集群参数对比基线和本分支。保留 Vibe、两个沙箱和内置中间件。数字是模板请求量与常驻副本数，排除一次性 Job、动态应用、训练任务和实际利用率。

| 指标 | 基线 | 默认调整后 | 再开启独立 OCR |
| --- | ---: | ---: | ---: |
| Helm 常驻 Pod | 19 | 21 | 22 |
| Celery Worker Pod | 1 | 3 | 4 |
| Worker CPU 请求 | 100m | 300m | 400m |
| Worker 内存请求 | 256 MiB | 768 MiB | 1024 MiB |
| Worker 并发线程上限合计 | 20 | 60 | 80 |

拆分的收益是知识解析高峰不再占用同一进程里的工作流线程，可以按队列扩容。代价是默认增加 2 个常驻 Pod、200m CPU 和 512 MiB 内存请求，以及独立的进程内连接池。资源紧张时可先试用知识 8、通用 4、工作流 8 的单副本组合，保持合计 20 个并发槽位。用同一批上传、审批与多轮工作流比较队列等待时间、数据库连接峰值和内存，再决定各角色副本。旧 `worker.replicaCount` 和 `worker.concurrency` 仍作为每个角色的默认值，不能按旧总数直接估算。

Compose 仍为单机模式，默认 18 项服务定义，含 2 个初始化任务。FT 单独增加 1 项，Gateway 加 2 项。Helm FT 额外创建 1 个单副本 Deployment、1 个 ClusterIP Service 和 1 条入站策略，不创建数据卷。已部署外部 FT 时不要再启用内置 FT。

### 为什么必须区分工作流的 `-Q`

[工作流任务](../../../src/backend/bisheng/worker/workflow/tasks.py)把等待输入的对象保存在进程内的 `_global_workflow`。[节点选择](../../../src/backend/bisheng/worker/utils/stateful_worker.py)按 `workflow_celery` 前缀发现队列，在 Redis 记录绑定。如果两个进程使用同一个 `-Q`，即使 `-n` 不同，继续任务也可能交给没有上下文的进程。

| Pod 序号 | 实际 `-Q` | 用途 |
| --- | --- | --- |
| 0 | `workflow_celery` | 兼容默认任务路由、部署自检与已有队列 |
| 1 | `workflow_celery_1` | 独占第二个队列 |
| N 大于 1 | `workflow_celery_N` | 扩容只增加新序号，原队列保持稳定 |

[启动模板](../../../docker/helm/bisheng/templates/_deployment.tpl)从 Pod 元数据取名称后缀，使用 `exec` 启动单个 Celery 进程。工作流的无头 Service 提供稳定身份，不发布业务端口。保留 `component=worker` 让原有网络规则生效，新增角色标签使控制器的选择器互斥。[Kubernetes StatefulSet 说明](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/)

**限制**　序号稳定无法恢复进程内的等待状态。升级、缩容及回退前必须排空相关任务和等待输入的会话。不同 release 要隔离 Redis 的缓存库和 broker 库，避免相同队列与绑定键跨安装串用。

**本地验证**　用 Chart 渲染出的命令启动 Celery 5.5.3，使用最小测试应用和内存 broker。在进程就绪时读取消费者实际订阅，工作流 0、1、2 的队列各不相同，重启 1 后仍为 `workflow_celery_1`。另用内存替身模拟 Redis，调用仓库的异步选节点逻辑。200 个测试会话分别绑定到三个队列，增加第 4 个队列后原有 200 个绑定均未改变。此测试不包含实际 Redis、Pod 故障或任务执行。

### FT 镜像选择

核对[上游 v1.0.0](https://github.com/dataelement/bisheng-ft/tree/v1.0.0/deploy/multimodal)及 `cr.dataelem.com/dataelement/bisheng-ft` 的标签、manifest 和配置。两个正式镜像的生成日期均为 2026-12-15，`latest` 仍指向 2025 年的旧启动脚本。复核了架构、单进程入口和镜像中声明的模型及任务路径。[Helm values](../../../docker/helm/bisheng/values.yaml)锁定下列摘要，Compose 默认使用对应版本标签。

| 平台 | 发布标签 | manifest SHA-256 |
| --- | --- | --- |
| linux/amd64 | `v1.0.0` | `f84c2979fc5ae1d50d609eb0174eca2d58af0e4a013e05803006ec8b8a9cc375` |
| linux/arm64 | `v1.0.0-arm64` | `6c129a7ae756c4036df578756c46880f4d05c5dfa63ca604c413544438cce65d` |

登记地址、单卡选择、模型准备和备份要求见 [Compose](../../../docker/README.md#模型微调-bisheng-ft可选)、[Helm](../../../docker/helm/bisheng/README.md#模型微调-ft) 和[独立 GPU 主机指南](../../../docs/PRD/multimodal-finetune/毕昇模型微调部署与使用指南.md)。

## 二、评审发现与后续优化

[八项原方案及评审结论](follow-up-proposal.md)保留调整前的观察与回退条件。下表为本轮实际范围。

| 编号 | 已实施 | 升级注意事项 |
| --- | --- | --- |
| 1 | [Compose](../../../docker/lib/gateway-install.sh) 和 [Helm](../../../docker/helm/bisheng/templates/configmap-nginx.yaml) 的公开微调 API 随 Gateway 开关切换，两种 URL 前缀共用 2100m 限制和 1800s 超时。仅两个上传端点的 POST multipart 请求跳过字符串缓存。Backend 仍直连 FT | 旧 Compose 包由安装器生成独立的路由覆盖文件，保留凭据包和现场路由。新增上传路由与通用路由同优先级，紧排在通用路由之前，避免绕过优先匹配的现场策略。外部 Gateway ConfigMap 手工同步。宿主机 7860 仍直通 Backend |
| 2 | [Beat](../../../docker/helm/bisheng/templates/_deployment.tpl) 固定单副本，使用 `Recreate`。其他后端角色保持原策略 | 允许短暂停调，核对遗漏任务。策略只覆盖同一 Deployment 的正常更新 |
| 3 | 移除 `frontend.cache`、`gateway.persistence` 的默认值与无效校验。Gateway 的摘要改为跟踪实际渲染的受管配置 | 兼容旧键。首次升级可能重建网关，之后只改废弃值不会重启，无需删卷 |
| 4 | 取消标准 Compose 的 8443。由 [3001 主入口](../../../docker/nginx/conf.d/default.conf)处理 HTTP 和 WebSocket | 保留现场自定义文件，升级时核对上游。Helm 内部 TLS 和准入服务不变 |
| 5 | [运维清单](../../../scripts/deploy.sh)统一展示 18 个常驻服务（含可选组件）和 3 个初始化任务，复用别名与 profile，保留两套入口 | 默认重启仍为 backend、backend_worker 和 frontend。Compose 的 worker 还负责灵思，镜像的 worker 模式不包含灵思 |
| 6 | 两套受管配置停止生成客户端旧开关。旧字段仍可读。代理、公开地址、积分计费与 Gateway 内容安全设置不变 | 共享后端配置摘要首次变化会更新相关 Pod。外部配置由现场维护 |

### 单机进程风险

在临时容器中用替身模拟后台进程异常。两套脚本的 `worker` 模式下，后台 Celery 退出后前台 Beat 仍然运行，容器状态保持 `running`。Compose 额外启动的灵思退出也未触发容器退出。测试中 `docker stop -t 2` 两次均在超时后以 137 退出。这里用的是短超时和命令替身，现场停止耗时需要另验。为最小化部署，Compose 继续在一个容器内运行 Celery Worker、灵思与 Beat。按本次评审结论，子进程监管和信号转发暂缓处理。当前可按[单机检查方法](../../../docker/README.md#查看启动状态)核对进程和队列。

### 暂缓事项

7. **多队列下的自检覆盖有限。** [INF-011、INF-041](../../../src/backend/bisheng/selfcheck/domain/checks/inf/runtime.py)依赖基础队列和配置路由，不能证明每个动态后缀队列唯一、没有积压。INF-019 只检查可达性，HTTP 4xx 也可能通过。建议在运维巡检中按期望副本数核对 `active_queues` 和对应队列长度，FT 增加协议、GPU 和权重就绪检查。验收故意缺一个序号、两个消费者同队列、接口 404 和空模型目录的场景。
8. **评测同步选节点在冷启动时可能返回空值。** [评测服务](../../../src/backend/bisheng/evaluation/domain/services/evaluation_service.py)调用 [`find_task_node_sync`](../../../src/backend/bisheng/worker/utils/stateful_worker.py)，其中调用了异步 `update_alive_nodes()` 却没有等待。用上面的 Redis 替身提供有效心跳，创建新实例并首次同步选节点，得到 `None` 和协程未等待警告。显式调用 `update_alive_nodes_sync()` 后同一实例能选中队列。建议单独修复该调用，验证评测的首次投递和等待输入后续跑。本地内存消息通道中，空队列参数在默认 Compose 落到 `celery`，在 Helm 受管配置落到 `workflow_celery`。未改变选节点代码。依赖同步评测的环境在多副本推广前应专项验证首次投递和续跑。

**建议保留**　不要把初始化 Job 当成空闲常驻 Pod。平台 API、Beat、灵思的职责不同。沙箱副本与 Vibe 执行空间的网络约束不同。MinIO 同时服务平台与 Milvus，etcd 保存 Milvus 元数据。`frontend-peers` 和 `gateway-peers` 供可信代理地址解析，Vibe 内部 TLS 服务承接受控回调。删除这些项会改变可用性、身份或存储边界。

## 三、上线与回退

1. 先核对工作台外部入口、缓存访问模式、各角色总副本数与并发、独立 Redis 库、训练主机架构和任务卷备份。企业网关场景先确认第 1 项。
2. 按[迁移顺序](../../../docker/helm/bisheng/README.md#worker-和入口迁移)在维护窗口停旧进程，再启用新角色。先验证基本平台，按需分别启用 OCR 和 FT。FT 使用受限内网，检查叠加的网络策略与实际网络插件。[Kubernetes NetworkPolicy 说明](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
3. 回退前排空新增队列，停新消费者后恢复原 Chart 和原副本数。FT 单独停止、恢复旧镜像与配套配置及备份目录，不混用新旧任务目录。保留数据卷和凭据，回退 Chart 无法撤销数据库写入。

现场通过条件及 QA 编号见[验收清单](e2e-checklist.md)。本次为本地渲染、命令和配置验证，未执行真实集群升级、压测或 GPU 训练。

## 修订历史

| 日期 | 决策与依据 |
| --- | --- |
| 2026-12-29 | 核对两种部署的网络拓扑、FT 发布镜像和工作流队列，记录升级前置条件。 |
| 2026-12-30 | 按评审实施第 1 至 6 项，保留最小化单机部署。复核升级时发现现场路由顺序、原代理目录、环境变量和旧 OCR 投递配置可能影响切换，已补兼容处理和回归。后续调整单机进程监管、推广工作流多副本或更换网关版本时，重新验证进程退出、会话续跑和上传路由顺序。 |
